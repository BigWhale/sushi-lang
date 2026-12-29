"""An iterator value in the borrow pass over SHIR (#1259, docs/design/ir.md 4.4, 7.9).

A built-in producer over a place (`xs.iter()`, `m.keys()`, `s.split(d)`) makes a LENT
iterator: a new value that owns its own state and borrows the owners of the place, and `split`
borrows a delimiter place too. A producer over a temporary makes an OWNED iterator, which
takes the temporary. The clone of a lent iterator is lent and borrows the same owners, and so
is a lazy adapter with a lent input, the answer of a `peek` return, and the payload that a
method of a `Result` or a `Maybe` gives out of a lent one (`answers_a_payload`).
Two facts, kept apart: a lent iterator is a `let`-borrow of its owners (frozen to its last use,
CE2411 when it would leave), and it is still destroyed, because it owns its value. So a `let`
that holds one, or a `Result` of one, can give the VALUE away in the function: a `nom` position
of a lent iterator, another `let`, `r??` and `match nom r:` each spend the `let`, and the taker
is lent too, with the same owners.

`borrow` is the one writer of the two rows of a call: LENT or OWNED, and the heap decision of a
lent one. A lent state is on the stack, except when the iterator leaves through a `peek` return
(`lend_to_the_caller`) and for a clone and the answer of a `peek` return, which are on the heap
already.

A walk of an `IteratorValue` is in place for a `let` that holds a lent iterator and for a place
under a `poke` reference. Any other value goes to the loop: a lent temporary with its owners
frozen for the loop, any other value by a consuming use.
"""

from __future__ import annotations
from typing import AbstractSet, Iterable, Optional, TYPE_CHECKING

from sushi_lang.semantics.borrowed_return import call_sources
from sushi_lang.semantics.generics.iterators import (
    SPLIT, TWO_SOURCE_ADAPTERS, is_lazy_adapter, lends_items, produces_an_iterator,
    produces_from_a_text)
from sushi_lang.semantics.lent_iterator_params import is_cloned_iterator, is_opaque_iterator
from sushi_lang.semantics.method_effects import ITERATOR_FAMILY, can_answer_the_payload
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.shir.ownership import OwnershipResults
from sushi_lang.semantics.typesys import IteratorType, ReferenceType, deref_type

from .borrowed_returns import borrowed_call, call_owners
from .reads import borrow_owner, field_path, names_an_owner, read_type
from .kinds import BindingKind, IteratorBorrows, row_of
from .state import Place, TemporaryOwner

if TYPE_CHECKING:
    from . import BorrowChecker
    from .consume import StatementTakes
    from .state import BorrowState, Owner


def _builtin_of(checker: 'BorrowChecker', node: object) -> Optional[Builtin]:
    """The built-in callee of `node`, or None."""
    if not isinstance(node, e.Call):
        return None
    resolved = checker.answers().callee_of(node.shir_id)
    callee = resolved.callee if resolved is not None else None
    return callee if isinstance(callee, Builtin) else None


def is_producer(checker: 'BorrowChecker', node: object) -> bool:
    callee = _builtin_of(checker, node)
    return callee is not None and produces_an_iterator(
        callee.method.family, callee.method.name, len(node.args))


