"""The ownership decision at a consuming use, and the provenance it is taken from.

A consuming use is a value in a position that takes it over (the closed set of
docs/design/ownership-conventions.md 3.1; the positions of SHIR are `consuming_uses` in
`semantics/shir/ownership_check.py`). The pass decides its `Ownership` ONE time, with
`classify()`, and writes the answer as a row of the `OwnershipResults` of the body
(`decide`, docs/design/ir.md 7.9). A `let` BINDS: it takes the decision too, and a borrow
that it reads is a `let`-borrow of the owner (`bind`).
"""

from __future__ import annotations
from dataclasses import replace
from typing import Optional, Sequence, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.unify import without_captures
from sushi_lang.semantics.ownership import Ownership, Provenance, TypeClass, classify
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.body import Initializer
from sushi_lang.semantics.typesys import BuiltinType, FunctionType, ReferenceType, Type

from .borrowed_returns import binds_the_answer, reject_view_of_temporary
from .loans import borrowed_call, clone_copies, is_lent, loans_of, read_walk
from .diagnostics import (
    CopyUse,
    emit_consume_of_borrow,
    emit_consume_of_read,
    no_clone_reason,
    refuses_clone,
)
from .reads import (
    read_through_call, read_type, string_byte_view_receiver, string_view_receiver, unknown,
    view_receiver)
from .kinds import BindingKind, row_of
from .state import BorrowState, record_loans
from .takes import field_take, take

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker


def binds_a_bare_literal_string(declared_ty, init) -> bool:
    """Option B: is this binding a `string` whose value is a plain text literal?"""
    return (declared_ty == BuiltinType.STRING and isinstance(init, e.Lit)
            and isinstance(init.value, e.StrConst))


def settle_function_value(checker: 'BorrowChecker', state: BorrowState, value: e.ShirExpr) -> None:
    """A `let` of a function type reads what its value holds. A named function and a lambda
    with no capture hold no environment, so the local owns nothing and each use copies it. A
    lambda that captures owns. A local of a function type hands on its own answer."""
    if not isinstance(state.var_type, FunctionType):
        return
    if isinstance(value, e.GlobalRef):
        state.var_type = replace(state.var_type, captures=())
    elif isinstance(value, e.Lambda):
        written = checker.answers().type_of(value.shir_id)
        if isinstance(written, FunctionType):
            state.var_type = replace(state.var_type, captures=written.captures)
    elif isinstance(value, e.LocalRef):
        source = checker.borrow_state.get(value.local)
        if source is not None and isinstance(source.var_type, FunctionType):
            state.var_type = source.var_type


def rebound_type(checker: 'BorrowChecker', local: LocalId, value: e.ShirExpr) -> Optional[Type]:
    """The type of the state of `local` after a rebind to `value`. The state is one for all
    paths: a value of a function type that can hold an environment makes the local own, on
    every path after it, so a `let` of it moves and two values never share one environment. A
    rebind never takes that answer away. `value` can be a value that holds the new one (the
    answer of a call in a destructure): the new one can then hold an environment."""
    state = checker.borrow_state.get(local)
    if state is None:
        return None
    if not isinstance(state.var_type, FunctionType) or state.var_type.captures != ():
        return state.var_type
    settled = BorrowState(name=state.name, var_type=without_captures(state.var_type))
    settle_function_value(checker, settled, value)
    return settled.var_type


