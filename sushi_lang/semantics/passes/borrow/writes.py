"""The gates a write must pass: can it reach the value it appears to write?"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.errors.registry import ErrorMessage
from sushi_lang.internals.report import Span
from sushi_lang.semantics.ownership import TypeClass
from sushi_lang.semantics.places import Step, is_place_call, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.typesys import ReferenceType, deref_type

from .diagnostics import parameter_escape, spelled, write_escape
from .iterators import went_on
from .reads import (chain_call_boundary, field_path, place_under_owner, read_type,
                    readonly_view_on_path, string_byte_view_receiver, view_receiver)
from .state import (
    ANY_SLOT, BorrowState, ChangeCause, HeldPlace, OwnerChange, is_poke_reference, places_overlap)

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId, ShirId

    from . import BorrowChecker
    from .state import Owner


@dataclass(frozen=True)
class ReadOnlyReceiver:
    """One kind of receiver a write cannot reach through, as DATA."""
    code: ErrorMessage                                 # the registry entry (er.ERR.CExxxx)
    matches: Callable[[BorrowState], bool]             # is the state this kind?
    note_span: Callable[[BorrowState], Optional[Span]]  # where the kind was introduced
    note: str
    help: str
    # Does the kind refuse a rebind of the NAME as well as a write THROUGH it (#590)? The
    # two positions ask different questions, and the answer splits the table in one place:
    # a name with storage of ITS OWN may be rebound -- the store lands in that storage and
    # reaches exactly what it names -- while a name that is a VIEW of another value's
    # storage may not, because the store frees a value the owner still holds.
    refuses_a_rebind: bool = False


# The five kinds, most specific first. They are disjoint by construction -- the receiver is
# never a reference parameter, neither is ever a binding, and the two binding rows split on
# `is_let_borrow` -- so the order is documentation rather than precedence.
READONLY_RECEIVERS: tuple[ReadOnlyReceiver, ...] = (
    ReadOnlyReceiver(
        # `and not ReferenceType`: a `poke self` receiver (#327) is WRITABLE and must
        # fall through this row; a `peek self` receiver falls to the CE2408 row below,
        # which names its actual mode.
        code=er.ERR.CE2421,
        matches=lambda state: (state.is_method_receiver
                               and not isinstance(state.var_type, ReferenceType)),
        note_span=lambda state: state.declared_at_span,
        note="'{name}' is the receiver of a method on this type, a read-only borrow",
        help="the write ({what}) would land on the method's private copy of the "
             "receiver; declare the receiver mutable -- `(poke self, ...)` -- and "
             "the write reaches the caller, or return the new value and let "
             "the caller store it",
    ),
    ReadOnlyReceiver(
        # A reference parameter carries its full `ReferenceType` as `var_type`, so the
        # question is answerable here and nowhere else: the typecheck pass unwraps a reference at
        # every mention, so no inferred type downstream can tell a borrow from a value.
        code=er.ERR.CE2408,
        matches=lambda state: (isinstance(state.var_type, ReferenceType)
                               and state.var_type.is_peek()),
        note_span=lambda state: state.declared_at_span,
        note="'{name}' is declared here as a read-only borrow",
        help="the write ({what}) would change the borrowed value through a read-only "
             "reference; declare it `poke` if the write must reach the owner{copy}",
        refuses_a_rebind=True,
    ),
    ReadOnlyReceiver(
        # AFTER the `peek` row and excluding every reference parameter, so `peek` keeps
        # its own code and `poke` stays writable -- the escape this code names (#298).
        code=er.ERR.CE2422,
        matches=lambda state: (state.is_borrow_param
                               and not state.is_method_receiver
                               and not isinstance(state.var_type, ReferenceType)),
        note_span=lambda state: state.declared_at_span,
        note="'{name}' is declared here, as a by-value parameter of a {callable}",
        help="the write ({what}) would land on the {callable}'s private copy of the "
             "argument; declare the parameter `poke` if the {callable} must write "
             "through it{copy}",
    ),
    ReadOnlyReceiver(
        # `and not is_let_borrow`: a match binding is a private deep copy, so the write
        # is only lost. A `let`-borrow shares the owner's data and gets CE2426 below.
        code=er.ERR.CE2414,
        matches=lambda state: (state.is_borrowed_binding
                               and not state.is_let_borrow),
        note_span=lambda state: state.bound_at_span,
        note="'{name}' is bound here, as a read-only view",
        # `{escape}` rather than a spelled `.clone()`: a type that owns a resource has
        # no clone (CE2431), so the copy route has to be asked for rather than assumed.
        # The MODES come first, because they are the escape this binding actually has.
        help="'{name}' is a view of the owner's value and not storage of its own, so "
             "the write ({what}) cannot stand; bind the payload `poke` to write "
             "through to the owner, or `nom` to take it where the match owns its "
             "scrutinee -- otherwise {escape}",
        refuses_a_rebind=True,
    ),
    ReadOnlyReceiver(
        # The fifth kind (#344). CE2412 asks "may I mutate the OWNER while the binding
        # lives?"; this asks "may I write THROUGH the binding?" -- complementary, not
        # alternatives. The write reaches storage the owner keeps, so a reallocating
        # `.push()` frees the owner's buffer twice.
        #
        # Keyed on `is_let_borrow`, NOT a non-empty `borrows_from`: a binding out of a
        # temporary records no owner name.
        code=er.ERR.CE2426,
        matches=lambda state: state.is_let_borrow,
        note_span=lambda state: state.bound_at_span,
        note="'{name}' is bound here, borrowing storage its owner keeps",
        help="the write ({what}) reaches storage another value owns and still frees, so "
             "it is lost from the owner's view, a reallocating write frees the owner's "
             "buffer, and a rebind frees a value the owner still holds; write to the "
             "owner directly -- otherwise {escape}",
        refuses_a_rebind=True,
    ),
)


def reject_readonly_write(checker: 'BorrowChecker', local: Optional[LocalId],
                          span: Optional[Span], what: str,
                          receiver: Optional[e.ShirExpr] = None,
                          *, rebind: bool = False) -> bool:
    """THE gate: a write that cannot reach the value it appears to write is rejected.

    `local` is the local that the write reaches, and the diagnostic names it by its source
    name. `rebind` names the POSITION: a write to the name itself rather than through it.
    Half the table answers differently there (`refuses_a_rebind`), which is why the
    position is an argument and not a second gate -- one of those grew beside this one
    and covered a single kind, so a match binding was rebindable and freed the owner's
    payload (#590). `receiver` is the receiver of a write through a place: the base of a
    SHIR field.
    """
    if receiver is not None and reject_write_through_view(checker, receiver, span, what):
        return True
    # The sixth kind keys on SHAPE, not on the state of a name (#352, #407): past a call
    # boundary the receiver is a temporary copy, whatever the root's mode is -- so this
    # answers BEFORE the state table, and the boundary is the diagnostic's second location.
    boundary = chain_call_boundary(receiver) if receiver is not None else None
    if boundary is not None:
        diag = checker.err.emit_with(er.ERR.CE2429, span)
        diag.note_at("the value past this expression is a temporary copy, not the "
                     "owner's storage", boundary)
        slot = _bindable_call(checker, receiver)
        if slot is not None:
            diag.help(f"the write ({what}) needs a reference: bind the place first, with "
                      f"`let poke T x = {slot}`, and write through `x`")
        else:
            diag.help(f"the write ({what}) would land on the copy and be lost; bind a "
                      "clone, mutate it, and rebuild the owner -- or mutate in place "
                      "through a nested `Own(poke ...)` reference binding where the "
                      "`Own` sits in an enum payload")
        diag.emit()
        return True
    if local is None:
        return False
    state = checker.borrow_state.get(local)
    if state is None:
        return False
    name = state.name
    if state.is_lent_iterator and not rebind:
        # The binding owns its iterator value, so a write through it moves its own cursor
        # and nothing its owners keep (#1259). A rebind would drop the value and borrow
        # another source, so it stays refused.
        return False
    for kind in READONLY_RECEIVERS:
        if not kind.matches(state):
            continue
        if rebind and not kind.refuses_a_rebind:
            return False
        callable_kind = "method" if state.is_method_param else "function"
        diag = checker.err.emit_with(kind.code, span, name=name, callable=callable_kind)
        note_span = kind.note_span(state)
        if note_span is not None:
            diag.note_at(kind.note.format(name=name, callable=callable_kind), note_span)
        diag.help(kind.help.format(name=name, what=what, callable=callable_kind,
                                   escape=write_escape(checker, name, state.var_type),
                                   copy=parameter_escape(checker, name, state.var_type)))
        diag.emit()
        return True
    return False


def _bindable_call(checker: 'BorrowChecker', receiver: e.ShirExpr) -> Optional[str]:
    """The text of the call that `receiver` crosses, when a `let poke` can bind its answer:
    `o.get()` of an `Own`, or `m.get_or_insert(k, v)`, on a place."""
    call = walk_place(receiver, Step.MEMBER | Step.INDEX).node
    owner = view_receiver(checker, call) if is_place_call(call) else None
    if owner is None or chain_call_boundary(owner) is not None:
        return None
    return spelled(checker, call)


def reject_write_through_view(checker: 'BorrowChecker', receiver: e.ShirExpr,
                              span: Optional[Span], what: str) -> bool:
    """CE2426 for a write whose receiver crosses a slice or the bytes `s.as_bytes()` (S4)."""
    view = readonly_view_on_path(checker, receiver)
    if view is None:
        return False
    text = spelled(checker, view)
    diag = checker.err.emit_with(er.ERR.CE2426, span, name=text)
    if isinstance(view, e.Slice):
        if view.loc is not None:
            diag.note_at(f"'{text}' is a slice, a read-only view of the storage of "
                         f"'{spelled(checker, view.base)}'", view.loc)
        diag.help(f"the write ({what}) would go through a view, and a growth would move "
                  "storage that the array keeps; write to the array directly, or copy the "
                  "part with `.ss(start, count)`")
    else:
        recv = string_byte_view_receiver(checker, view)
        if view.loc is not None and recv is not None:
            diag.note_at(f"'{text}' is a read-only byte view of '{spelled(checker, recv)}'",
                         view.loc)
        diag.help(f"the write ({what}) cannot change the bytes of a string; copy the bytes "
                  "with `.to_bytes()` first")
    diag.emit()
    return True


def check_owner_not_borrowed(checker: 'BorrowChecker', owner: Optional[LocalId],
                             span: Optional[Span], what: str, *,
                             place: Optional[e.ShirExpr] = None,
                             moves_storage: bool = True, is_move: bool = False,
                             spared: frozenset[Owner] = frozenset(),
                             call: Optional[ShirId] = None) -> None:
    """Reject a change to `owner` while a `let`-borrow binding reads out of it (#242), and
    log the change while an interpolation is open (`calls.check_interp`). `is_move` is a
    change that moves the owner.

    `place` is what the change writes and `moves_storage` whether it can move or free
    the storage there; together they decide whether a foreach iterator's view is hit.
    `spared` are the bindings that the change does not reach. `call` is the call that the
    change is a `poke` argument or a `poke self` receiver of.
    """
    if owner is None:
        return
    change = _log(checker, OwnerChange(
        owner, span, what, is_move, () if place is None else field_path(checker, place),
        call=call))

    def reaches(binding: BorrowState) -> bool:
        if binding.views_storage_of is not None:
            return changes_storage_of(place, moves_storage, binding.views_storage_of)
        return not (binding.held_place is not None and place is not None
                    and binding.held_place[0] == owner
                    and not places_overlap(field_path(checker, place), binding.held_place[1]))

    ended = _invalidate_bindings(checker, owner, change, reaches, spared, set())
    for binding in ended:
        binding.named_change = binding.named_change or change
    if place is None or _can_free(checker, place):
        written = HeldPlace(owner, place_under_owner(checker, place))
        _end_the_views_of(checker, ended, written, change, moves_storage, spared)
        _change_behind(checker, written, change, moves_storage, spared)


def check_place_not_borrowed(checker: 'BorrowChecker', written: HeldPlace,
                             span: Optional[Span], what: str, *, moves_storage: bool = True,
                             spared: frozenset[Owner] = frozenset(),
                             through: Optional[OwnerChange] = None) -> None:
    """`check_owner_not_borrowed` for a write that a reference makes: it reaches a binding
    only when their places overlap (`BorrowState.places`), and a foreach iterator only when
    it can move the storage of the walked container. `through` is the write of the reference
    that the change comes from."""
    change = _log(checker, OwnerChange(written.owner, span, what, path=written.place.steps,
                                       through=through))
    ended = _invalidate_bindings(checker, written.owner, change,
                                 _reaches_place(written, moves_storage), spared, set())
    _end_the_views_of(checker, ended, written, change, moves_storage, spared)
    _change_behind(checker, written, change, moves_storage, spared)


def _reaches_place(written: HeldPlace, moves_storage: bool) -> Callable[[BorrowState], bool]:
    """Whether a write of the place `written` reaches a binding, by the places that the
    binding reads."""
    owner, place = written

    def reaches(binding: BorrowState) -> bool:
        held = [each.place for each in binding.places if each.owner == owner]
        if binding.views_storage_of is not None:
            return any(place.can_move_storage_of(walked, moves_storage) for walked in held)
        return any(places_overlap(place.steps, each.steps) for each in held)

    return reaches


def _end_the_views_of(checker: 'BorrowChecker', ended: list[BorrowState], written: HeldPlace,
                      change: OwnerChange, moves_storage: bool, spared: frozenset[Owner]) -> None:
    """A change that ends a binder or a reference also ends what comes out of it, at any
    depth (#1607, #1610): the change of the place `written` is a change of the part that the
    binding reads there. A `let`-borrow lends its owners to its views, so the change reaches
    those itself (`BorrowState.lends_its_owners`)."""
    hit = {binding.local for binding in ended}
    work = [(binding, written) for binding in ended]
    while work:
        binding, (owner, place) = work.pop(0)
        if binding.local is None or binding.lends_its_owners:
            continue
        for part in dict.fromkeys(place.seen_from(held.place) for held in binding.places
                                  if held.owner == owner):
            if part is None:
                continue
            inner = HeldPlace(binding.local, part)
            work += [(view, inner) for view in _invalidate_bindings(
                checker, binding.local, change, _reaches_place(inner, moves_storage), spared,
                hit)]


def _log(checker: 'BorrowChecker', change: OwnerChange) -> OwnerChange:
    if checker.owner_changes is not None:
        checker.owner_changes.append(change)
    return change


def _can_free(checker: 'BorrowChecker', place: e.ShirExpr) -> bool:
    """Does a write of `place` replace a value that can own storage?"""
    return checker.types.type_class(deref_type(read_type(checker, place))) is TypeClass.MOVE


def _change_behind(checker: 'BorrowChecker', written: HeldPlace, change: OwnerChange,
                   moves_storage: bool, spared: frozenset[Owner]) -> None:
    """A write through a `poke` reference is a write of the place that it points into
    (#1597): the change goes on to each owner of the reference, and from an owner that is a
    reference too to its owners. It spares the reference, and what the reference spares."""
    state = checker.borrow_state.get(written.owner)
    if state is None or not is_poke_reference(state):
        return
    for held in state.places:
        check_place_not_borrowed(
            checker, HeldPlace(held.owner, held.place.then(written.place)), change.span,
            change.what if change.through else f"{change.what} through '{state.name}'",
            moves_storage=moves_storage, spared=spared | state.spares | {written.owner},
            through=change.through or change)


def _invalidate_bindings(checker: 'BorrowChecker', owner: Owner, change: OwnerChange,
                         reaches: Callable[[BorrowState], bool], spared: frozenset[Owner],
                         hit: set[Owner]) -> list[BorrowState]:
    """Invalidate each binding out of `owner` that the change `reaches`, and answer them.
    The entry of a binding stays at the owner: `invalidated_at` is a fact of one path, and a
    change on another path must find the binding too. The entry goes with the scope of the
    binding or its one report. `hit` collects the bindings that the change ended."""
    state = checker.borrow_state.get(owner)
    if state is None or not state.binding_borrows or went_on(checker, owner):
        return []
    # INVALIDATE, do not report: the change is an error only on a read AFTER it.
    # Reporting here would reject `let g = fns.get(0)??; g(10); fns.free()`.
    # An iterator comes first, so a binding it covers is left to its one report.
    ended: list[BorrowState] = []
    entries = sorted(state.binding_borrows,
                     key=lambda entry: _views_storage(checker, entry[0]) is None)
    for name, bound_at in entries:
        binding = checker.borrow_state.get(name)
        if binding is None:
            continue
        if name in spared or owner in binding.copies or not reaches(binding):
            continue
        if binding.covered_by is not None and binding.covered_by in hit:
            continue
        hit.add(name)
        ended.append(binding)
        if binding.invalidated_at is None:
            binding.invalidated_at = change.span
            binding.invalidated_by = ChangeCause(change.owner, change.what)
            binding.bound_at_span = binding.bound_at_span or bound_at
    return ended


def _views_storage(checker: 'BorrowChecker', name: LocalId) -> Optional[e.ShirExpr]:
    """The container a foreach iterator binding walks, or None for any other binding."""
    binding = checker.borrow_state.get(name)
    return binding.views_storage_of if binding is not None else None


def _place_shape(expr: Optional[e.ShirExpr]) -> Optional[tuple[str, ...]]:
    """A place as its root and its steps, every index one step: `a.b[i]` -> a, b, []."""
    walked = walk_place(expr, Step.MEMBER | Step.INDEX)
    if not isinstance(walked.node, (e.LocalRef, e.StorageRef)):
        return None
    steps = [node.name if isinstance(node, e.Field) else ANY_SLOT
             for node in reversed(walked.path)]
    root = walked.node.local if isinstance(walked.node, e.LocalRef) else walked.node.decl
    return (str(root), *steps)


def changes_storage_of(place: Optional[e.ShirExpr], moves_storage: bool,
                       viewed: e.ShirExpr) -> bool:
    """Can a change at `place` move or free the storage of the container `viewed`?

    A change at the container itself does when it moves storage; a change at a place
    that holds the container does always; a change inside the container, or beside
    it, never does. A place the walk cannot read is taken to hold the container.
    """
    changed, walked = _place_shape(place), _place_shape(viewed)
    if changed is None or walked is None:
        return True
    if walked[:len(changed)] != changed:
        return False
    return moves_storage or len(changed) < len(walked)