def _split_delimiter(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The delimiter of a `split` producer over a text, or None for any other node."""
    callee = _builtin_of(checker, node)
    if (callee is None or callee.method.name != SPLIT or not produces_from_a_text(
            callee.method.family, callee.method.name, len(node.args))):
        return None
    return node.args[0].value


def _producer_owners(checker: 'BorrowChecker', node: e.Call,
                     callee: Builtin) -> Optional[tuple['Owner', ...]]:
    """The owners of a producer over a place: the owners of the place, and for `split` the
    owners of a delimiter place too. None over a temporary: the iterator is owned."""
    if not _over_text(checker, node):
        return (owners_through(checker, borrow_owner(checker, callee.recv))
                if names_an_owner(checker, callee.recv) else None)
    owners = _text_owners(checker, callee.recv)
    delimiter = _split_delimiter(checker, node)
    found = _text_owners(checker, delimiter) if delimiter is not None else None
    if owners is not None and found is not None:
        owners = (*owners, *(owner for owner in found if owner not in owners))
    return owners


def _over_text(checker: 'BorrowChecker', node: object) -> bool:
    callee = _builtin_of(checker, node)
    return callee is not None and produces_from_a_text(
        callee.method.family, callee.method.name, len(node.args))


def _text_owners(checker: 'BorrowChecker', text: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners of a text that a producer reads where it is: a place, or the answer of a
    call with a `peek` return whose sources are no temporary (a literal has no owner). None
    for a temporary, which the producer takes."""
    if names_an_owner(checker, text):
        return owners_through(checker, borrow_owner(checker, text))
    call = borrowed_call(checker, text)
    if call is None:
        return None
    owners, temporary = call_owners(checker, call)
    return owners if temporary is None else None


def _is_clone(checker: 'BorrowChecker', node: object) -> bool:
    callee = _builtin_of(checker, node)
    return (callee is not None and callee.method.family == ITERATOR_FAMILY
            and callee.method.name == "clone")


def _is_lazy_adapter(checker: 'BorrowChecker', node: object) -> bool:
    callee = _builtin_of(checker, node)
    return callee is not None and is_lazy_adapter(callee.method.family, callee.method.name)


def answers_a_payload(checker: 'BorrowChecker', node: object) -> bool:
    """Is `node` a call of a built-in method whose answer is, or is a `Result` of, an iterator
    that its receiver or an argument holds (`r.realise(d)`, `r.expect(m)`, `r.clone()`)?"""
    callee = _builtin_of(checker, node)
    return (callee is not None and can_answer_the_payload(callee.method)
            and holds_an_iterator(read_type(checker, node)))


def payload_inputs(checker: 'BorrowChecker', node: e.Call,
                   callee: Builtin) -> tuple[e.ShirExpr, ...]:
    """The values that can give the iterator of such an answer: the receiver, and the default
    of `realise`."""
    return (callee.recv, *(arg.value for arg in node.args
                           if holds_an_iterator(deref_type(read_type(checker, arg.value)))))


def lent_source(checker: 'BorrowChecker', value: e.ShirExpr) -> e.ShirExpr:
    """The place that a producer reads, under each iterator clone, each lazy adapter and each
    answer of a payload (its receiver). Any other value is itself."""
    while (_is_clone(checker, value) or is_producer(checker, value)
           or _is_lazy_adapter(checker, value) or answers_a_payload(checker, value)):
        value = _builtin_of(checker, value).recv
    return value


def adapter_inputs(node: e.Call, callee: Builtin) -> tuple[e.ShirExpr, ...]:
    """The iterators that an adapter takes: its receiver, and the argument of `zip` and of
    `chain`."""
    if callee.method.name in TWO_SOURCE_ADAPTERS and node.args:
        return (callee.recv, node.args[0].value)
    return (callee.recv,)


def iterator_inputs(checker: 'BorrowChecker', value: object) -> tuple[e.ShirExpr, ...]:
    """The values that a built-in iterator call reads for as long as its answer lives: the
    container or the text of a producer, and the delimiter of `split`, the receiver of a clone,
    the inputs of a lazy adapter, and those of a payload. None for any other value."""
    callee = _builtin_of(checker, value)
    if callee is None:
        return ()
    if is_producer(checker, value):
        delimiter = _split_delimiter(checker, value)
        return (callee.recv,) if delimiter is None else (callee.recv, delimiter)
    if _is_clone(checker, value):
        return (callee.recv,)
    if answers_a_payload(checker, value) and lent_owners(checker, value) is not None:
        return payload_inputs(checker, value, callee)
    return adapter_inputs(value, callee) if _is_lazy_adapter(checker, value) else ()


def lent_owners(checker: 'BorrowChecker', value: object) -> Optional[tuple['Owner', ...]]:
    """The owners that a lent iterator borrows, or None when `value` is no lent iterator."""
    call = borrowed_call(checker, value)
    if call is not None:
        return (call_owners(checker, call)[0] if holds_an_iterator(read_type(checker, value))
                else None)
    if isinstance(value, e.LocalRef):
        state = checker.borrow_state.get(value.local)
        return ((*state.borrows_from, *state.temporaries)
                if state is not None and row_of(state).owns_value_and_borrows else None)
    if isinstance(value, e.Try):
        return lent_owners(checker, value.inner)
    callee = _builtin_of(checker, value)
    if callee is None:
        return None
    if is_producer(checker, value):
        return _producer_owners(checker, value, callee)
    if _is_clone(checker, value):
        return _read_owners(checker, callee.recv)
    if _is_lazy_adapter(checker, value):
        return _owners_of_each(lent_owners(checker, source)
                               for source in adapter_inputs(value, callee))
    if answers_a_payload(checker, value):
        # A view at a position that takes it has an error of its own.
        owners_of = lent_owners if callee.method.nom_self else _read_owners
        return _owners_of_each(owners_of(checker, source)
                               for source in payload_inputs(checker, value, callee))
    return None


def _owners_of_each(inputs: Iterable[Optional[tuple['Owner', ...]]]
                    ) -> Optional[tuple['Owner', ...]]:
    """The owners of each lent input, or None with no lent input."""
    lent = [owners for owners in inputs if owners is not None]
    return tuple(dict.fromkeys(owner for owners in lent for owner in owners)) if lent else None


def _read_owners(checker: 'BorrowChecker',
                 source: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners of the iterator in `source`, which a call reads and does not take: a lent
    iterator, or a view of one."""
    found = lent_owners(checker, source)
    return found if found is not None else _viewed_owners(checker, source)


def _viewed_owners(checker: 'BorrowChecker',
                   source: e.ShirExpr) -> Optional[tuple['Owner', ...]]:
    """The owners of a clone or a lazy adapter of `source`, a name that is no lent iterator
    itself, under each `??`: a parameter, or a view of an iterator that can be lent (#1636)."""
    root = walk_place(source, Step.TRY).node
    return _owners_behind(checker, root.local) if isinstance(root, e.LocalRef) else None


def _owners_behind(checker: 'BorrowChecker',
                   local: 'Owner') -> Optional[tuple['Owner', ...]]:
    """What the iterator that `local` holds or views borrows, when it can be lent: the owners
    of a lent iterator, a parameter that is not `nom` (but `_is_cloned_param`), the owners that
    a binder into a lent temporary freezes, and the same through each view of a whole iterator
    or of the `Result` that holds it. An iterator in a container or in a field is owned, so a
    view of a part gives None."""
    state = checker.borrow_state.get(local)
    if state is None or not holds_an_iterator(deref_type(state.var_type)):
        return None
    borrows = row_of(state).iterator_borrows
    if borrows is IteratorBorrows.OWNERS:
        return (*state.borrows_from, *state.temporaries)
    if borrows is IteratorBorrows.NOTHING:
        return None
    if borrows is IteratorBorrows.ITSELF:
        return None if _is_cloned_param(checker, state) else (local,)
    found = ([(*state.borrows_from, *state.temporaries)]
             if borrows is IteratorBorrows.OWNERS_AND_VIEWS else [])
    for held in state.places:
        if held.owner == local:     # a rebind to a view of a part of itself
            continue
        behind = _owners_behind(checker, held.owner)
        if behind is not None and (held.place == Place(exact=True)
                                   or _holds_a_result(checker, held.owner)):
            found.append(behind)
    return _owners_of_each(found)


def _is_cloned_param(checker: 'BorrowChecker', state: 'BorrowState') -> bool:
    """Is `state` the parameter of a copy that a call gives no lent iterator, because the body
    can keep a clone of it (`TypeckResults.cloned_params_of`)?"""
    param = checker.locals.get(state.local)
    return param is not None and is_cloned_iterator(state.var_type, param.declared)


def reads_lent_iterator(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Can `value`, which a call reads and does not take, be a lent iterator or a view of one?"""
    return _read_owners(checker, value) is not None


def _holds_a_result(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    """Is `owner`, which holds an iterator, a `Result`? Its iterator is then its payload."""
    return not isinstance(deref_type(checker.borrow_state[owner].var_type), IteratorType)


def can_be_lent(checker: 'BorrowChecker', local: 'Owner') -> bool:
    """Can another name read the iterator that `local` holds or views as a lent one? A call
    gives an opaque parameter of a copy no lent iterator (`TypeckResults.opaque_pokes_of`)."""
    owners = _owners_behind(checker, local)
    return owners is not None and not (len(owners) == 1
                                       and _is_opaque_param(checker, owners[0]))


def _is_opaque_param(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    """Is `owner` a parameter that is not `nom`, with an iterator that its written type does
    not name? No caller reads a store in an unmarked one. The receiver of an iterator
    extension has no written type, and its target is an iterator as written."""
    state = checker.borrow_state.get(owner)
    local = checker.locals.get(owner)
    return (state is not None and row_of(state).declared_as_a_borrow and local is not None
            and local.declared is not None
            and is_opaque_iterator(state.var_type, local.declared))


def adds_owned_storage(checker: 'BorrowChecker', ty: object, value: e.ShirExpr) -> bool:
    """Does a store of `value` at a place of type `ty` add an iterator that can own the storage
    of an item? An `Err` holds no iterator."""
    if isinstance(value, e.EnumInit):
        return any(adds_owned_storage(checker, read_type(checker, arg.value), arg.value)
                   for arg in value.payload)
    return lends_items(ty) and holds_owned_storage(checker, value)


def holds_an_iterator(ty: object) -> bool:
    """Is `ty` an iterator, or a `Result` whose `Ok` is one (`peek Iterator@(T) | E`)?"""
    from sushi_lang.semantics.generics.iterators import answers_an_iterator
    return answers_an_iterator(ty)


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
    """Can an owned source be in the adapter tree of `iterator`? A clone holds what its
    receiver holds, and so does a `??` (the place walk crosses both). The iterator of a
    parameter can own storage, because the caller can give an owned one; `params` are the
    parameters whose storage the caller answers for, also when a call reads a view of one.
    The answer of a call with a `peek` return holds what each source iterator holds: the call
    can answer a clone of it."""
    iterator = walk_place(iterator, Step.CALL | Step.TRY,
                          crosses_call=lambda call: _is_clone(checker, call)).node
    if isinstance(iterator, e.LocalRef) and _views_one_of(checker, iterator.local, params):
        return False
    if lent_owners(checker, iterator) is None:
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
    callee = _builtin_of(checker, iterator)
    if callee is not None and _is_lazy_adapter(checker, iterator):
        return any(holds_owned_storage(checker, source, params)
                   for source in adapter_inputs(iterator, callee))
    return callee is None or not (_over_text(checker, iterator)
                                  and isinstance(callee.recv, e.Lit))


def _views_one_of(checker: 'BorrowChecker', local: 'Owner', params: AbstractSet['Owner']) -> bool:
    """Is `local` one of `params`, or a view of the whole of one, through each view?"""
    if local in params:
        return True
    state = checker.borrow_state.get(local)
    if not params or state is None or row_of(state).iterator_borrows in (
            IteratorBorrows.OWNERS, IteratorBorrows.OWNERS_AND_VIEWS):
        return False
    held = [view for view in state.places if view.owner != local]
    return bool(held) and all(view.place == Place(exact=True)
                              and _views_one_of(checker, view.owner, params) for view in held)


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
                     if _views_one_of(checker, local, free))


def copied_owners(checker: 'BorrowChecker', value: e.ShirExpr,
                  owners: Iterable['Owner']) -> frozenset['Owner']:
    """The `owners` of the lent iterator `value` that are parameters of the body and that it
    reads only through a clone. The clone owns a copy of the storage that the parameter owns,
    and the caller keeps the storage that it borrows, so no change of the parameter ends the
    iterator (iteration.md ruling 10). The parameter stays an owner for CE2411 and CE2443."""
    params = {param.local for param in checker.body.params}
    return frozenset(owner for owner in owners
                     if owner in params and not _reads_the_storage_of(checker, value, owner))


def read_owners(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple['Owner', ...]:
    """The owners of the lent iterator `value` whose storage it reads: each one that it does
    not only copy (`copied_owners`). Empty for a value that is no lent iterator."""
    owners = lent_owners(checker, value) or ()
    copied = copied_owners(checker, value, owners)
    return tuple(owner for owner in owners if owner not in copied)


def _reads_the_storage_of(checker: 'BorrowChecker', value: e.ShirExpr, owner: 'Owner') -> bool:
    """Can the lent iterator `value` read storage that the parameter `owner` owns? A producer
    over an item and the answer of a call with a `peek` return can."""
    if isinstance(value, e.LocalRef):
        state = checker.borrow_state.get(value.local)
        return state is None or owner not in state.copies
    if owner not in (lent_owners(checker, value) or ()):
        return False
    if _is_clone(checker, value):
        root = walk_place(value, Step.CALL,
                          crosses_call=lambda call: _is_clone(checker, call)).node
        if isinstance(root, e.LocalRef) and _views_one_of(checker, root.local, {owner}):
            return False
        return _reads_the_storage_of(checker, root, owner)
    callee = _builtin_of(checker, value)
    if callee is not None and _is_lazy_adapter(checker, value):
        return any(_reads_the_storage_of(checker, source, owner)
                   for source in adapter_inputs(value, callee))
    return True


def _held_iterators(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple[e.ShirExpr, ...]:
    """The iterators that the lent iterator of a call can hold: the inputs of an adapter and
    of a payload, and the source iterators of a call with a `peek` return. A producer over a
    place holds none."""
    callee = _builtin_of(checker, value)
    if callee is not None and _is_lazy_adapter(checker, value):
        return adapter_inputs(value, callee)
    if callee is not None and answers_a_payload(checker, value):
        return payload_inputs(checker, value, callee)
    call = borrowed_call(checker, value)
    sources = () if call is None else (
        source.place if isinstance(source, e.Borrow) else source
        for _position, source in call_sources(checker.answers(), call))
    return tuple(source for source in sources
                 if holds_an_iterator(deref_type(read_type(checker, source))))


def owners_through(checker: 'BorrowChecker', owner: Optional['Owner']) -> tuple['Owner', ...]:
    """The owners that a borrow of `owner` freezes: the owners of a lent iterator, else
    `owner`, and the owners of a view."""
    from .consume import view_owners
    if owner is None:
        return ()
    state = checker.borrow_state.get(owner)
    if state is not None and row_of(state).owns_value_and_borrows:
        return (*state.borrows_from, *state.temporaries)
    return view_owners(checker, owner)


def is_lent_name(checker: 'BorrowChecker', value: object) -> bool:
    """Is `value` the name of a `let` that holds a lent iterator?"""
    return isinstance(value, e.LocalRef) and lent_owners(checker, value) is not None


def settle_iterator_call(checker: 'BorrowChecker', node: e.Call, callee: Builtin) -> None:
    """The rows of a producer, a clone and a lazy adapter. A producer over a temporary takes
    the temporary, and `split` takes a delimiter that is a temporary. The heap decision of a
    lent call waits for the end of the body."""
    from .consume import consume
    producer = is_producer(checker, node)
    owners = lent_owners(checker, node)
    payload = owners is not None and answers_a_payload(checker, node)
    if not (producer or payload or _is_clone(checker, node) or _is_lazy_adapter(checker, node)):
        return
    if producer and owners is None:
        consume(checker, callee.recv)
    delimiter = _split_delimiter(checker, node)
    if delimiter is not None and _text_owners(checker, delimiter) is None:
        consume(checker, delimiter)
    if not checker.discovery_rounds:
        checker.table().record_lent(node.shir_id, owners is not None)
        if owners is not None:
            checker.lent_calls[node.shir_id] = payload or _is_clone(checker, node)
            if callee.method.name == "clone":
                _record_clone_owners(checker, node)


def _record_clone_owners(checker: 'BorrowChecker', clone: e.Call) -> None:
    """The row that ends the region of a view after its clone (`value_ends.held_parts`). A
    clone that reads a temporary has no row, so it holds its receiver."""
    owners = read_owners(checker, clone)
    kept = tuple(owner for owner in owners if not isinstance(owner, TemporaryOwner))
    if kept == owners:
        checker.table().record_clone_owners(clone.shir_id, kept)


def settle_borrowed_iterator(checker: 'BorrowChecker', node: e.Call) -> None:
    """A call with a `peek` return that answers an iterator makes a lent iterator on the heap."""
    if (not checker.discovery_rounds and checker.answers().sources_of(node.shir_id) is not None
            and holds_an_iterator(checker.answers().type_of(node.shir_id))):
        checker.table().record_lent(node.shir_id, True)
        checker.lent_calls[node.shir_id] = True


def write_heap_decisions(checker: 'BorrowChecker', ownership: OwnershipResults) -> None:
    """One heap decision for each lent call of the body (ruling S13)."""
    for call, on_heap in checker.lent_calls.items():
        ownership.record_lent_on_heap(call, on_heap or call in checker.leaving_calls)


def lend_to_the_caller(checker: 'BorrowChecker', value: Optional[e.ShirExpr]) -> None:
    """Each link of a lent iterator that leaves through a `peek` return, or that goes to a
    `nom Iterator@(T)` parameter (the callee drops it), goes on the heap. A `let` is
    followed to the value that it holds. A borrowed call is on the heap already, and so is
    the clone of a place; the clone of a temporary is the temporary itself."""
    if isinstance(value, e.LocalRef):
        state = checker.borrow_state.get(value.local)
        if state is not None and state.lent_value is not None:
            lend_to_the_caller(checker, state.lent_value)
        return
    callee = _builtin_of(checker, value)
    if callee is None or lent_owners(checker, value) is None:
        return
    if is_producer(checker, value):
        checker.leaving_calls.add(value.shir_id)
    elif _is_clone(checker, value):
        cloned = walk_place(value, Step.CALL,
                            crosses_call=lambda call: _is_clone(checker, call)).node
        if not names_an_owner(checker, cloned):
            lend_to_the_caller(checker, cloned)
    elif _is_lazy_adapter(checker, value):
        checker.leaving_calls.add(value.shir_id)
        for source in adapter_inputs(value, callee):
            lend_to_the_caller(checker, source)
    elif answers_a_payload(checker, value):
        for source in payload_inputs(checker, value, callee):
            lend_to_the_caller(checker, source)


def _adapts_as_lent(callee: object, source: e.ShirExpr) -> bool:
    """Does the built-in `callee` hold the iterator `source` that it takes as lent, so that
    `lent_owners` answers for its result? A method of a `Result` or a `Maybe` does, and a
    method of an iterator does for its receiver and for the second iterator of `zip` and
    `chain`. The `init` of `fold` is a plain `nom` value: the answer of `fold` is owned, and
    it can be `init` (#1653)."""
    if not isinstance(callee, Builtin):
        return False
    if callee.method.family == ITERATOR_FAMILY:
        return source is callee.recv or callee.method.name in TWO_SOURCE_ADAPTERS
    return can_answer_the_payload(callee.method)


def take_lent_iterator(checker: 'BorrowChecker', callee: object, source: e.ShirExpr,
                       taken: 'StatementTakes', *, lent_position: bool = False) -> bool:
    """A built-in adapter (#1228), a `nom self` method of a `Result` (`map_err`) and a
    `nom Iterator@(T)` parameter or receiver of any callee (`lent_position`) take a lent
    iterator with `nom`. True when it did: the callee holds it as lent, so the borrow does
    not leave with it. A `let` that holds the iterator is spent, and a lent temporary goes to
    the callee whole. The call holds the owners of a lent position before it takes any operand
    (`hold_owners_for_the_call`). Any other position that takes a lent iterator refuses it
    (CE2411)."""
    from sushi_lang.semantics.ownership import Provenance, TypeClass
    from .consume import consume_named, decide, record_take, refuse_second_take
    adapter = _adapts_as_lent(callee, source)
    if not (adapter or lent_position) or lent_owners(checker, source) is None:
        return False
    if (isinstance(source, e.LocalRef)
            and refuse_second_take(checker, source, None, source.loc, taken)):
        return True
    if not adapter:
        lend_to_the_caller(checker, source)
    if isinstance(source, e.LocalRef):
        consume_named(checker, source, Provenance.OWNED, source.loc)
        record_take(checker, source, None, taken)
    else:
        decide(checker, source, Provenance.FRESH, TypeClass.MOVE)
    return True


def hold_owners_for_the_call(checker: 'BorrowChecker', source: e.ShirExpr) -> bool:
    """The shared borrow of each owner of a lent iterator that a callee takes, for the
    statement: an argument of the same call cannot change the owner (CE2407). The iterator
    of a producer holds the field place of its container (`field_path`), so a sibling field
    is free (#1461). A lent parameter that the call forwards borrows itself, and the call
    takes it whole. An owner that the iterator reads through a clone is free (`copied_owners`). An owner that an argument moved is in the change log of the call. False
    when a borrow conflicts."""
    from .borrows import acquire_borrow
    callee = _builtin_of(checker, source) if is_producer(checker, source) else None
    container = None if callee is None else callee.recv
    free = True
    owners = lent_owners(checker, source) or ()
    copied = copied_owners(checker, source, owners)
    for owner in owners:
        state = checker.borrow_state.get(owner)
        if (state is not None and not state.is_moved and owner not in copied
                and not is_lent_iterator_param(checker, owner)):
            path = (field_path(checker, container)
                    if container is not None and borrow_owner(checker, container) == owner
                    else ())
            free &= acquire_borrow(checker, state, source.loc, is_poke=False, path=path,
                                   read=source)
    return free


def reached_through_poke(checker: 'BorrowChecker', iterable: e.ShirExpr) -> bool:
    """Is the iterable a place whose root is a `poke` reference?"""
    root = walk_place(iterable, Step.MEMBER | Step.INDEX).local
    state = checker.borrow_state.get(root) if root is not None else None
    return (state is not None and isinstance(state.var_type, ReferenceType)
            and state.var_type.is_poke())


def owns_its_items(ty: object) -> bool:
    """Does a walk of an iterator of type `ty` own each item? A `peek` part makes it lend."""
    iterator = deref_type(ty)
    return isinstance(iterator, IteratorType) and not iterator.peeks


def declare_lent_iterator_param(state: 'BorrowState') -> None:
    """A `nom Iterator@(T)` parameter can hold a lent iterator: it is a lent iterator that
    borrows itself, so each escape of it, of its clone and of an adapter over it is CE2411.
    It is not frozen by its own borrow, and it still owns its value."""
    state.kind = BindingKind.LENT_ITERATOR
    state.borrows_from = (state.local,)


def is_lent_iterator_param(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    state = checker.borrow_state.get(owner)
    return (state is not None and row_of(state).owns_value_and_borrows
            and state.borrows_from == (owner,))


def went_on(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    """Is `owner` a `nom` parameter whose iterator moved on? The taker holds the storage of the
    parameter, so no region is over the parameter, and a use of the parameter ends no binding
    (iteration.md ruling 10)."""
    return is_lent_iterator_param(checker, owner) and checker.borrow_state[owner].is_moved


LENT_HELP = ("this iterator borrows {owners}, so it cannot leave the function or be kept: "
             "walk it here, or clone the container first, so that the iterator owns the "
             "copy it walks")

LENT_PARAM_HELP = ("'{name}' can hold an iterator that borrows the caller's storage, so it "
                   "cannot leave the function or be kept: walk it or adapt it here, or "
                   "return it through a `peek` return")


LENT_RECEIVER_HELP = ("'self' can hold an iterator that borrows the caller's storage, so it "
                      "cannot leave the method or be kept: walk it or adapt it here")


def adapts_a_view(checker: 'BorrowChecker', value: object) -> bool:
    """Is `value` a lazy adapter over a view of an iterator that can be lent? The adapter
    takes its input, so the view has its CE2411 there."""
    callee = _builtin_of(checker, value)
    if callee is None or not _is_lazy_adapter(checker, value):
        return False
    return any(adapts_a_view(checker, source)
               or lent_owners(checker, source) is None
               and _viewed_owners(checker, source) is not None
               for source in adapter_inputs(value, callee))


def lent_iterator_help(checker: 'BorrowChecker', owners: tuple['Owner', ...]) -> str:
    """The help of CE2411 for a lent iterator: its escape is an owned source, or, when its
    only owner is a `nom` parameter, a `peek` return. A `nom self` receiver has no `peek`
    return (CE2440), so its help names no return."""
    owners = tuple(owner for owner in owners if not isinstance(owner, TemporaryOwner))
    if len(owners) == 1 and is_lent_iterator_param(checker, owners[0]):
        name = checker.name_of(owners[0])
        if name == "self":
            return LENT_RECEIVER_HELP
        return LENT_PARAM_HELP.format(name=name)
    named = ", ".join(f"'{checker.name_of(owner)}'" for owner in owners) or "a container"
    return LENT_HELP.format(owners=named)


def walks_in_place(checker: 'BorrowChecker', loop: s.Loop, iterable: e.ShirExpr) -> bool:
    """The walk-in-place answer of `loop`, written once."""
    in_place = is_lent_name(checker, iterable) or reached_through_poke(checker, iterable)
    if not checker.discovery_rounds:
        checker.table().record_in_place(loop.shir_id, in_place)
    return in_place