def source_provenance(checker: 'BorrowChecker', node: e.ShirExpr) -> Provenance:
    """Where the value at a consuming use came from -- the half only semantics knows.

    The constant evaluator makes each value of an initializer body, so that value is FRESH,
    and a constant that the initializer names is read, not moved. In any other body, a local
    has the provenance of its state. A constant and a `var` are storage that the program
    keeps (#726): neither is FRESH, so a take of an owning one is refused. A field, an
    element and a slice are storage that the owner of their base keeps, so each is a read
    through that owner (BORROWED): a plain one is a copy, and a take of an owning one is
    refused. The answer of a container get-out (`answers_view`) is a view of what its
    receiver holds, a read through the receiver too (BORROWED), and so is the answer of a
    call with a `peek` return, a `??` over one included (`borrowed_returns.py`). `r??` yields what `r` holds,
    and the payload has the provenance of `r` (#548): a borrowed `r` keeps its owner, so
    the payload is a read through it; an owned `r` was SPENT by the `??` itself
    (`unwrap_place`), so nothing owns the payload now and the position adopts it. A `??`
    over a `??` that reads through, and over a read-through `or_err`, reads through too
    (`reads_through`). A lent iterator borrows its owners, so it may not leave. A marked
    field take is the one read through an owner that is not a borrow: the owner is a local this function holds, and the take spends it; any other
    `Take` is its place, and the marker is inert (`takes.field_take`). Anything else makes
    a new value.
    """
    if isinstance(checker.body.origin, Initializer):
        return Provenance.FRESH
    if isinstance(node, e.Take):
        if field_take(checker, node.place) is not None:
            return Provenance.OWNED
        return source_provenance(checker, node.place)
    if isinstance(node, e.LocalRef):
        return name_provenance(checker, node.local)
    if isinstance(node, (e.ConstRef, e.StorageRef)):
        return Provenance.OWNED
    if _is_borrowed_answer(checker, node) or is_lent(checker, node):
        return Provenance.BORROWED
    if isinstance(node, (e.Field, e.Index, e.Slice)) or view_receiver(checker, node) is not None:
        return Provenance.BORROWED
    if isinstance(node, e.Try) and reads_through(checker, node.inner):
        return Provenance.BORROWED
    return Provenance.FRESH


def _is_borrowed_answer(checker: 'BorrowChecker', node: e.ShirExpr) -> bool:
    """Is `node` the answer of a call with a `peek` return, under each `??`? A read-through
    `or_err` over one is no such answer: its own row is not a read (`read_through_receiver`)."""
    root = walk_place(node, Step.TRY).node
    return isinstance(root, e.Call) and checker.answers().sources_of(root.shir_id) is not None


def source_class(checker: 'BorrowChecker', node: e.ShirExpr) -> TypeClass:
    """What the value at a consuming use owns. A local applies option B (`owns_no_heap`). A
    field of an instance over a borrow holds a reference, which owns nothing."""
    if isinstance(node, e.LocalRef):
        state = checker.borrow_state.get(node.local)
        ty = state.var_type if state is not None else checker.local_type(node.local)
        return checker.types.type_class_of_source(state, ty)
    ty = read_type(checker, node)
    if isinstance(node, e.Field) and isinstance(ty, ReferenceType):
        return TypeClass.PLAIN
    return checker.types.type_class(ty)


def decide(checker: 'BorrowChecker', node: e.ShirExpr, provenance: Provenance,
           type_class: TypeClass, write: bool = True) -> Ownership:
    """The `Ownership` of the consuming use `node`, from `classify()`, written ONE time as a
    row of the `OwnershipResults` of the body. The one writer of the row.

    A discovery round of a loop decides and writes nothing: the round after it decides
    from the facts of the fixed point, and so does a body with an error of typecheck. An
    unknown value is adopted: it moves nothing and is no error (docs/design/ir.md 7.9).
    With no `write`, the decision is no row: the root that a field take spends.
    """
    if unknown(checker, node):
        return Ownership.ADOPT
    decision = classify(provenance, type_class)
    if write and not checker.discovery_rounds and not checker.typecheck_failed:
        checker.table().record_ownership(node.shir_id, decision)
    return decision


def read_through_receiver(checker: 'BorrowChecker', node: e.ShirExpr) -> Optional[e.ShirExpr]:
    """The receiver of a call that reads a borrowed receiver through, or None.

    `m.or_err(nom e)` takes `nom self`, but a BORROWED `m` whose payload owns a resource
    is read through, as `??` reads through a borrowed wrapper
    (docs/design/error-conversion.md section 4, docs/design/ir.md 8.3). A receiver that
    owns nothing is copied, and an owned one is taken, so neither is read through.
    """
    receiver = read_through_call(checker, node)
    if receiver is None or source_provenance(checker, receiver) is not Provenance.BORROWED:
        return None
    return receiver


