"""What a view of a value reads: `loans_of`, the one answer of line 1 of the borrow rule. A loan
is one owner and the place under it (`HeldPlace`). `LOAN_ARMS` has one arm for each SHIR
expression class (gate `tests/unit/test_borrow_loans_of_is_total.py`), and the private functions
below are the arms and their walks. The answer of each arm and ruling R1 are in
docs/design/borrow-model.md 10f."""

from __future__ import annotations
from typing import AbstractSet, Callable, Iterable, Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.semantics.borrowed_return import RECEIVER_POSITION, call_sources
from sushi_lang.semantics.method_effects import gets_a_slot, receiver_convention
from sushi_lang.semantics.ownership import TypeClass
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.places import Walked, is_place_call, walk_place, Step
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin, Method
from sushi_lang.semantics.typesys import IteratorType, deref_type

from .callees import (
    IteratorCall, builtin_of, callee_of, is_iterator_call, is_iterator_clone, iterator_call_of)
from .iterator_calls import (
    adapter_inputs, binds_a_type_parameter, holds_an_iterator, is_lent_iterator_param, over_text,
    payload_inputs, split_delimiter)
from .kinds import IteratorBorrows, row_of
from .reads import OWNER_STEPS, read_type, storage_state, view_receiver
from .state import (
    ANY_SLOT, HeldPlace, Place, TemporaryOwner, fresh_temporary, owners_of, record_loans)

if TYPE_CHECKING:
    from . import BorrowChecker
    from .state import BorrowState, Owner

Loans = tuple[HeldPlace, ...]


def loans_of(checker: 'BorrowChecker', value: e.ShirExpr) -> Loans:
    """What a view of `value` reads: each owner, with the place under it."""
    arm = LOAN_ARMS.get(type(value))
    if arm is None:
        er.raise_internal_error("CE0000", span=getattr(value, "loc", None),
                                detail=f"no loan arm for {type(value).__name__}")
    return arm(checker, value)


# ---------------------------------------------------------------------------------------
# The arms


def _static(_checker: 'BorrowChecker', _value: e.ShirExpr) -> Loans:
    """A literal and a constant: storage that the program keeps for its whole run."""
    return ()


def _temporary(_checker: 'BorrowChecker', value: e.ShirExpr) -> Loans:
    """A new value: it is freed at the end of its statement."""
    return (HeldPlace(TemporaryOwner(value.shir_id, value), Place()),)


def _place(checker: 'BorrowChecker', value: e.ShirExpr) -> Loans:
    """A place, a call and a `??`: what the end of the owner walk reads, with the steps."""
    lent = _lent_owners(checker, value)
    owners = lent if lent is not None else _owners_of_root(checker, value)
    return _as_loans(owners, _held_places(checker, value))


def _borrow(checker: 'BorrowChecker', value: e.Borrow) -> Loans:
    """A `peek` or `poke` of a place reads the place."""
    return loans_of(checker, value.place)


LOAN_ARMS: dict[type, Callable[['BorrowChecker', e.ShirExpr], Loans]] = {
    e.Lit: _static,
    e.ConstRef: _static,
    e.LocalRef: _place,
    e.StorageRef: _place,
    e.Field: _place,
    e.Index: _place,
    e.Slice: _place,
    e.Call: _place,
    e.Try: _place,
    e.Take: _place,
    e.Borrow: _borrow,
    e.GlobalRef: _temporary,
    e.Unary: _temporary,
    e.Binary: _temporary,
    e.Cast: _temporary,
    e.Lambda: _temporary,
    e.StructInit: _temporary,
    e.EnumInit: _temporary,
    e.TupleInit: _temporary,
    e.ArrayInit: _temporary,
    e.Range: _temporary,
    e.Interp: _temporary,
    e.Hole: _temporary,
}


def _as_loans(owners: Iterable['Owner'], places: Iterable[HeldPlace]) -> Loans:
    """Each owner with the places under it that `places` knows, or the whole of it."""
    places = tuple(places)
    found: list[HeldPlace] = []
    for owner in dict.fromkeys(owners):
        known = tuple(held for held in places if held.owner == owner)
        found.extend(known or (HeldPlace(owner, Place()),))
    return tuple(found)


