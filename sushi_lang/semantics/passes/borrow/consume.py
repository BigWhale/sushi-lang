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
from typing import Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.ownership import Ownership, Provenance, TypeClass, classify
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.body import Initializer
from sushi_lang.semantics.typesys import BuiltinType, FunctionType, ReferenceType

from .borrowed_returns import (
    binds_the_answer, borrowed_call, call_owners, reject_view_of_temporary)
from .iterators import copied_owners, lent_owners
from .diagnostics import (
    CopyUse,
    emit_consume_of_borrow,
    emit_consume_of_read,
    emit_use_after_move,
    no_clone_reason,
    refuses_clone,
)
from .reads import (
    borrow_owner, names_an_owner, owner_walk, place_under_owner, read_through_call, read_type,
    string_byte_view_receiver, string_view_receiver, unknown, view_receiver)
from .kinds import BindingKind, row_of
from .state import BorrowState, HeldPlace, Place, TemporaryOwner, record_owners
from .takes import field_take, take
from .writes import check_owner_not_borrowed

if TYPE_CHECKING:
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


def settle_rebound_function_value(checker: 'BorrowChecker', state: BorrowState,
                                  value: e.ShirExpr) -> None:
    """A rebind of a function type that holds no environment. The state is one for all paths:
    a value that can hold an environment makes the local own, on every path after it, so a
    `let` of it moves and two values never share one environment. A rebind never takes that
    answer away."""
    if not isinstance(state.var_type, FunctionType) or state.var_type.captures != ():
        return
    held = replace(state.var_type, captures=None)
    settled = BorrowState(name=state.name, var_type=held)
    settle_function_value(checker, settled, value)
    state.var_type = settled.var_type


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
    if _is_borrowed_answer(checker, node) or lent_owners(checker, node) is not None:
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
    checker.taken_values.add(node.shir_id)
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


def consume_marked(checker: 'BorrowChecker', node: e.ShirExpr) -> Ownership:
    """A consuming use that carries a written `nom` marker: a field take
    (`takes.field_take`), or else an ordinary consuming use."""
    root = field_take(checker, node)
    if root is not None:
        return take(checker, node, root, node)
    return consume(checker, node)


#: The parts of each local that the consuming uses of one statement moved: a field name,
#: or None for the whole local.
StatementTakes = dict[object, set[Optional[str]]]


def consume_once(checker: 'BorrowChecker', value: e.ShirExpr, marked: bool,
                 taken: StatementTakes, use_of_copy: Optional[CopyUse] = None) -> None:
    """A consuming use of a statement that reads all its values first (a call, a
    construction): `consume_marked` for a `nom` value, else `consume`. A second move of
    the same local, or of the same field, in the statement is CE2405 at the second value,
    as a use after a move. Takes of DISJOINT fields of one local are one take
    (docs/design/ir.md 8.9, `Take`)."""
    place = value.place if isinstance(value, e.Take) else value
    root = field_take(checker, place) if marked else None
    part = place.name if root is not None and isinstance(place, e.Field) else None
    if root is None and isinstance(value, e.LocalRef):
        root = value
    if root is not None and refuse_second_take(checker, root, part, value.loc, taken):
        return
    if marked:
        consume_marked(checker, value)
    else:
        consume(checker, value, use_of_copy)
    if root is not None:
        record_take(checker, root, part, taken)


def refuse_second_take(checker: 'BorrowChecker', root: e.LocalRef, part: Optional[str],
                       at: Optional[Span], taken: StatementTakes) -> bool:
    """CE2405 at `at` when `taken` has `part` of `root`, or the whole of it. True when it
    refused."""
    seen = taken.get(root.local)
    state = checker.borrow_state.get(root.local)
    if seen is None or state is None or not (part is None or None in seen or part in seen):
        return False
    emit_use_after_move(checker, state.name, at, state)
    return True


def record_take(checker: 'BorrowChecker', root: e.LocalRef, part: Optional[str],
                taken: StatementTakes) -> None:
    """Keep the take of `part` of `root` in `taken`, when the take moved the local."""
    state = checker.borrow_state.get(root.local)
    if state is not None and state.is_moved:
        taken.setdefault(root.local, set()).add(part)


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
                  write: bool = True) -> Ownership:
    """Decide a consuming use of a local, and apply the decision to the local."""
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
        _move_out(checker, state, use_span)
    elif decision is Ownership.REJECT:
        emit_consume_of_borrow(checker, state.name, use_span, state, use_of_copy)
    return decision