def reads_through(checker: 'BorrowChecker', operand: e.ShirExpr) -> bool:
    """Does a `??` over `operand` read a borrowed wrapper through? The operand is a local
    that holds a borrow, a field or an element (`h.r`, `rs[0]`), a container get-out, a `??`
    that reads through (a nested `??`), the answer of a call with a `peek` return, or a
    read-through `or_err` (`read_through_receiver`)."""
    root = walk_place(operand, Step.TRY).node
    if isinstance(root, e.LocalRef):
        return name_provenance(checker, root.local) is Provenance.BORROWED
    return (isinstance(root, (e.Field, e.Index)) or view_receiver(checker, root) is not None
            or borrowed_call(checker, root) is not None
            or read_through_receiver(checker, root) is not None)


def unwrap_place(checker: 'BorrowChecker', node: e.Try) -> None:
    """`r??` spends an owned `r`, and refuses a borrowed `r` whose error owns (#548, #1171).

    The unwrap moves the payload out of the wrapper, so a wrapper the writer OWNS has
    nothing left to free: the `??` is a consuming position of its own, and `r` after it
    is CE2405 exactly as after `f(nom r)`. The class is the WRAPPER's and not the
    payload's, because the Err arm travels too. A wrapper that owns nothing is copied out
    of and stays usable.

    A BORROWED wrapper keeps its owner. Its Ok payload is a read through it, and
    `source_provenance` says so at the position that takes it. Its error leaves the
    function in the returned Err, so an error type that owns is the consuming use of a
    borrow (CE2411, docs/design/borrow-model.md S10d); the help names `r.clone()??`.
    A constant and a `var` are never moved out of (CE2436). Any other operand makes a new value, which the `??` adopts.
    """
    inner = node.inner
    provenance = source_provenance(checker, inner)
    if isinstance(inner, e.LocalRef) and provenance is Provenance.OWNED:
        consume_named(checker, inner, provenance, node.loc)
        return
    if propagates_a_borrowed_error(checker, node):
        consume(checker, inner, PROPAGATE_THE_COPY)
        return
    if isinstance(inner, (e.ConstRef, e.StorageRef)):
        consume(checker, inner)
        return
    decide(checker, inner, provenance, source_class(checker, inner))


def spends_a_local(checker: 'BorrowChecker', node: e.Try) -> bool:
    """Does `r??` move the payload out of the owned local `r` (`unwrap_place`, a `MOVE` row at
    `r`)? Its answer is then a new value, and no view of `r` (#1655). A wrapper that owns
    nothing is copied out of, and stays."""
    return (isinstance(node.inner, e.LocalRef)
            and source_provenance(checker, node.inner) is Provenance.OWNED
            and source_class(checker, node.inner) is TypeClass.MOVE)


# What the CE2411 escape does with the copy of a borrowed wrapper under `??`.
PROPAGATE_THE_COPY = CopyUse("propagate the copy", "??")


def propagates_a_borrowed_error(checker: 'BorrowChecker', node: e.Try) -> bool:
    """Does `r??` put an owning error that another owner keeps in the returned Err?

    The error type is a fact of the `??` that the typecheck pass answers (`TryFacts`).
    """
    if source_provenance(checker, node.inner) is not Provenance.BORROWED:
        return False
    facts = checker.answers().try_facts_of(node.shir_id)
    return facts is not None and checker.types.type_class(facts.err) is TypeClass.MOVE


def name_provenance(checker: 'BorrowChecker', local) -> Provenance:
    """The `Provenance` of a source that is a local."""
    state = checker.borrow_state.get(local)
    if state is None:
        return Provenance.FRESH
    if state.owns_no_heap:
        # Nothing to borrow: this binding's value owns no heap, so every position may
        # have it. Only a `string` bound straight from a literal answers True (#338
        # removed the method-parameter exemption -- the view it let out dangled).
        return Provenance.OWNED
    if row_of(state).reads_a_borrow or isinstance(state.var_type, ReferenceType):
        return Provenance.BORROWED
    return Provenance.OWNED


