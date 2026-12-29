"""The reference bindings of the borrow pass over SHIR (docs/design/ir.md 7.9, 8.2).

A reference `let` (`let peek T x = <place>`, `let poke T x = <place>`, #409) and a `peek` or
`poke` binder of a pattern (#300, #788) point INTO a place. The state of each keeps its
reference type, so a write through a `peek` reference is CE2408 and a consuming use of a
reference is CE2411. Each freezes the root of its place, its owner, to its last use: a
change of the owner before a later use is CE2412, and the reference has a region row
(`regions.py`). One `poke` reference of an owner at a time (CE2403), and no `peek` reference
beside a `poke` one (CE2407); the binders of one pattern that point into disjoint slots
share. A `poke` reference into a place that a `peek` reference roots is CE2408.

A `poke` reference `let` and a `poke` binder write their owner: each passes the write gate
(`reject_readonly_write`) and changes the owner for each view of it. A reference `let` of a
constant: a `peek` reads it, and a `poke` is CE2400 (`borrow_of_constant`). A reference
binder of a match that only borrows its scrutinee needs a scrutinee that is a place, or
`get`, `first` or `last` of a container that is one (CE2404): a match borrows a scrutinee
that it does not take and that reads storage a name keeps, a `??`, a get-out or a
read-through `or_err` of it included.
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Iterable, Optional, Sequence

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.ownership import TypeClass
from sushi_lang.semantics.places import (
    Step, is_a_place, is_place_call, slot_receiver, walk_place)
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.typesys import BorrowMode, BuiltinType, ReferenceType

from . import arms, frame_storage
from .borrows import borrow_of_constant
from .diagnostics import spelled
from .pattern_takes import owns_scrutinee
from .loans import loans_of, owner_of, place_of, seen_through
from .reads import read_type, reads_a_refused_write, view_receiver
from .regions import note_binder, note_part_view
from .kinds import BindingKind, row_of
from .state import (
    ANY_SLOT, BorrowState, HeldPlace, Place, TemporaryOwner, owners_of, places_overlap,
    record_loans)
from .writes import check_owner_not_borrowed, check_place_not_borrowed, reject_readonly_write

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId
    from sushi_lang.semantics.shir.nodes import ShirBlock

    from . import BorrowChecker
    from .state import Owner


def check_let_reference(checker: 'BorrowChecker', node: s.Assign, local: LocalId) -> None:
    """`let peek T x = <place>` / `let poke T x = <place>`: declare the reference, read its
    place, and freeze the owner of the place. A value that is no `Borrow` of a place has the
    error of `typecheck` (CE2404), and the reference then freezes nothing."""
    value = node.value
    ty = checker.local_type(local)
    mode = value.mode if isinstance(value, e.Borrow) else BorrowMode.PEEK
    state = BorrowState(name=checker.name_of(local), local=local,
                        var_type=None if ty is None else ReferenceType(ty, mode),
                        bound_at_span=node.loc, declared_at_span=node.loc,
                        kind=BindingKind.LET_REFERENCE)
    if isinstance(value, e.Borrow):
        arms.check(checker, value.place)
        frame_storage.note_reference(checker, state, value.place)
    checker.declare(state)
    checker.block_locals[-1].append(local)
    if not isinstance(value, e.Borrow) or borrow_of_constant(checker, value.place, mode):
        note_part_view(checker, state)
        return
    freeze_reference(checker, state, value.place, node.loc, writes=True)
    note_part_view(checker, state)


def freeze_reference(checker: 'BorrowChecker', state: BorrowState, place: e.ShirExpr,
            span: Optional[Span], *, writes: bool,
            siblings: frozenset[Owner] = frozenset(), rebind: bool = False,
            frame: Optional[list[tuple[Owner, Owner]]] = None,
                     bound_at: Optional[Span] = None, is_item: bool = False,
                     parts: Sequence[Place] = (Place(exact=True),)) -> bool:
    """Freeze the owner of `place` and what a view of it reads (`loans_of`) for the reference
    `state`, after the gates of the second reference and, for a `poke`, of the read-only
    root. `writes`: a `poke` changes the owner for each view of it, but not for the
    `siblings`; a `poke` into a `let`-borrow always passes the write gate. `rebind`: the
    `poke` can only rebind the name of its owner (`reject_readonly_write`). `bound_at` is
    where the owner records the binding, when that is not `span`. `is_item`: the reference is
    an item of the walk of `place`, which passed the write gate, and it writes an element.
    `parts` are the places of a binder under `place` (`bindings.binder_parts`). False when a
    gate refuses the reference, which then freezes nothing."""
    if reads_a_refused_write(checker, place):
        return False
    owner = owner_of(checker, place)
    owner_state = checker.borrow_state.get(owner) if owner is not None else None
    if owner is None or owner_state is None:
        return True
    is_poke = isinstance(state.var_type, ReferenceType) and state.var_type.is_poke()
    if is_poke:
        if pokes_through_a_peek(state, owner_state):
            reject_poke_through_peek(checker, owner_state, span)
            return False
        gated = writes or row_of(owner_state).views_owner_storage
        if gated and not is_item and reject_readonly_write(
                checker, owner, span, "take a `poke` binding",
                receiver=_owner_place(checker, place), rebind=rebind):
            return False
    if reject_a_second_writer(checker, owner_state, is_poke, span, siblings):
        return False
    if is_poke:
        owner_state.lend_for_write()
    target = _target_place(checker, place, is_item)
    if is_poke and writes and is_item:
        check_place_not_borrowed(checker, HeldPlace(owner, target), span, "take `poke`",
                                 spared=siblings)
    elif is_poke and writes:
        # A writer invalidates every value binding read out of the owner, as `f(poke x)`
        # does (#242). A `poke` into a slot that a get-out reads moves no storage of the
        # container; `get_or_insert` can move the buckets.
        check_owner_not_borrowed(checker, owner, span, "take `poke`",
                                 place=_owner_place(checker, place),
                                 moves_storage=slot_receiver(checker.answers(), place) is None,
                                 spared=siblings)
    reached = _owner_place(checker, place)
    step = Place((ANY_SLOT,), exact=True) if is_item or reached is not place else Place(exact=True)
    loans = tuple(HeldPlace(held.owner, held.place.then(step).then(part)) for part in parts
                  for held in seen_through(checker, reached, loans_of(checker, reached)))
    record_loans(checker.borrow_state, state, loans, bound_at or span,
                 checker._scope_binding_borrows[-1] if frame is None else frame)
    state.spares |= siblings
    state.extra_owners = tuple(dict.fromkeys(
        (*state.extra_owners, *(extra for extra in owners_of(loans)
                                if extra != owner and extra in state.borrows_from))))
    return True


def _target_place(checker: 'BorrowChecker', place: e.ShirExpr, is_item: bool) -> Place:
    """The place that a reference into `place` points at: an element of the container of a
    walk, the payload of an `Own`, the slot of a container, or the place itself."""
    reached = _owner_place(checker, place)
    target = place_of(checker, reached)
    if is_item or reached is not place:
        return target.then(Place((ANY_SLOT,), exact=True))
    return target


def _owner_place(checker: 'BorrowChecker', place: e.ShirExpr) -> e.ShirExpr:
    """`o.get()` binds the payload of an `Own`, and `m.get_or_insert(k, v)` and a get-out of
    a slot (`m.get(k)`) the slot of a container: the place that the write reaches is the
    receiver."""
    slot_owner = slot_receiver(checker.answers(), place)
    if slot_owner is not None:
        return slot_owner
    if is_place_call(place) and isinstance(place, e.Call) and isinstance(place.target, e.Dotted):
        return place.target.recv
    return place


def declare_reference_binders(checker: 'BorrowChecker', node: s.Match,
                              references: Iterable[tuple[LocalId, BorrowMode, Optional[Span]]],
                              roots: dict[LocalId, tuple[e.ShirExpr, ...]], body: ShirBlock,
                              frame: list[tuple[Owner, Owner]],
                              parts: dict[tuple[LocalId, int], tuple[Place, ...]]) -> None:
    """Declare each `peek` or `poke` binder of an arm: a reference into its payload, which
    freezes the owner of each of its roots (the scrutinee, or the part of an in-place tuple
    literal, one for each alternative of `|`) to its last use in the arm `body`, whatever
    the type of the payload. A match that only borrows its root needs a place there
    (CE2404): a name, a field or an element chain off one, or a get-out of a slot on one
    that is the whole scrutinee (`slot_receiver`); and a `poke` binder writes it. A match
    that owns its root freezes a local that it takes, and records a temporary. An owner
    that refuses one binder of the pattern is reported once. `parts` has the places of each
    binder under each root, by the identity of the root."""
    refused: set[Optional[Owner]] = set()
    for local, mode, written in references:
        shir_local = checker.locals.get(local)
        at = written or (shir_local.loc if shir_local is not None else None) or node.loc
        ty = checker.local_type(local)
        state = BorrowState(name=checker.name_of(local), local=local,
                            var_type=ReferenceType(ty, mode) if ty is not None else None,
                            kind=BindingKind.REFERENCE_BINDER, declared_at_span=at,
                            bound_at_span=at)
        checker.declare(state)
        for root in roots.get(local, (node.scrutinee,)):
            borrowed = not node.consumes and (not owns_scrutinee(checker, node, root)
                                              or _reads_a_name(checker, root))
            if borrowed and not is_a_place(root) and not (
                    root is node.scrutinee and slot_receiver(checker.answers(), root)):
                checker.err.emit(er.ERR.CE2404, at, expr=spelled(checker, root))
            elif borrowed or isinstance(root, e.LocalRef):
                owner = owner_of(checker, root)
                if owner not in refused and not freeze_reference(
                        checker, state, root, at, writes=not node.consumes,
                        siblings=_siblings(checker, local, root, roots),
                        rebind=_is_a_primitive_name(checker, root), frame=frame,
                        parts=_parts_in_the_slot(checker, root, parts[local, id(root)])):
                    refused.add(owner)
            else:
                record_loans(checker.borrow_state, state,
                             tuple(held for held in loans_of(checker, root)
                                   if isinstance(held.owner, TemporaryOwner)), at, frame)
        note_binder(checker, state, body)


def _parts_in_the_slot(checker: 'BorrowChecker', root: e.ShirExpr,
                       parts: tuple[Place, ...]) -> tuple[Place, ...]:
    """The `Some` that a get-out of a slot answers is no part of the container, so the place
    of a binder starts at its payload."""
    if slot_receiver(checker.answers(), root) is None:
        return parts
    return tuple(Place(part.steps[1:], part.exact) for part in parts)


def _is_a_primitive_name(checker: 'BorrowChecker', root: e.ShirExpr) -> bool:
    """Whether `root` is a local of a plain built-in type. It has no part, so a write of its
    `poke` binder is a rebind of the name: `match (n, 1):` with `(poke m, 1)`."""
    ty = read_type(checker, root)
    return (isinstance(root, e.LocalRef) and isinstance(ty, BuiltinType)
            and checker.types.type_class(ty) is not TypeClass.MOVE)


def _siblings(checker: 'BorrowChecker', local: LocalId, root: e.ShirExpr,
              roots: dict[LocalId, tuple[e.ShirExpr, ...]]) -> frozenset[Owner]:
    """The binders of the pattern that point into no storage of `local` at `root`: the slots
    of one root are disjoint, and two roots of a tuple literal can name one storage
    (`match (m, m):`)."""
    owner, path = owner_of(checker, root), place_of(checker, root).fields

    def apart(other: e.ShirExpr) -> bool:
        return (other is root or owner_of(checker, other) != owner
                or not places_overlap(place_of(checker, other).fields, path))

    return frozenset((local, *(binder for binder, held in roots.items()
                               if all(apart(other) for other in held))))


def _reads_a_name(checker: 'BorrowChecker', expr: e.ShirExpr) -> bool:
    """Whether `expr` reads storage that a name keeps, through each `??`, each get-out and
    each `or_err` of a plain payload too: a copy of such a payload is no storage of the
    match."""
    def crosses(call: e.ShirExpr) -> bool:
        resolved = checker.answers().callee_of(call.shir_id)
        callee = resolved.callee if resolved is not None else None
        return view_receiver(checker, call) is not None or (
            isinstance(callee, Builtin) and callee.method.name == "or_err")

    walked = walk_place(expr, Step.MEMBER | Step.INDEX | Step.TRY | Step.CALL,
                        crosses_call=crosses)
    return isinstance(walked.node, (e.LocalRef, e.StorageRef, e.ConstRef))


def reject_a_second_writer(checker: 'BorrowChecker', owner_state: BorrowState, is_poke: bool,
                           span: Optional[Span],
                           siblings: frozenset[Owner] = frozenset()) -> bool:
    """Report a reference beside a live one of the same owner that excludes it; True when
    reported. `poke` beside `poke` is CE2403, a mix is CE2407, and two `peek` references
    share. `siblings` are the binders of the same pattern that point into disjoint
    storage (`_siblings`)."""
    for bound_local, bound_span in list(owner_state.binding_borrows):
        bound = checker.borrow_state.get(bound_local)
        if bound_local in siblings or bound is None \
                or bound.invalidated_at is not None \
                or not isinstance(bound.var_type, ReferenceType):
            continue
        if bound.var_type.is_poke():
            code = er.ERR.CE2403 if is_poke else er.ERR.CE2407
        elif is_poke:
            code = er.ERR.CE2407
        else:
            continue
        diag = checker.err.emit_with(code, span, name=owner_state.name)
        if bound_span is not None:
            diag.note_at(f"'{bound.name}' binds it here", bound_span)
        diag.emit()
        return True
    return False


def pokes_through_a_peek(state: BorrowState, owner_state: BorrowState) -> bool:
    """Would this `poke` reference write the value of the caller through a `peek`?"""
    return (isinstance(state.var_type, ReferenceType) and state.var_type.is_poke()
            and isinstance(owner_state.var_type, ReferenceType)
            and owner_state.var_type.is_peek())


def reject_poke_through_peek(checker: 'BorrowChecker', owner_state: BorrowState,
                             span: Optional[Span]) -> None:
    """CE2408 for a `poke` reference out of a read-only borrow."""
    diag = checker.err.emit_with(er.ERR.CE2408, span, name=owner_state.name)
    if owner_state.declared_at_span is not None:
        diag.note_at(f"'{owner_state.name}' is declared here as a read-only borrow",
                     owner_state.declared_at_span)
    diag.help("a `poke` element binding would write the caller's container through a "
              "read-only borrow; declare the parameter `poke` if the elements must be "
              "written, or drop the marker and bind the element by value")
    diag.emit()
