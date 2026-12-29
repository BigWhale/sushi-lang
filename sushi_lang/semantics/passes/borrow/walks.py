"""The walks of the borrow pass over SHIR (docs/design/ir.md 7.7, 7.9).

An `IteratorValue` walk and a `Protocol` walk read a value on each round: they share one arm.
The walk is in place for a `let` that holds a lent iterator and for a place under a `poke`
reference, and the loop takes any other value. A lent iterator freezes its owners for the
loop, and its items are read-only views. Any other item is owned by the round, and so is each
answer of a `next()`.

A `Cursor` or a `HashMapCursor` makes no value. The walk reads the storage of its container
on each round, so it is a `let`-borrow of the container with a key that no source can spell:
a change that can move or free that storage and that reaches the next round is CE2412 at
the change (#956). The next round reads the container again, so a container that is a view
(a `let`, a binder, a `peek` reference) and whose owner the body changes is CE2412 too. A walk of
the answer of a call with a `peek` return freezes the owners of its sources. A walk of any other
temporary reads what only the loop keeps, and it freezes nothing (#1014).

A bare binder is a read-only view of its element (CE2414): an owning item freezes the
owner of the container to its last use, and it has a borrow region. A `peek` or a `poke`
binder is a reference into the element, with the gates of a reference. Each round makes a new
item, so the facts of the item do not go round the back edge.
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Optional, cast

from sushi_lang.internals.report import Span
from sushi_lang.semantics.ownership import Provenance, TypeClass
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import Builtin, Method
from sushi_lang.semantics.shir.loop_kind import Protocol
from sushi_lang.semantics.typesys import BorrowMode, ReferenceType

from . import arms, frame_storage
from .bindings import declare_bare_binders, release_binding_borrow
from .borrows import clear_borrows
from .consume import (
    consume, decide, held_places, source_class, temporaries_of_root, value_owners)
from .diagnostics import emit_change_under_iterator, spelled
from .expressions import reject_a_use_after_the_change
from .iterators import (
    holds_owned_storage, is_lent_iterator_param, is_producer, lent_owners, owns_its_items,
    read_owners, walks_in_place)
from .reads import (
    borrow_owner, field_path, names_an_owner, read_type, readonly_view_on_path,
    reads_a_refused_write)
from .references import freeze_reference
from .regions import note_binder
from .kinds import BindingKind
from .state import ANY_SLOT, BorrowState, HeldPlace, Place, record_owners
from .var_calls import change_by_a_drop, change_by_the_walk
from .writes import (
    check_owner_not_borrowed, reject_readonly_write, reject_write_through_view)

if TYPE_CHECKING:
    from . import BorrowChecker
    from .state import Owner


def check_direct_walk(checker: 'BorrowChecker', node: s.Loop, source: s.Items) -> None:
    """The receiver, the freeze of its owner, the binder, then the body to its fixed point."""
    from .statements import check_loop_body

    iterable = cast(e.Call, source.iterable)
    receiver = _receiver(checker, iterable)
    arms.check(checker, receiver)
    clear_borrows(checker)
    temporary = not names_an_owner(checker, receiver)
    frame: list[tuple[Owner, Owner]] = []
    walk = (_freeze_owners(checker, node, iterable, value_owners(checker, receiver), frame)
            if temporary else _freeze_owner(checker, node, receiver, iterable, frame))
    item = () if isinstance(source.binder, s.Discard) else (source.binder,)
    if item:
        _declare_item(checker, node, source, receiver, temporary, frame, walk)
        if walk is not None:
            checker.borrow_state[source.binder].covered_by = walk.local

    def at_the_back_edge() -> None:
        if walk is not None and walk.invalidated_at is not None:
            emit_change_under_iterator(checker, walk, iterable, node.loc)
        elif not temporary:
            reject_a_use_after_the_change(checker, borrow_owner(checker, receiver), receiver.loc)

    try:
        check_loop_body(checker, node.body, at_the_back_edge, per_round=frozenset(item),
                        walk=walk)
    finally:
        for owner, binding in frame:
            release_binding_borrow(checker.borrow_state.get(owner), binding)
        if walk is not None:
            checker.borrow_state.pop(walk.local, None)


def check_value_walk(checker: 'BorrowChecker', node: s.Loop, source: s.Items) -> None:
    """The iterable, the freeze of what it lends, the binder, then the body. A walk in place
    that freezes no owner reads its place again at the back edge."""
    from .statements import check_loop_body, read_views_again

    iterable = source.iterable
    arms.check(checker, iterable)
    owners = lent_owners(checker, iterable)
    in_place = walks_in_place(checker, node, iterable)
    if in_place:
        what = f"walk '{spelled(checker, iterable)}'"
        owner = borrow_owner(checker, iterable)
        if (not reject_readonly_write(checker, owner, iterable.loc, what, receiver=iterable)
                and _steps_in_place(checker, node)):
            check_owner_not_borrowed(checker, owner, iterable.loc, what, place=iterable)
    elif owners is None:
        consume(checker, iterable)
    else:
        decide(checker, iterable, Provenance.FRESH, source_class(checker, iterable))
    clear_borrows(checker)
    frozen = read_owners(checker, iterable)
    frame: list[tuple[Owner, Owner]] = []
    walk = _freeze_owners(checker, node, iterable, frozen, frame)
    item = () if isinstance(source.binder, s.Discard) else (source.binder,)
    if item:
        walked = borrow_owner(checker, iterable) if in_place else None
        dies = not in_place and _dies_with_the_loop(checker, iterable)
        # An item that leaves the function is in the storage of a `nom` parameter.
        lent = (owners or () if checker.borrowed_return is not None and not in_place and not dies
                else frozen)
        if owners is None and not in_place:
            lent = (*lent, *temporaries_of_root(checker, iterable))
        _declare_value_item(checker, node, source,
                            lent if walked is None else (*lent, walked), frame, dies)
        if walk is not None:
            checker.borrow_state[source.binder].covered_by = walk.local

    # A producer of the language over a text or a container runs no body of the program.
    runs_a_body = not is_producer(checker, iterable)
    if runs_a_body:
        change_by_the_walk(checker, node, iterable)

    def at_the_back_edge() -> None:
        if walk is not None and walk.invalidated_at is not None:
            emit_change_under_iterator(checker, walk, iterable, node.loc)
        if in_place and walk is None:
            read_views_again(checker, iterable)

    try:
        check_loop_body(checker, node.body, at_the_back_edge, per_round=frozenset(item),
                        walk=walk)
    finally:
        for owner, binding in frame:
            release_binding_borrow(checker.borrow_state.get(owner), binding)
        if walk is not None:
            checker.borrow_state.pop(walk.local, None)
    if runs_a_body and not in_place:
        change_by_a_drop(checker, read_type(checker, iterable), iterable.loc, "end the loop")


def _steps_in_place(checker: 'BorrowChecker', node: s.Loop) -> bool:
    """Does each round of the walk change the walked place? A `next(poke self)` does."""
    kind = checker.answers().loop_kind_of(node.shir_id)
    return (isinstance(kind, Protocol) and isinstance(kind.next.callee, Method)
            and kind.next.callee.receiver is Convention.INOUT)


def _freeze_owners(checker: 'BorrowChecker', node: s.Loop, iterable: e.ShirExpr,
                   owners: tuple['Owner', ...], frame: list[tuple['Owner', 'Owner']]
                   ) -> Optional[BorrowState]:
    """The state of a walk that lends: it freezes each owner for the whole loop."""
    held = tuple(owner for owner in owners if checker.borrow_state.get(owner) is not None)
    if not held:
        return None
    walk = BorrowState(name=f"<walk {node.shir_id.index}>", local=f"<walk {node.shir_id.index}>",
                       bound_at_span=iterable.loc)
    checker.declare(walk)
    record_owners(checker.borrow_state, walk, held, iterable.loc, frame,
                  held_places(checker, iterable))
    return walk


def _declare_value_item(checker: 'BorrowChecker', node: s.Loop, source: s.Items,
                        owners: tuple['Owner', ...],
                        frame: list[tuple['Owner', 'Owner']], dies: bool) -> None:
    """The binder of a value walk: a read-only view of a lent item, else an owned local of
    the body. The answer of a `next()` is owned. The item of a walk in place borrows the
    walked iterator too: a write of it in the body (`it.next()`, a rebind) changes it."""
    binder = checker.locals.get(source.binder)
    at = node.loc if binder is None or binder.loc is None else binder.loc
    if (isinstance(checker.answers().loop_kind_of(node.shir_id), Protocol)
            or owns_its_items(checker.answers().type_of(source.iterable.shir_id))):
        checker.declare(BorrowState(name=checker.name_of(source.binder), local=source.binder,
                                    var_type=checker.local_type(source.binder),
                                    declared_at_span=at))
        return
    declare_bare_binders(checker, [(source.binder, at)], {source.binder: owners},
                         node.body, frame, {source.binder: held_places(checker, source.iterable)})
    if dies:
        checker.borrow_state[source.binder].kind = BindingKind.LOOP_ITEM


def _dies_with_the_loop(checker: 'BorrowChecker', iterable: e.ShirExpr) -> bool:
    """Can an item of a walk that takes `iterable`, in a body with a `peek` return, be in
    storage that the loop frees? The caller answers for the storage that it gave to a `nom`
    parameter."""
    returned = checker.borrowed_return
    return returned is not None and holds_owned_storage(
        checker, iterable, frozenset(param for param in returned.params
                                     if is_lent_iterator_param(checker, param)))


def _receiver(checker: 'BorrowChecker', iterable: e.Call) -> e.ShirExpr:
    """The container of a direct walk: the receiver of its producer."""
    resolved = checker.answers().callee_of(iterable.shir_id)
    return cast(Builtin, resolved.callee if resolved is not None else None).recv


def _freeze_owner(checker: 'BorrowChecker', node: s.Loop, receiver: e.ShirExpr,
                  iterable: e.ShirExpr, frame: list[tuple['Owner', 'Owner']]
                  ) -> Optional[BorrowState]:
    """The state of the walk, which freezes the owner of the container for the whole loop.
    None for a container that no local owns: a constant does not change."""
    owner = borrow_owner(checker, receiver)
    if owner is None or checker.borrow_state.get(owner) is None:
        return None
    walk = BorrowState(name=f"<walk {node.shir_id.index}>", local=f"<walk {node.shir_id.index}>",
                       bound_at_span=iterable.loc, views_storage_of=receiver)
    checker.declare(walk)
    record_owners(checker.borrow_state, walk, (owner,), iterable.loc, frame,
                  held_places(checker, receiver))
    return walk


def _declare_item(checker: 'BorrowChecker', node: s.Loop, source: s.Items,
                  receiver: e.ShirExpr, temporary: bool,
                  frame: list[tuple['Owner', 'Owner']], walk: Optional[BorrowState]) -> None:
    """The binder of the walk, in the state of its mode. A `poke` item writes an element of
    the container for each view of it, and spares its own `walk` (#1598)."""
    binder = checker.locals.get(source.binder)
    at = node.loc if binder is None or binder.loc is None else binder.loc
    if isinstance(source.by, s.Bare):
        owners = {source.binder: temporaries_of_root(checker, receiver) if temporary
                  else value_owners(checker, receiver)}
        element = Place((_element_step(source.iterable),), exact=True)
        places = tuple(HeldPlace(held.owner, held.place.then(element))
                       for held in held_places(checker, receiver))
        declare_bare_binders(checker, [(source.binder, at)], owners, node.body, frame,
                             {source.binder: places})
        item = checker.borrow_state.get(source.binder)
        owner = borrow_owner(checker, receiver)
        if item is not None and owner is not None and not temporary:
            item.held_place = (owner, field_path(checker, receiver))
        return
    written = source.by.loc or at
    ty = checker.local_type(source.binder)
    state = BorrowState(name=checker.name_of(source.binder), local=source.binder,
                        var_type=None if ty is None else ReferenceType(ty, source.by.mode),
                        bound_at_span=at, declared_at_span=written)
    checker.declare(state)
    frame_storage.note_item(checker, state, receiver)
    refused = _refuses_a_poke_item(checker, source, receiver, written, temporary)
    if temporary:
        record_owners(checker.borrow_state, state, temporaries_of_root(checker, receiver),
                      written, frame)
    elif not refused:
        freeze_reference(checker, state, receiver, written, is_item=True, frame=frame,
                         writes=_item_can_free(checker, ty, receiver), bound_at=at,
                         siblings=frozenset() if walk is None else frozenset((walk.local,)))
    note_binder(checker, state, node.body)


def _item_can_free(checker: 'BorrowChecker', ty: object, receiver: e.ShirExpr) -> bool:
    """Can a write of a `poke` item free storage that a view reads? Not for an item that
    owns nothing, and an item over a slice is refused (CE2426)."""
    return (checker.types.type_class(ty) is TypeClass.MOVE
            and readonly_view_on_path(checker, receiver) is None)


def _element_step(iterable: e.ShirExpr) -> str:
    """The step from a container to an item of its walk. No reference points into a key."""
    target = iterable.target if isinstance(iterable, e.Call) else None
    return "[key]" if isinstance(target, e.Dotted) and target.name == "keys" else ANY_SLOT


def _refuses_a_poke_item(checker: 'BorrowChecker', source: s.Items, receiver: e.ShirExpr,
                         span: Optional[Span], temporary: bool) -> bool:
    """A `poke` item is a write position, so its container must be writable. A slice is
    CE2426, and the loop still binds the item. A read-only root is the answer of the
    read-only gate, and the item then freezes nothing."""
    if not (isinstance(source.by, s.Ref) and source.by.mode is BorrowMode.POKE):
        return False
    if reads_a_refused_write(checker, receiver):
        return True
    what = "take a `poke` item"
    if reject_write_through_view(checker, receiver, span, what) or temporary:
        return False
    return reject_readonly_write(checker, borrow_owner(checker, receiver), span, what)