def consume(checker: 'BorrowChecker', node: e.ShirExpr,
            use_of_copy: Optional[CopyUse] = None) -> Ownership:
    """Decide a consuming use, write the decision, and act on it.

    `use_of_copy` is what the position does with the copy that the CE2411 escape takes:
    `x.clone() as T`, `r.clone().map_err(f)`.
    """
    if isinstance(node, e.Take):
        return _consume_take(checker, node, use_of_copy)
    provenance = source_provenance(checker, node)
    if isinstance(node, e.LocalRef):
        return consume_named(checker, node, provenance, node.loc, use_of_copy)
    decision = decide(checker, node, provenance, source_class(checker, node))
    if isinstance(node, (e.ConstRef, e.StorageRef)):
        reject_move_of_storage(checker, node, decision)
    elif decision is Ownership.REJECT:
        # A read through a live owner has no owner to mark moved, but it CAN be rejected
        # (#242): the owner keeps the value and still frees it.
        emit_consume_of_read(checker, node, use_of_copy)
    return decision


def consume_argument(checker: 'BorrowChecker', arg: e.Arg) -> None:
    """The consuming use of an argument of a call or of a construction, which reads all its
    values first: a field take for a `nom` argument that is one (`takes.field_take`), else
    `consume`. A second move of the same local, or of the same field, in the statement is a
    use after a move, which the check of a move on SLIR reports (CE2405). Takes of DISJOINT
    fields of one local are one take (docs/design/ir.md 8.9, `Take`)."""
    root = field_take(checker, arg.value) if arg.marker is Convention.OWNED else None
    if root is not None:
        take(checker, arg.value, root, arg.value)
    else:
        consume(checker, arg.value)


def _consume_take(checker: 'BorrowChecker', node: e.Take,
                  use_of_copy: Optional[CopyUse]) -> Ownership:
    """A `Take` at a consuming use: a field take, or its place with the same decision
    (the marker is inert)."""
    root = field_take(checker, node.place)
    if root is not None:
        return take(checker, node, root, node.place)
    decide(checker, node, source_provenance(checker, node), source_class(checker, node))
    return consume(checker, node.place, use_of_copy)


def reject_move_of_storage(checker: 'BorrowChecker', node: e.ConstRef | e.StorageRef,
                           decision: Ownership) -> bool:
    """CE2436 for a take of a constant or a `var` that would be a move. True when it was
    refused.

    The unit-storage rule (#726): a constant and a `var` are each one object the program
    keeps for its whole run, and neither has an owner that can hand it away. A plain value
    still copies out. A name behind an alias is the same declaration (#1016).
    """
    if decision is not Ownership.MOVE:
        return False
    if isinstance(node, e.ConstRef):
        name, kind = checker.decl_name(node.const_id), "a constant"
    else:
        name, kind = checker.decl_name(node.decl), "a unit variable"
    checker.err.emit(er.ERR.CE2436, node.loc, name=name, kind=kind)
    return True


def consume_named(checker: 'BorrowChecker', node: e.LocalRef, provenance: Provenance,
                  use_span: Optional[Span], use_of_copy: Optional[CopyUse] = None,
                  write: bool = True, path: tuple[str, ...] = ()) -> Ownership:
    """Decide a consuming use of a local, and apply the decision to the local. `path` is the
    field that a field take hands out, empty for the whole local."""
    state = checker.borrow_state.get(node.local)
    ty = state.var_type if state is not None else checker.local_type(node.local)
    decision = decide(checker, node, provenance,
                      checker.types.type_class_of_source(state, ty), write)
    if state is None:
        return decision

    if state.is_argv_view:
        # Moving main's borrowed argv view would double-free process argv (N2). A more
        # specific diagnostic than CE2411, so it wins.
        checker.err.emit(er.ERR.CE2410, use_span, name=state.name)
        return decision

    if decision is Ownership.MOVE:
        # The same value cannot be borrowed and handed away in ONE statement (CE2401).
        # Here because the counters are live: the call arm registers every argument's
        # borrow before consuming any, so both orders of `both(peek s, s)` are one
        # rule.
        if state.is_borrowed:
            name = state.name
            diag = checker.err.emit_with(er.ERR.CE2401, use_span, name=name)
            if state.first_borrow_span is not None:
                diag.note_at("borrowed here, in the same statement",
                             state.first_borrow_span)
            if refuses_clone(checker, state.var_type):
                diag.help(f"the new owner frees this value while the borrow still "
                          f"points at it; borrow it twice: "
                          f"{no_clone_reason(checker, name, state.var_type)}")
            else:
                diag.help(f"the new owner frees this value while the borrow still "
                          f"points at it; borrow it twice, or clone what the owning "
                          f"position needs: `{name}.clone()`")
            diag.emit()
            return decision
        if _reject_later_poke(checker, state, use_span, path):
            return decision
        _moved(checker, node.local)
    elif decision is Ownership.REJECT:
        emit_consume_of_borrow(checker, state.name, use_span, state, use_of_copy)
    return decision


