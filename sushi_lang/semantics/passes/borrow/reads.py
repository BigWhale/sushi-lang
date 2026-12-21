"""Expression shape probes, and the readers of what reads out of a live owner.

`read_type`, `borrow_owner` and `view_receiver` read a SHIR node: the type of the value of
a node, the owner (a local or a `var`) that a borrow of a place is counted on and that a
binding into the place freezes, and the receiver of a container get-out.
"""

from __future__ import annotations
from typing import Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import call_sources
from sushi_lang.semantics.places import Step, Walked, is_place_call, walk_place
from sushi_lang.semantics.method_effects import (
    STRING_FAMILY, answers_view, gets_a_slot, is_string_byte_view, receiver_convention)
from sushi_lang.semantics.generics.builtin_signatures import builtin_signature_of
from sushi_lang.semantics.ownership import TypeClass
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin, Method
from sushi_lang.semantics.shir.nodes import ShirNode
from sushi_lang.semantics.shir.typeck_check import misses_an_answer
from sushi_lang.semantics.typesys import Type, deref_type
from .state import ANY_SLOT, BorrowState, Place

if TYPE_CHECKING:
    from . import BorrowChecker
    from .state import Owner

# A read through an owner crosses every step: a field, an element, a call's receiver, a `??`.
OWNER_STEPS = Step.MEMBER | Step.INDEX | Step.CALL | Step.TRY


def borrow_owner(checker: 'BorrowChecker', node: object) -> Optional[Owner]:
    """The owner that a borrow of the SHIR place `node` is counted on, and that a binding
    into `node` freezes: the root local, or the symbol of the global of the root `var`,
    under each field step, each element and slice step, each `??` that reads it, and each
    call whose answer is a view of its receiver (`view_receiver`) or that reads a borrowed
    receiver through (`owner_walk`). None for a temporary.
    The pass tracks whole owners, not the places in them. A `Take` that is no field take
    is its place."""
    walked = owner_walk(checker, node)
    if isinstance(walked.node, e.StorageRef):
        return storage_state(checker, walked.node).local
    return walked.local


def field_path(checker: 'BorrowChecker', node: object) -> tuple[str, ...]:
    """The names of the fields under the owner of `node` (`borrow_owner`), from the owner
    out, to the first step that is no field: an element, a slice or a view call reads as
    any part of its base. The place of a change and of a view under one owner
    (`OwnerChange.reaches`); SLIR keeps the same place in a region (`slir.places.root_of`)."""
    walked = owner_walk(checker, node)
    if not isinstance(walked.node, (e.LocalRef, e.StorageRef)):
        return ()
    names: list[str] = []
    for step in reversed(walked.path):
        if not isinstance(step, e.Field):
            break
        names.append(step.name)
    return tuple(names)


def place_under_owner(checker: 'BorrowChecker', node: object) -> Place:
    """The place of `node` under its owner (`borrow_owner`), with its element steps. A slice
    reads the storage of its base, so it is no step. A call of a slot (`m.get(k)`,
    `o.get()`) is any part of an element, and any other call any part of its receiver."""
    walked = owner_walk(checker, node)
    if not isinstance(walked.node, (e.LocalRef, e.StorageRef)):
        return Place()
    steps: list[str] = []
    for step in reversed(walked.path):
        if isinstance(step, e.Field):
            steps.append(step.name)
        elif isinstance(step, e.Index):
            steps.append(ANY_SLOT)
        elif not isinstance(step, e.Slice):
            return Place((*steps, ANY_SLOT) if _reads_a_slot(checker, step) else tuple(steps))
    return Place(tuple(steps), exact=True)


def _reads_a_slot(checker: 'BorrowChecker', step: e.ShirExpr) -> bool:
    if not isinstance(step, e.Call):
        return False
    resolved = checker.answers().callee_of(step.shir_id)
    callee = resolved.callee if resolved is not None else None
    return isinstance(callee, Builtin) and (gets_a_slot(callee.method) or is_place_call(step))


def names_an_owner(checker: 'BorrowChecker', node: object) -> bool:
    """Whether the walk of `borrow_owner` ends at a name: a local, a constant or a `var`."""
    return isinstance(owner_walk(checker, node).node, (e.LocalRef, e.ConstRef, e.StorageRef))