def record_let(checker: 'BorrowChecker', binding: 'BorrowState', value: e.ShirExpr) -> None:
    """Record what a `let` of a view of `value` reads. With no loan, it reads only storage that
    the program keeps for its whole run. No rebind changes that: rule S9 gives such a name only
    a view of a part of itself."""
    loans = loans_of(checker, value)
    record_loans(checker.borrow_state, binding, loans)
    binding.reads_static = not loans


Behind = Callable[['Owner'], Optional[tuple[Loans, bool]]]


def loan_closure(loans: Iterable[HeldPlace], behind: Behind) -> Loans:
    """`loans`, and through each owner that is a view itself, the loans of that view, with
    the places composed (R1): the `Loan` rows of a view. `behind(owner)` gives the places
    that the view `owner` reads, and whether it is a lent iterator, which reads any part of
    what it walks; None when `owner` is no view."""
    found: dict[HeldPlace, None] = {}

    def add(held: HeldPlace, chain: frozenset['Owner']) -> None:
        if held in found:
            return
        found[held] = None
        view = behind(held.owner)
        if view is None:
            return
        places, walks = view
        for under in places:
            if under.owner == held.owner or under.owner in chain:
                continue
            place = Place(under.place.steps) if walks else under.place.then(held.place)
            add(HeldPlace(under.owner, place), chain | {under.owner})

    for held in loans:
        add(held, frozenset({held.owner}))
    return tuple(found)


# ---------------------------------------------------------------------------------------
# The owner walk


def read_walk(checker: 'BorrowChecker', node: object) -> Walked:
    """The one walk from a value to what it reads out of. It crosses each field, element and
    slice step, each `??`, each call whose answer is a view of its receiver (`view_receiver`)
    and each read-through `or_err`. It ends at a name, at a call with a `peek` return, or at a
    temporary. SLIR walks the same steps (`slir/lower_views._root_of_view`)."""
    from .consume import read_through_receiver, spends_a_local
    if isinstance(node, e.Take):
        node = node.place
    walked = walk_place(node, OWNER_STEPS, crosses_call=lambda call: (
        checker.answers().sources_of(call.shir_id) is None
        and (view_receiver(checker, call) is not None
             or read_through_receiver(checker, call) is not None)))
    # A `??` that spends an owned local makes a new value (#1655): the walk ends there, at
    # a temporary, and not at the local.
    for at, step in enumerate(walked.path):
        if isinstance(step, e.Try) and spends_a_local(checker, step):
            return Walked(step, walked.path[:at])
    return walked


def owner_of(checker: 'BorrowChecker', node: object) -> Optional['Owner']:
    """The owner that a borrow or a change of the SHIR place `node` is counted on: the root
    local, or the symbol of the global of the root `var`, at the end of `read_walk`. None for
    a temporary."""
    walked = read_walk(checker, node)
    if isinstance(walked.node, e.StorageRef):
        return storage_state(checker, walked.node).local
    return walked.local


def place_of(checker: 'BorrowChecker', node: object) -> Place:
    """The place of `node` under its owner (`owner_of`), with its element steps. A slice
    reads the storage of its base, so it is no step. A call of a slot (`m.get(k)`,
    `o.get()`) is any part of an element, and any other call any part of its receiver.
    `Place.fields` is the field path of a change (`OwnerChange.reaches`)."""
    walked = read_walk(checker, node)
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
    callee = builtin_of(checker, step)
    return callee is not None and (gets_a_slot(callee.method) or is_place_call(step))


def names_an_owner(checker: 'BorrowChecker', node: object) -> bool:
    """Whether `read_walk` ends at a name: a local, a constant or a `var`."""
    return isinstance(read_walk(checker, node).node, (e.LocalRef, e.ConstRef, e.StorageRef))


def borrowed_call(checker: 'BorrowChecker', node: object) -> Optional[e.Call]:
    """The call of a callable with a `peek` return that `node` reads out of, or None: the
    end of `read_walk` when it is such a call."""
    node = read_walk(checker, node).node
    if isinstance(node, e.Call) and checker.answers().sources_of(node.shir_id) is not None:
        return node
    return None


# ---------------------------------------------------------------------------------------
# A place and a name


def _owners_of_root(checker: 'BorrowChecker', root: e.ShirExpr) -> tuple['Owner', ...]:
    """The owners of what a view reads out of `root`. A root that is a temporary owns it. A
    view of a literal, and an iterator over one, has no owner."""
    owners = _value_owners(checker, root)
    if (owners or names_an_owner(checker, root) or borrowed_call(checker, root) is not None
            or _lent_owners(checker, root) is not None
            or isinstance(read_walk(checker, root).node, e.Lit)):
        return owners
    return (TemporaryOwner(root.shir_id, root),)