def _move_out(checker: 'BorrowChecker', state: BorrowState,
              use_span: Optional[Span]) -> None:
    """Hand a local away: a `nom` argument, a `??`, and a `let` initializer alike."""
    # Handing the owner away leaves every binding reading out of it pointing at
    # storage the new owner frees (#242).
    check_owner_not_borrowed(checker, state.local, use_span, "move", is_move=True)
    state.is_moved = True
    state.is_moved_on_every_path = True
    state.moved_at_span = state.moved_at_span or use_span
    state.move_reported_by = None
    # A local moved here and not moved on every path at an exit of its scope is
    # conditionally moved (`flow.record_exit`, #414).
    if state.local is not None:
        checker.moved_locals.add(state.local)


def bind(checker: 'BorrowChecker', node: s.Assign, dest: BorrowState) -> None:
    """Give a `let` the provenance of its value (#242).

    A `let` takes the decision of a consuming use: an owned local moves into the binding,
    a new value is adopted, and a read of a borrow makes the binding a `let`-borrow of
    the owner, so the owner is frozen while the binding lives. A marked field take hands
    the field to the binding and spends its receiver; any other `Take` binds its place,
    with the same decision on the `Take`.
    """
    value = node.value
    if isinstance(value, e.Take):
        root = field_take(checker, value.place)
        if root is not None:
            take(checker, value, root, value.place)
            return
        decide(checker, value, source_provenance(checker, value), source_class(checker, value))
        value = value.place
    if reject_part_of_temporary(checker, value) or reject_view_of_temporary(checker, value):
        return
    lent = lent_owners(checker, value)
    if lent is not None and isinstance(value, e.LocalRef):
        # A `let` of a `let` that holds a lent iterator moves it (ruling R-BA).
        source = checker.borrow_state[value.local]
        held = source.lent_value
        consume_named(checker, value, Provenance.OWNED, value.loc)
        record_lent_binding(checker, dest, lent, value, node.loc)
        if held is not None:    # a `nom` parameter has none, so its name stays
            dest.lent_value = held
        return
    if lent is not None:
        # A lent iterator borrows its owners and owns its value, so the binding drops it.
        decide(checker, value, Provenance.FRESH, source_class(checker, value))
        record_lent_binding(checker, dest, lent, value, node.loc)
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
        _move_out(checker, src_state, value.loc)
    elif decision is Ownership.REJECT:
        record_borrowed_binding(checker, node, dest)
    elif binds_the_answer(checker, value) is not None:
        # A plain answer is a copy, and it still freezes the owners of its sources: the
        # source set of a template is the same at every type argument (#1229).
        record_owners(checker.borrow_state, dest, value_owners(checker, value), node.loc,
                      checker._scope_binding_borrows[-1], held_places(checker, value))


def record_borrowed_binding(checker: 'BorrowChecker', node: s.Assign,
                            dest: BorrowState) -> None:
    """Record that a `let` borrows storage its value's owner keeps (#242)."""
    dest.kind = BindingKind.LET_VIEW
    dest.bound_at_span = node.loc
    lent = lent_owners(checker, node.value)
    if lent is not None:
        record_lent_binding(checker, dest, lent, node.value, node.loc)
        return
    record_owners(checker.borrow_state, dest, value_owners(checker, node.value), node.loc,
                  checker._scope_binding_borrows[-1], held_places(checker, node.value))


def record_lent_binding(checker: 'BorrowChecker', dest: BorrowState, owners: tuple,
                        value: e.ShirExpr, at: Optional[Span],
                        frame: Optional[list] = None) -> None:
    """A binding that takes the lent iterator of `value` (a `let`, a `nom` binder of a match)
    is a `let`-borrow of its owners that owns its value. `frame` holds the owners that the end
    of the binding releases: with None, those of the block."""
    dest.kind = BindingKind.LENT_ITERATOR
    dest.bound_at_span = at
    dest.lent_value = value
    record_owners(checker.borrow_state, dest, owners, at,
                  checker._scope_binding_borrows[-1] if frame is None else frame,
                  held_places(checker, value))
    dest.copies = copied_owners(checker, value, owners)