def owner_walk(checker: 'BorrowChecker', node: object) -> Walked:
    """The one walk from a value to what it reads out of. It crosses each field, element
    and slice step, each `??`, each call whose answer is a view of its receiver
    (`view_receiver`: a container get-out, a string view method) and each read-through
    `or_err` (`consume.read_through_receiver`: an owned receiver goes into the call). It
    ends at a name, at a call with a `peek` return (`it.next()` included, whose owners
    `call_owners` gives), or at a temporary. SLIR walks the same steps
    (`slir/lower_views._root_of_view`)."""
    from .consume import read_through_receiver
    if isinstance(node, e.Take):
        node = node.place
    return walk_place(node, OWNER_STEPS, crosses_call=lambda call: (
        checker.answers().sources_of(call.shir_id) is None
        and (view_receiver(checker, call) is not None
             or read_through_receiver(checker, call) is not None)))


def changes_what_it_reads(checker: 'BorrowChecker', node: object) -> bool:
    """Whether a call that the view `node` reads through writes an operand before it answers
    the view: a call of a built-in method on the path (`m.get_or_insert(k, v)`), the call
    with a `peek` return that ends the path, and the same for each source of that call.
    Another argument, as a bound of a slice, is not read here: it can change a local that the
    view does not read, and the freeze of the owner refuses a change of it (CE2412)."""
    walked = owner_walk(checker, node)
    if any(_writes_an_operand(checker, step) for step in (*walked.path, walked.node)
           if isinstance(step, e.Call)):
        return True
    return isinstance(walked.node, e.Call) and any(
        changes_what_it_reads(checker, source)
        for _, source in call_sources(checker.answers(), walked.node))


def _writes_an_operand(checker: 'BorrowChecker', call: e.Call) -> bool:
    """Whether a call takes its receiver or an argument by `poke`."""
    resolved = checker.answers().callee_of(call.shir_id)
    callee = resolved.callee if resolved is not None else None
    if isinstance(callee, Method) and callee.receiver is Convention.INOUT:
        return True
    if isinstance(callee, Builtin) and receiver_convention(callee.method) is Convention.INOUT:
        return True
    return any(arg.marker is Convention.INOUT for arg in call.args)


def reads_a_refused_write(checker: 'BorrowChecker', node: object) -> bool:
    """Whether the place `node` goes through a call that writes its receiver and that the
    write gate refused (`m.get_or_insert(k, v)` on a read-only map)."""
    return any(step.shir_id in checker.refused_writes
               for step in owner_walk(checker, node).path)