def _reject_later_poke(checker: 'BorrowChecker', state: BorrowState, use_span: Optional[Span],
                       path: tuple[str, ...] = ()) -> bool:
    """CE2401 for an operand at `use_span` that moves after a `poke` that the source writes
    after it. A call and a construction move an operand after each later operand ran, so the
    operand would hand over the value that the `poke` wrote. True when it refuses."""
    changed = state.poke_written_after(use_span, path)
    if changed is None:
        return False
    checker.err.emit_with(er.ERR.CE2401, use_span, name=state.name) \
        .note_at("changed here by a later operand, before the move", changed) \
        .help(f"the operand moves after every operand ran, so it would take the changed "
              f"value: change '{state.name}' in a statement of its own").emit()
    return True


def consume_part(checker: 'BorrowChecker', part: e.ShirExpr) -> Optional[e.LocalRef]:
    """The consuming use of a part of a tuple or an array literal, at its position. The local
    that the part moves, or None. The literal moves it when it is built, after each later part
    ran (`move_parts`), so until then a later part can still borrow it."""
    already = isinstance(part, e.LocalRef) and part.local in checker.moved_in_statement
    consume(checker, part)
    if already or not isinstance(part, e.LocalRef) or part.local not in checker.moved_in_statement:
        return None
    checker.moved_in_statement.discard(part.local)
    return part


def move_parts(checker: 'BorrowChecker', parts: Sequence[e.LocalRef]) -> None:
    """The literal is built: each local of `parts` moves (`consume_part`)."""
    for part in parts:
        _reject_later_poke(checker, checker.borrow_state[part.local], part.loc)
        checker.moved_in_statement.add(part.local)


def _moved(checker: 'BorrowChecker', local) -> None:
    """A consuming use moved `local`: a later borrow of it in the statement is no borrow
    (`BorrowChecker.moved_in_statement`), and the path holds it taken (`BorrowState.taken`)."""
    checker.moved_in_statement.add(local)
    state = checker.borrow_state.get(local)
    if state is not None:
        state.taken = True


def bind(checker: 'BorrowChecker', node: s.Assign, dest: BorrowState) -> None:
    """Give a `let` the provenance of its value (#242).

    A `let` takes the decision of a consuming use: an owned local moves into the binding,
    a new value is adopted, and a read of a borrow makes the binding a `let`-borrow of
    the owner, so the owner is frozen while the binding lives. A marked field take hands
    the field to the binding and spends its receiver; any other `Take` binds its place,
    and the `Take` is decided with the provenance of its place (#1661).
    """
    value = node.value
    if isinstance(value, e.Take):
        root = field_take(checker, value.place)
        if root is not None:
            take(checker, value, root, value.place)
            return
        decide(checker, value, _let_provenance(checker, value.place),
               source_class(checker, value))
        value = value.place
    _bind_value(checker, node, value, dest)


def _let_provenance(checker: 'BorrowChecker', value: e.ShirExpr) -> Provenance:
    """The provenance that a `let` decides its value with. A lent iterator borrows its owners
    and owns its value: the binding takes it (a `let` of a `let` that holds one moves it), so
    it is no read through an owner. An inert `Take` is decided with the provenance of its
    place, so the two decisions agree (#1661)."""
    if is_lent(checker, value):
        return Provenance.OWNED if isinstance(value, e.LocalRef) else Provenance.FRESH
    return source_provenance(checker, value)