def _value_owners(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple['Owner', ...]:
    """The owners of the sources of a borrowed call, else the owner of the place and its
    owners, and the owners of a lent iterator that no name holds."""
    call = borrowed_call(checker, value)
    if call is not None:
        return _call_owners(checker, call)
    owner = owner_of(checker, value)
    return (_lent_owners(checker, value) or () if owner is None
            else _view_owners(checker, owner))


def _view_owners(checker: 'BorrowChecker', owner: 'Owner') -> tuple['Owner', ...]:
    """`owner`, and the owners that a view out of it reads through it."""
    return (owner, *_owners_of_owner(checker, owner))


def _owners_of_owner(checker: 'BorrowChecker', owner: 'Owner') -> tuple['Owner', ...]:
    """The owners of `owner` that a view out of it reads too: those of a name that lends its
    owners (`KindRow.lends_its_owners`), and its temporaries."""
    state = checker.borrow_state.get(owner)
    if state is None:
        return ()
    return (*(state.borrows_from if row_of(state).lends_its_owners else ()),
            *state.temporaries)


def seen_through(checker: 'BorrowChecker', place: e.ShirExpr, loans: Loans) -> Loans:
    """What a view INTO `place` reads, from the `loans` of `place`: a view into a name that
    holds a lent iterator reads the storage of the iterator, which the name owns, and the
    temporaries that it holds. A move of the iterator reads what the iterator borrows."""
    owner = owner_of(checker, place)
    if owner is None or not is_lent(checker, place):
        return loans
    return (HeldPlace(owner, place_of(checker, place)),
            *(held for held in loans if isinstance(held.owner, TemporaryOwner)))


def _held_places(checker: 'BorrowChecker', value: object) -> Loans:
    """The places that a view of `value` reads out of. The answer of a call (a borrowed
    return, a lent iterator) can read any part of what its receiver and its arguments name."""
    owner = owner_of(checker, value)
    if owner is not None:
        return _places_through(checker, owner, place_of(checker, value))
    call = read_walk(checker, value).node
    if not isinstance(call, e.Call):
        return ()
    sources = [arg.value for arg in call.args]
    if isinstance(call.target, e.Dotted):
        sources.append(call.target.recv)
    return tuple(HeldPlace(held.owner, Place(held.place.steps))
                 for source in sources for held in _held_places(checker, source))


def _places_through(checker: 'BorrowChecker', owner: 'Owner', place: Place) -> Loans:
    """`place` under `owner`, and under the owners of a `let`-borrow `owner`. An iterator
    that `owner` holds reads any part of what it walks."""
    state = checker.borrow_state.get(owner)
    row = None if state is None else row_of(state)
    behind = state.places if row is not None and row.views_owner_storage else ()
    return (HeldPlace(owner, place),
            *(HeldPlace(held.owner, Place(held.place.steps) if row.owns_value_and_borrows
                        else held.place.then(place)) for held in behind))


# ---------------------------------------------------------------------------------------
# A write on the way to a place


def changes_what_it_reads(checker: 'BorrowChecker', node: object) -> bool:
    """Whether a call that the view `node` reads through writes an operand before it answers the
    view: a built-in method on the path (`m.get_or_insert(k, v)`), the call with a `peek` return
    that ends the path, or a source of that call. An argument that the view does not read, as a
    bound of a slice, does not count."""
    walked = read_walk(checker, node)
    if any(_writes_an_operand(checker, step) for step in (*walked.path, walked.node)
           if isinstance(step, e.Call)):
        return True
    return isinstance(walked.node, e.Call) and any(
        changes_what_it_reads(checker, source)
        for _, source in call_sources(checker.answers(), walked.node))


def _writes_an_operand(checker: 'BorrowChecker', call: e.Call) -> bool:
    """Whether a call takes its receiver or an argument by `poke`."""
    callee = callee_of(checker, call)
    if isinstance(callee, Method) and callee.receiver is Convention.INOUT:
        return True
    if isinstance(callee, Builtin) and receiver_convention(callee.method) is Convention.INOUT:
        return True
    return any(arg.marker is Convention.INOUT for arg in call.args)


def reads_a_refused_write(checker: 'BorrowChecker', node: object) -> bool:
    """Whether the place `node` goes through a call that writes its receiver and that the
    write gate refused (`m.get_or_insert(k, v)` on a read-only map)."""
    return any(step.shir_id in checker.refused_writes
               for step in read_walk(checker, node).path)


def owner_state(checker: 'BorrowChecker', node: object) -> Optional[BorrowState]:
    """The state of the owner that a borrow of `node` is counted on (`owner_of`)."""
    owner = owner_of(checker, node)
    return checker.borrow_state.get(owner) if owner is not None else None


# ---------------------------------------------------------------------------------------
# A call with a `peek` return


def _call_owners(checker: 'BorrowChecker', call: e.Call) -> tuple['Owner', ...]:
    """The owners that the answer of a call with a `peek` return views: the owners of each
    source, and none for a literal or for an owned iterator, which goes to the callee. The item
    of `it.next()` views the owners of a lent iterator, and the iterator too when
    `item_borrows_iterator`, and then not what the iterator only copies."""
    lent_positions = checker.answers().lent_positions_of(call.shir_id)
    owners: tuple['Owner', ...] = ()
    for position, source in call_sources(checker.answers(), call):
        inner = borrowed_call(checker, source)
        found: tuple['Owner', ...] = ()
        walked = (_lent_owners(checker, source) if position == RECEIVER_POSITION
                  and builtin_of(checker, call) is not None else None)
        if position in lent_positions:
            found = _lent_owners(checker, source) or ()
        elif walked is not None:
            found = walked
            if item_borrows_iterator(checker, source) and names_an_owner(checker, source):
                owner = owner_of(checker, source)
                copied = _copied_owners(checker, source, found)
                found = (*(each for each in found if each not in copied),
                         *(_view_owners(checker, owner) if owner is not None else ()))
        elif inner is not None:
            found = _call_owners(checker, inner)
        elif names_an_owner(checker, source):
            owner = owner_of(checker, source)
            found = _view_owners(checker, owner) if owner is not None else ()
        elif not isinstance(source, e.Lit):
            found = (TemporaryOwner(source.shir_id, source),)
        owners += tuple(owner for owner in found if owner not in owners)
    return owners


def fresh_temporary_of(checker: 'BorrowChecker', loans: Loans) -> Optional[e.ShirExpr]:
    """The first temporary of this statement that `loans` read (`state.fresh_temporary`)."""
    return fresh_temporary(checker.borrow_state, owners_of(loans))


# ---------------------------------------------------------------------------------------
# A lent iterator


def is_lent(checker: 'BorrowChecker', value: object) -> bool:
    """Is `value` a lent iterator: a new value that owns its state and borrows its owners?"""
    return _lent_owners(checker, value) is not None


def _lent_owners(checker: 'BorrowChecker', value: object) -> Optional[tuple['Owner', ...]]:
    """The owners that a lent iterator borrows, or None when `value` is no lent iterator."""
    call = borrowed_call(checker, value)
    if call is not None:
        return (_call_owners(checker, call) if holds_an_iterator(read_type(checker, value))
                else None)
    if isinstance(value, e.LocalRef):
        state = checker.borrow_state.get(value.local)
        return ((*state.borrows_from, *state.temporaries)
                if state is not None and row_of(state).owns_value_and_borrows else None)
    if isinstance(value, e.Try):
        return _lent_owners(checker, value.inner)
    found = iterator_call_of(checker, value)
    return None if found is None else LENT_OWNERS[found[0]](checker, value, found[1])


def _producer_owners(checker: 'BorrowChecker', node: e.Call,
                     callee: Builtin) -> Optional[tuple['Owner', ...]]:
    """The owners of a producer over a place: the owners of the place, and for `split` the
    owners of a delimiter place too. None over a temporary: the iterator is owned."""
    if not over_text(checker, node):
        return _container_owners(checker, callee.recv)
    owners = _text_owners(checker, callee.recv)
    delimiter = split_delimiter(checker, node)
    found = _text_owners(checker, delimiter) if delimiter is not None else None
    if owners is not None and found is not None:
        owners = (*owners, *(owner for owner in found if owner not in owners))
    return owners


def _clone_owners(checker: 'BorrowChecker', _node: e.Call,
                  callee: Builtin) -> Optional[tuple['Owner', ...]]:
    return _read_owners(checker, callee.recv)


def _adapter_owners(checker: 'BorrowChecker', node: e.Call,
                    callee: Builtin) -> Optional[tuple['Owner', ...]]:
    return _owners_of_each(_lent_owners(checker, source)
                           for source in adapter_inputs(node, callee))


def _payload_owners(checker: 'BorrowChecker', node: e.Call,
                    callee: Builtin) -> Optional[tuple['Owner', ...]]:
    # A view at a position that takes it has an error of its own.
    owners_of_input = _lent_owners if callee.method.nom_self else _read_owners
    return _owners_of_each(owners_of_input(checker, source)
                           for source in payload_inputs(checker, node, callee))


#: The owners that each iterator call borrows, or None when its answer is not lent.
LENT_OWNERS: dict[IteratorCall, Callable[['BorrowChecker', e.Call, Builtin],
                                         Optional[tuple['Owner', ...]]]] = {
    IteratorCall.PRODUCER: _producer_owners,
    IteratorCall.CLONE: _clone_owners,
    IteratorCall.ADAPTER: _adapter_owners,
    IteratorCall.PAYLOAD: _payload_owners,
}


def reads_in_place(checker: 'BorrowChecker', text: e.ShirExpr) -> bool:
    """Does a producer read the text `text` where it is? A temporary goes to the producer."""
    return _text_owners(checker, text) is not None


def _text_owners(checker: 'BorrowChecker', text: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners of a text that a producer reads where it is: a place, or the answer of a
    call with a `peek` return whose sources are no temporary (a literal has no owner). None
    for a temporary, which the producer takes."""
    if names_an_owner(checker, text):
        return _owners_through(checker, owner_of(checker, text))
    root = read_walk(checker, text).node
    if isinstance(root, e.Try):
        # The payload of a `??` that spends an owned local is a temporary of the statement
        # (#1655): the producer reads it in place while the statement lives, and a `let` of
        # the iterator is refused (`reject_view_of_temporary`).
        return (TemporaryOwner(root.shir_id, root),)
    owners = _answer_owners(checker, text)
    return None if fresh_temporary(checker.borrow_state, owners or ()) is not None else owners


def _container_owners(checker: 'BorrowChecker',
                      container: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners of a container that a producer reads where it is: a place, or the answer of a
    call with a `peek` return that owns. An answer that owns nothing (a fixed array of plain
    elements) is a copy, which the producer takes as it takes a temporary."""
    if names_an_owner(checker, container):
        return _owners_through(checker, owner_of(checker, container))
    if checker.types.type_class(read_type(checker, container)) is not TypeClass.MOVE:
        return None
    return _answer_owners(checker, container)


def _answer_owners(checker: 'BorrowChecker',
                   value: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners that a read out of the answer of a call with a `peek` return views, or None
    when `value` is no such read. A source that is a temporary lives to the end of the
    statement, and a `let` of the view is refused (`reject_view_of_temporary`)."""
    call = borrowed_call(checker, value)
    return None if call is None else _call_owners(checker, call)


def _owners_through(checker: 'BorrowChecker', owner: Optional['Owner']) -> tuple['Owner', ...]:
    """The owners that a borrow of `owner` freezes: the owners of a lent iterator, else
    `owner`, and the owners of a view."""
    if owner is None:
        return ()
    state = checker.borrow_state.get(owner)
    if state is not None and row_of(state).owns_value_and_borrows:
        return (*state.borrows_from, *state.temporaries)
    return _view_owners(checker, owner)


def _owners_of_each(inputs: Iterable[Optional[tuple['Owner', ...]]]
                    ) -> Optional[tuple['Owner', ...]]:
    """The owners of each lent input, or None with no lent input."""
    lent = [owners for owners in inputs if owners is not None]
    return tuple(dict.fromkeys(owner for owners in lent for owner in owners)) if lent else None


def _read_owners(checker: 'BorrowChecker',
                 source: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners of the iterator in `source`, which a call reads and does not take: a lent
    iterator, or a view of one."""
    found = _lent_owners(checker, source)
    return found if found is not None else _viewed_owners(checker, source)


def _viewed_owners(checker: 'BorrowChecker',
                   source: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners of a clone or a lazy adapter of `source`, a name that is no lent iterator
    itself, under each `??`: a parameter, or a view of an iterator that can be lent."""
    root = walk_place(source, Step.TRY).node
    return _owners_behind(checker, root.local) if isinstance(root, e.LocalRef) else None


def _owners_behind(checker: 'BorrowChecker',
                   local: 'Owner') -> Optional[tuple['Owner', ...]]:
    """What the iterator that `local` holds or views borrows, or None when it cannot be lent:
    the owners of a lent iterator, a parameter that is not `nom`, the owners that a binder into
    a lent temporary freezes, and the same through each view of a whole iterator or of the
    `Result` that holds it. An iterator in a container or in a field is owned."""
    state = checker.borrow_state.get(local)
    if state is None or not holds_an_iterator(deref_type(state.var_type)):
        return None
    borrows = row_of(state).iterator_borrows
    behind = BEHIND.get(borrows)
    if behind is None:
        er.raise_internal_error("CE0000", span=state.declared_at_span,
                                detail=f"no row of BEHIND for {borrows.name}")
    return behind(checker, local, state)


def _its_owners(_checker: 'BorrowChecker', _local: 'Owner',
                state: 'BorrowState') -> tuple['Owner', ...]:
    return (*state.borrows_from, *state.temporaries)


def _itself(checker: 'BorrowChecker', local: 'Owner',
            _state: 'BorrowState') -> Optional[tuple['Owner', ...]]:
    return None if binds_a_type_parameter(checker, local) else (local,)


def _behind_its_views(checker: 'BorrowChecker', local: 'Owner',
                      state: 'BorrowState') -> Optional[tuple['Owner', ...]]:
    found = []
    for held in state.places:
        if held.owner == local:     # a rebind to a view of a part of itself
            continue
        behind = _owners_behind(checker, held.owner)
        if behind is not None and (held.place == Place(exact=True)
                                   or _holds_a_result(checker, held.owner)):
            found.append(behind)
    return _owners_of_each(found)


def _its_owners_and_behind_its_views(checker: 'BorrowChecker', local: 'Owner',
                                     state: 'BorrowState') -> Optional[tuple['Owner', ...]]:
    return _owners_of_each((_its_owners(checker, local, state),
                            _behind_its_views(checker, local, state)))


#: What `_owners_behind` answers for each `IteratorBorrows`.
BEHIND: dict[IteratorBorrows, Callable[['BorrowChecker', 'Owner', 'BorrowState'],
                                       Optional[tuple['Owner', ...]]]] = {
    IteratorBorrows.OWNERS: _its_owners,
    IteratorBorrows.OWNERS_AND_VIEWS: _its_owners_and_behind_its_views,
    IteratorBorrows.ITSELF: _itself,
    IteratorBorrows.NOTHING: lambda _checker, _local, _state: None,
    IteratorBorrows.VIEWS: _behind_its_views,
}


def _holds_a_result(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    """Is `owner`, which holds an iterator, a `Result`? Its iterator is then its payload."""
    return not isinstance(deref_type(checker.borrow_state[owner].var_type), IteratorType)


def reads_lent_iterator(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Can `value`, which a call reads and does not take, be a lent iterator or a view of one?"""
    return _read_owners(checker, value) is not None


def owns_itself_and_borrows(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Does `value` own itself and borrow: a lent iterator, a parameter written as
    `Iterator@(...)`, the `Result` that holds one, or another name for one of them? A temporary
    has no state, so its expression decides. It borrows when its loans are not empty, or when it
    is a parameter that borrows the storage of the caller."""
    if not reads_lent_iterator(checker, value):
        return False
    if loans_of(checker, value):
        return True
    root = walk_place(value, Step.TRY).node
    state = (checker.borrow_state.get(root.local) if isinstance(root, e.LocalRef)
             else None)
    return state is not None and row_of(state).borrows_itself


def can_be_lent(checker: 'BorrowChecker', local: 'Owner') -> bool:
    """Can another name read the iterator that `local` holds or views as a lent one? A call
    gives a parameter whose written type binds a type parameter no lent iterator (CE2449)."""
    owners = _owners_behind(checker, local)
    return owners is not None and not (len(owners) == 1
                                       and binds_a_type_parameter(checker, owners[0]))


def adapts_a_view(checker: 'BorrowChecker', value: object) -> bool:
    """Is `value` a lazy adapter over a view of an iterator that can be lent? The adapter
    takes its input, so the view has its CE2411 there."""
    callee = builtin_of(checker, value)
    if callee is None or not is_iterator_call(checker, value, IteratorCall.ADAPTER):
        return False
    return any(adapts_a_view(checker, source)
               or _lent_owners(checker, source) is None
               and _viewed_owners(checker, source) is not None
               for source in adapter_inputs(value, callee))


# ---------------------------------------------------------------------------------------
# What a clone only copies


def _whole_view_of(checker: 'BorrowChecker', local: 'Owner') -> frozenset['Owner']:
    """The names whose whole value `local` views (R1: such a view is another name for each of
    them). Empty for a name that owns its value, a lent iterator included, and for a view
    of a part."""
    state = checker.borrow_state.get(local)
    if (state is None or row_of(state).owns_value_and_borrows
            or row_of(state).iterator_borrows.borrows_the_owners_of_the_name):
        return frozenset()
    held = [view for view in state.places if view.owner != local]
    if not held or any(view.place != Place(exact=True) for view in held):
        return frozenset()
    return frozenset(view.owner for view in held)


def name_behind(checker: 'BorrowChecker', local: 'Owner') -> 'Owner':
    """The name that `local` is another name for (R1): through each view of the whole of one
    other name, to a name that is no such view. A name that owns its value is itself."""
    seen = {local}
    while True:
        behind = _whole_view_of(checker, local)
        if len(behind) != 1:
            return local
        (owner,) = behind
        if owner in seen or isinstance(owner, TemporaryOwner):
            return local
        seen.add(owner)
        local = owner


def is_a_name_for(checker: 'BorrowChecker', local: 'Owner', names: AbstractSet['Owner']) -> bool:
    """Is `local` one of `names`, or a view of the whole of one, through each view (R1)?"""
    if local in names:
        return True
    behind = _whole_view_of(checker, local) if names else frozenset()
    return bool(behind) and all(is_a_name_for(checker, owner, names) for owner in behind)


def clone_copies(checker: 'BorrowChecker', value: e.ShirExpr,
                 loans: Loans) -> frozenset['Owner']:
    """The owners of `loans` of the lent iterator `value` that are parameters of the body and
    that it reads only through a clone. The clone owns a copy of the storage that the parameter
    owns, and the caller keeps the storage that it borrows, so no change of the parameter ends
    the iterator (iteration.md ruling 10). The parameter stays an owner for CE2411 and CE2443."""
    return _copied_owners(checker, value, owners_of(loans))


def _copied_owners(checker: 'BorrowChecker', value: e.ShirExpr,
                   owners: Iterable['Owner']) -> frozenset['Owner']:
    params = {param.local for param in checker.body.params}
    return frozenset(owner for owner in owners
                     if owner in params and not _reads_the_storage_of(checker, value, owner))


def _reads_the_storage_of(checker: 'BorrowChecker', value: e.ShirExpr, owner: 'Owner') -> bool:
    """Can the lent iterator `value` read storage that the parameter `owner` owns? A producer
    over an item and the answer of a call with a `peek` return can. A `??` reads what it
    unwraps, and a view of the whole of a name is another name for it (R1)."""
    unwrapped = walk_place(value, Step.TRY).node
    if not isinstance(unwrapped, e.LocalRef):
        value = unwrapped
    if isinstance(value, e.LocalRef):
        state = checker.borrow_state.get(name_behind(checker, value.local))
        return state is None or owner not in state.copies
    if owner not in (_lent_owners(checker, value) or ()):
        return False
    match iterator_call_of(checker, value):
        case IteratorCall.CLONE, _:
            root = walk_place(value, Step.CALL,
                              crosses_call=lambda call: is_iterator_clone(checker, call)).node
            if isinstance(root, e.LocalRef) and is_a_name_for(checker, root.local, {owner}):
                return False
            return _reads_the_storage_of(checker, root, owner)
        case IteratorCall.ADAPTER, callee:
            return any(_reads_the_storage_of(checker, source, owner)
                       for source in adapter_inputs(value, callee))
        case IteratorCall.PAYLOAD, callee if callee.method.name == "clone":
            # The clone of a `Result` that holds an iterator clones the iterator (#1658).
            return any(not (isinstance(source, e.LocalRef)
                            and is_a_name_for(checker, source.local, {owner}))
                       and _reads_the_storage_of(checker, source, owner)
                       for source in payload_inputs(checker, value, callee))
    return True


# ---------------------------------------------------------------------------------------
# The storage that an iterator owns


def item_borrows_iterator(checker: 'BorrowChecker', iterator: e.ShirExpr) -> bool:
    """Does the item of `iterator.next()` borrow the iterator (iteration.md ruling 12)? It
    does when the iterator can own storage: an iterator that is not lent, and a lent iterator
    with an owned source anywhere in its adapter tree. A `nom` parameter is the owner of its
    item already."""
    if isinstance(iterator, e.LocalRef) and is_lent_iterator_param(checker, iterator.local):
        return False
    return holds_owned_storage(checker, iterator)


def holds_owned_storage(checker: 'BorrowChecker', iterator: e.ShirExpr,
                        params: AbstractSet['Owner'] = frozenset()) -> bool:
    """Can an owned source be in the adapter tree of `iterator`? The iterator of a parameter can
    own storage, because the caller can give an owned one; `params` are the parameters whose
    storage the caller answers for. The answer of a call with a `peek` return holds what each
    source iterator holds (docs/design/iteration.md, ruling 12)."""
    iterator = walk_place(iterator, Step.CALL | Step.TRY,
                          crosses_call=lambda call: is_iterator_clone(checker, call)).node
    if isinstance(iterator, e.LocalRef):
        # A view of the whole of a name is another name for it (R1).
        behind = checker.borrow_state.get(name_behind(checker, iterator.local))
        if (behind is not None and behind.local != iterator.local
                and row_of(behind).owns_value_and_borrows):
            if is_a_name_for(checker, behind.local, params):
                return False
            return (behind.lent_value is None
                    or holds_owned_storage(checker, behind.lent_value, params))
    if isinstance(iterator, e.LocalRef) and is_a_name_for(checker, iterator.local, params):
        return False
    if not is_lent(checker, iterator):
        return _owns_the_storage(checker, iterator, params)
    if isinstance(iterator, e.LocalRef):
        held = checker.borrow_state[iterator.local].lent_value
        return held is None or holds_owned_storage(checker, held, params)
    return any(holds_owned_storage(checker, source, params)
               for source in _held_iterators(checker, iterator))


def _owns_the_storage(checker: 'BorrowChecker', iterator: e.ShirExpr,
                      params: AbstractSet['Owner']) -> bool:
    """`holds_owned_storage` for an iterator that is not lent: an adapter holds what its inputs
    hold, and the text of a producer over a string literal is storage that the program keeps."""
    callee = builtin_of(checker, iterator)
    if callee is not None and is_iterator_call(checker, iterator, IteratorCall.ADAPTER):
        return any(holds_owned_storage(checker, source, params)
                   for source in adapter_inputs(iterator, callee))
    return callee is None or not (over_text(checker, iterator)
                                  and isinstance(callee.recv, e.Lit))


def names_without_storage(checker: 'BorrowChecker',
                          params: frozenset['Owner']) -> frozenset['Owner']:
    """The names of an iterator that owns no storage: `params`, each `let` of a lent iterator
    that holds none, and each view of the whole of one. A clone of such a name owns none. The
    names are in the order of their `let`s, so each value asks only about names that have an
    answer, and a chain of iterators is walked one time."""
    free = set(params)
    for local, state in checker.borrow_state.items():
        if (row_of(state).owns_value_and_borrows and state.lent_value is not None
                and not holds_owned_storage(checker, state.lent_value, free)):
            free.add(local)
    return frozenset(local for local in checker.borrow_state
                     if is_a_name_for(checker, local, free))


def _held_iterators(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple[e.ShirExpr, ...]:
    """The iterators that the lent iterator of a call can hold: the inputs of an adapter and
    of a payload, and the source iterators of a call with a `peek` return. A producer over a
    place holds none."""
    match iterator_call_of(checker, value):
        case IteratorCall.ADAPTER, callee:
            return adapter_inputs(value, callee)
        case IteratorCall.PAYLOAD, callee:
            return payload_inputs(checker, value, callee)
    call = borrowed_call(checker, value)
    sources = () if call is None else (
        source.place if isinstance(source, e.Borrow) else source
        for _position, source in call_sources(checker.answers(), call))
    return tuple(source for source in sources
                 if holds_an_iterator(deref_type(read_type(checker, source))))