def view_receiver(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a call of a built-in method whose answer is a view of what the
    receiver holds (`answers_view`: a container get-out or `string.as_bytes`), or None."""
    if not isinstance(node, e.Call):
        return None
    resolved = checker.answers().callee_of(node.shir_id)
    callee = resolved.callee if resolved is not None else None
    if isinstance(callee, Builtin) and answers_view(callee.method):
        return callee.recv
    return None


def string_byte_view_receiver(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a `string.as_bytes()` call, or None for any other node."""
    if not isinstance(node, e.Call):
        return None
    resolved = checker.answers().callee_of(node.shir_id)
    callee = resolved.callee if resolved is not None else None
    if isinstance(callee, Builtin) and is_string_byte_view(callee.method):
        return callee.recv
    return None


def string_view_receiver(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a call of a string method whose answer is a view of the receiver
    (`answers_view`: `split_once`, `rsplit_once`, `as_bytes`), or None."""
    if not isinstance(node, e.Call):
        return None
    resolved = checker.answers().callee_of(node.shir_id)
    callee = resolved.callee if resolved is not None else None
    if (isinstance(callee, Builtin) and callee.method.family == STRING_FAMILY
            and answers_view(callee.method)):
        return callee.recv
    return None


def read_through_call(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a call of a built-in method that reads a borrowed receiver through
    (`reads_borrow_through`: `or_err`), when the receiver is a wrapper that owns, or None.

    The question is about the shape of the call and the type of its receiver. Who owns the
    receiver is the question of the caller (`consume.read_through_receiver`).
    """
    if not isinstance(node, e.Call):
        return None
    resolved = checker.answers().callee_of(node.shir_id)
    callee = resolved.callee if resolved is not None else None
    if not isinstance(callee, Builtin):
        return None
    receiver_type = deref_type(read_type(checker, callee.recv))
    signature = builtin_signature_of(receiver_type, callee.method.name)
    if (signature is None or not signature.reads_borrow_through
            or checker.types.type_class(receiver_type) is not TypeClass.MOVE):
        return None
    return callee.recv


def owner_state(checker: 'BorrowChecker', node: object) -> Optional[BorrowState]:
    """The state of the owner that a borrow of `node` is counted on (`borrow_owner`)."""
    owner = borrow_owner(checker, node)
    return checker.borrow_state.get(owner) if owner is not None else None


def storage_state(checker: 'BorrowChecker', node: e.StorageRef) -> BorrowState:
    """The borrow state of the `var` that `node` names, keyed by the symbol of its global.

    A `var` is no local of the body, so its state is made at its first borrow. It holds the
    two counters of the statement and the `let`-borrows out of it; a `var` is never moved
    out of (docs/design/unit-storage.md).
    """
    symbol = checker.answers().global_of(node.shir_id)
    if symbol is None:
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="a unit variable with no global reached the "
                                       "borrow pass")
    state = checker.borrow_state.get(symbol)
    if state is None:
        state = BorrowState(name=checker.decl_name(node.decl), local=symbol,
                            var_type=read_type(checker, node))
        checker.borrow_state[symbol] = state
    return state


def chain_call_boundary(expr: object) -> Optional[Span]:
    """The boundary that keeps a write receiver from reaching a root, or None (#352).

    A write receiver must reach its root -- the local, the `var` or the constant of a
    SHIR place -- through member and index steps only. Whatever else the walk stops at (a
    method call, a `??`, a plain call, an inline constructor) yields a temporary copy, so
    a write receiver whose chain crosses it cannot reach the storage it appears to write. Deliberately inverted --
    "a root is fine" rather than a list of boundary kinds -- so a new expression kind
    is rejected, never silently writable. The boundary's span is the second location
    of the CE2429 diagnostic. A constant is storage too: typecheck refuses a write of it
    (CE2096), also in a body that goes on to this pass with that error.
    """
    end = walk_place(expr, Step.MEMBER | Step.INDEX).node
    if end is None or isinstance(end, (e.LocalRef, e.StorageRef, e.ConstRef)):
        return None
    return end.loc


def readonly_view_on_path(checker: 'BorrowChecker',
                          expr: object) -> Optional[e.Slice | e.Call]:
    """The slice or the bytes `s.as_bytes()` that a write through `expr` crosses, or None
    (S4)."""
    walked = walk_place(
        expr, Step.MEMBER | Step.INDEX | Step.CALL,
        crosses_call=lambda call: string_byte_view_receiver(checker, call) is not None)
    for node in walked.path:
        if isinstance(node, e.Slice):
            return node
        if isinstance(node, e.Call) and string_byte_view_receiver(checker, node) is not None:
            return node
    return None


def unknown(checker: 'BorrowChecker', node: object) -> bool:
    """Whether `node` is unknown: an error hole, or a node with no answer that it needs, in
    a body whose walk in typecheck reported an error (docs/design/ir.md 7.9)."""
    return (checker.typecheck_failed and isinstance(node, ShirNode)
            and misses_an_answer(checker.answers(), node))


def read_type(checker: 'BorrowChecker', node: object) -> Optional[Type]:
    """The type of the value that the SHIR node `node` makes or reads.

    A local has the type of its state, which keeps the reference type of a `peek` or a
    `poke` parameter. Every other node has the type that the typecheck pass answered: a
    `??` answers what it unwraps.
    """
    if isinstance(node, e.LocalRef):
        state = checker.borrow_state.get(node.local)
        return state.var_type if state is not None else checker.local_type(node.local)
    if isinstance(node, e.ExprNode):
        return checker.answers().type_of(node.shir_id)
    return None