def _bind_value(checker: 'BorrowChecker', node: s.Assign, value: e.ShirExpr,
                dest: BorrowState) -> None:
    """The decision of a `let` whose value is `value`: the value itself, or the place of an
    inert `Take`."""
    if reject_part_of_temporary(checker, value) or reject_view_of_temporary(checker, value):
        return
    lent = is_lent(checker, value)
    if lent and isinstance(value, e.LocalRef):
        # A `let` of a `let` that holds a lent iterator moves it (ruling R-BA).
        source = checker.borrow_state[value.local]
        held = source.lent_value
        consume_named(checker, value, _let_provenance(checker, value), value.loc)
        record_lent_binding(checker, dest, value, node.loc)
        if held is not None:    # a `nom` parameter has none, so its name stays
            dest.lent_value = held
        return
    if lent:
        # A lent iterator borrows its owners and owns its value, so the binding drops it.
        decide(checker, value, _let_provenance(checker, value), source_class(checker, value))
        record_lent_binding(checker, dest, value, node.loc)
        return
    provenance = source_provenance(checker, value)
    src_state = (checker.borrow_state.get(value.local)
                 if isinstance(value, e.LocalRef) else None)
    if src_state is not None and src_state.is_argv_view:
        # Binding main's argv view by value would make the new binding free argv (N2).
        decide(checker, value, provenance, source_class(checker, value))
        checker.err.emit(er.ERR.CE2410, value.loc, name=src_state.name)
        return
    decision = decide(checker, value, provenance, source_class(checker, value))
    if isinstance(value, (e.ConstRef, e.StorageRef)):
        reject_move_of_storage(checker, value, decision)
    elif decision is Ownership.MOVE and src_state is not None:
        _moved(checker, value.local)
    elif decision is Ownership.REJECT:
        record_borrowed_binding(checker, node, dest)
    elif binds_the_answer(checker, value) is not None:
        # A plain answer is a copy, and it still freezes the owners of its sources: the
        # source set of a template is the same at every type argument (#1229).
        record_loans(checker.borrow_state, dest, loans_of(checker, value))


def record_borrowed_binding(checker: 'BorrowChecker', node: s.Assign,
                            dest: BorrowState) -> None:
    """Record that a `let` borrows storage its value's owner keeps (#242)."""
    dest.kind = BindingKind.LET_VIEW
    dest.bound_at_span = node.loc
    if is_lent(checker, node.value):
        record_lent_binding(checker, dest, node.value, node.loc)
        return
    record_loans(checker.borrow_state, dest, loans_of(checker, node.value))


def record_lent_binding(checker: 'BorrowChecker', dest: BorrowState, value: e.ShirExpr,
                        at: Optional[Span]) -> None:
    """A binding that takes the lent iterator of `value` (a `let`, a `nom` binder of a match)
    is a `let`-borrow of its owners that owns its value."""
    dest.kind = BindingKind.LENT_ITERATOR
    dest.bound_at_span = at
    dest.lent_value = value
    loans = loans_of(checker, value)
    record_loans(checker.borrow_state, dest, loans)
    dest.copies = clone_copies(checker, value, loans)


def reject_part_of_temporary(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """CE2437 for a `let` of a view of a temporary (S8): a slice, or a part that a string
    method answers (`make().split_once(":")`, `make().as_bytes()`), at the end of the one
    owner walk (`loans.read_walk`).

    The temporary is freed at the end of the statement, and the binding lives on. Storage
    that a local, a constant or a `var` keeps is no temporary, and a string literal is
    static storage too. The answer of a call with a `peek` return views its sources, which
    `reject_view_of_temporary` checks. An element of a `T[]` and a plain value read out of
    a part are values read out, not views.
    """
    owns = checker.types.type_class(read_type(checker, value)) is TypeClass.MOVE
    walked = read_walk(checker, value)
    views = [step for step in walked.path if string_view_receiver(checker, step) is not None]
    if not isinstance(value, e.Slice) and not (owns and views):
        return False
    root = walked.node
    if (isinstance(root, (e.LocalRef, e.ConstRef, e.StorageRef, e.Lit))
            or borrowed_call(checker, root) is not None):
        return False
    if any(string_byte_view_receiver(checker, step) is not None for step in views):
        help_text = "bind the string first, or copy the bytes with `.to_bytes()`"
    elif views or checker.answers().type_of(value.shir_id) == BuiltinType.STRING:
        help_text = "bind the string first, or copy the part with `.clone()`"
    else:
        help_text = "bind the array first, or copy the part with `.ss(start, count)`"
    checker.err.emit_with(er.ERR.CE2437, value.loc).help(help_text).emit()
    return True