def value_owners(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple:
    """The owners that a view of `value` freezes: the owners of the sources of a borrowed
    call (`borrowed_returns.call_owners`), else the owner of the place and its owners, and the
    owners of a lent iterator that no name holds."""
    call = borrowed_call(checker, value)
    if call is not None:
        return call_owners(checker, call)[0]
    owner = borrow_owner(checker, value)
    return (lent_owners(checker, value) or () if owner is None
            else view_owners(checker, owner))


def owners_of_root(checker: 'BorrowChecker', root: e.ShirExpr) -> tuple:
    """The owners of what a binder reads out of `root`, a root of a `match`: a root that is a
    temporary owns it. A view of a literal, and an iterator over one, has no owner."""
    owners = value_owners(checker, root)
    if (owners or names_an_owner(checker, root) or borrowed_call(checker, root) is not None
            or lent_owners(checker, root) is not None
            or isinstance(owner_walk(checker, root).node, e.Lit)):
        return owners
    return (TemporaryOwner(root.shir_id, root),)


def temporaries_of_root(checker: 'BorrowChecker', root: e.ShirExpr) -> tuple:
    """The temporaries of `owners_of_root`: what a name that reads out of `root` holds for as
    long as it lives, also when the name freezes no other owner of `root`."""
    return tuple(owner for owner in owners_of_root(checker, root)
                 if isinstance(owner, TemporaryOwner))


def held_places(checker: 'BorrowChecker', value: object) -> tuple[HeldPlace, ...]:
    """The places that a view of `value` reads out of. The answer of a call (a borrowed
    return, a lent iterator) can read any part of what its receiver and its arguments name.
    A part with no owner gives no place, so an owner of the view that has none here is read
    as a whole (`record_owners`)."""
    owner = borrow_owner(checker, value)
    if owner is not None:
        return places_through(checker, owner, place_under_owner(checker, value))
    call = owner_walk(checker, value).node
    if not isinstance(call, e.Call):
        return ()
    sources = [arg.value for arg in call.args]
    if isinstance(call.target, e.Dotted):
        sources.append(call.target.recv)
    return tuple(HeldPlace(held.owner, Place(held.place.steps))
                 for source in sources for held in held_places(checker, source))


def places_through(checker: 'BorrowChecker', owner, place: Place) -> tuple[HeldPlace, ...]:
    """`place` under `owner`, and under the owners of a `let`-borrow `owner`. An iterator
    that `owner` holds reads any part of what it walks."""
    state = checker.borrow_state.get(owner)
    row = None if state is None else row_of(state)
    behind = state.places if row is not None and row.views_owner_storage else ()
    return (HeldPlace(owner, place),
            *(HeldPlace(held.owner, Place(held.place.steps) if row.owns_value_and_borrows
                        else held.place.then(place)) for held in behind))


def view_owners(checker: 'BorrowChecker', owner) -> tuple:
    """The owners a binding that reads out of `owner` freezes: `owner`, and its owners.

    A `let` of a let-borrow (a read, a field, a slice) views the storage of the FIRST
    owner, so a change of that owner must reach the second binding too. Each binding
    holds the whole set, so a chain of any length reaches the first owner.
    """
    return (owner, *owners_of_owner(checker, owner))


def owners_of_owner(checker: 'BorrowChecker', owner) -> tuple:
    """The owners of `owner` that a binding out of it freezes too: those of a `let`-borrow
    root (`view_owners`), else none. A change behind a binder or a reference reaches the
    views out of it through the binder or the reference (`writes._end_the_views_of`)."""
    state = checker.borrow_state.get(owner)
    if state is None:
        return ()
    return (*(state.borrows_from if row_of(state).lends_its_owners else ()),
            *state.temporaries)


def reject_part_of_temporary(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """CE2437 for a `let` of a view of a temporary (S8): a slice, or a part that a string
    method answers (`make().split_once(":")`, `make().as_bytes()`), at the end of the one
    owner walk (`owner_walk`).

    The temporary is freed at the end of the statement, and the binding lives on. Storage
    that a local, a constant or a `var` keeps is no temporary, and a string literal is
    static storage too. The answer of a call with a `peek` return views its sources, which
    `reject_view_of_temporary` checks. An element of a `T[]` and a plain value read out of
    a part are values read out, not views.
    """
    owns = checker.types.type_class(read_type(checker, value)) is TypeClass.MOVE
    walked = owner_walk(checker, value)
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
