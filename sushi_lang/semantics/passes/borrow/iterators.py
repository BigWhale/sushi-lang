"""An iterator value in the borrow pass over SHIR: which call makes a lent iterator, what it
borrows, and where its state is. The pass is the one writer of the two rows of a call: LENT or
OWNED, and the heap decision of a lent one. The rules are rulings 6, 10 and 12 of
docs/design/iteration.md, and docs/design/borrow-model.md 10g."""

from __future__ import annotations
from typing import Optional, TYPE_CHECKING

from sushi_lang.semantics.generics.iterators import TWO_SOURCE_ADAPTERS, lends_items
from sushi_lang.semantics.method_effects import ITERATOR_FAMILY, can_answer_the_payload
from sushi_lang.semantics.ownership import Provenance, TypeClass
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.shir.ids import ShirId
from sushi_lang.semantics.shir.ownership import OwnershipResults
from sushi_lang.semantics.typesys import IteratorType, ReferenceType, deref_type

from .callees import (
    IteratorCall, builtin_of, is_iterator_clone, is_producer, iterator_call_of)
from .iterator_calls import (
    adapter_inputs, holds_an_iterator, is_lent_iterator_param, payload_inputs, split_delimiter)
from .kinds import BindingKind
from .loans import (
    clone_copies, holds_owned_storage, is_lent, loans_of, names_an_owner, owner_of, place_of,
    reads_in_place)
from .reads import read_type
from .state import TemporaryOwner, owners_of

if TYPE_CHECKING:
    from . import BorrowChecker
    from .state import BorrowState, Owner


def iterator_inputs(checker: 'BorrowChecker', value: object) -> tuple[e.ShirExpr, ...]:
    """The values that a built-in iterator call reads for as long as its answer lives: the
    container or the text of a producer, and the delimiter of `split`, the receiver of a clone,
    the inputs of a lazy adapter, and those of a payload. None for any other value."""
    match iterator_call_of(checker, value):
        case IteratorCall.PRODUCER, callee:
            delimiter = split_delimiter(checker, value)
            return (callee.recv,) if delimiter is None else (callee.recv, delimiter)
        case IteratorCall.CLONE, callee:
            return (callee.recv,)
        case IteratorCall.ADAPTER, callee:
            return adapter_inputs(value, callee)
        case IteratorCall.PAYLOAD, callee if is_lent(checker, value):
            return payload_inputs(checker, value, callee)
    return ()


def adds_owned_storage(checker: 'BorrowChecker', ty: object, value: e.ShirExpr) -> bool:
    """Does a store of `value` at a place of type `ty` add an iterator that can own the storage
    of an item? An `Err` holds no iterator."""
    if isinstance(value, e.EnumInit):
        return any(adds_owned_storage(checker, read_type(checker, arg.value), arg.value)
                   for arg in value.payload)
    return lends_items(ty) and holds_owned_storage(checker, value)


def is_lent_name(checker: 'BorrowChecker', value: object) -> bool:
    """Is `value` the name of a `let` that holds a lent iterator?"""
    return isinstance(value, e.LocalRef) and is_lent(checker, value)


def settle_iterator_call(checker: 'BorrowChecker', node: e.Call, callee: Builtin) -> None:
    """The rows of a producer, a clone and a lazy adapter. A producer over a temporary takes
    the temporary, and `split` takes a delimiter that is a temporary. The heap decision of a
    lent call waits for the end of the body."""
    from .consume import consume
    found = iterator_call_of(checker, node)
    lent = is_lent(checker, node)
    if found is None or (found[0] is IteratorCall.PAYLOAD and not lent):
        return
    if found[0] is IteratorCall.PRODUCER and not lent:
        consume(checker, callee.recv)
    delimiter = split_delimiter(checker, node)
    if delimiter is not None and not reads_in_place(checker, delimiter):
        consume(checker, delimiter)
    if not checker.discovery_rounds:
        checker.table().record_lent(node.shir_id, lent)
        if lent:
            checker.lent_calls[node.shir_id] = found[0] in (
                IteratorCall.PAYLOAD, IteratorCall.CLONE)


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
    found = iterator_call_of(checker, value)
    if found is None or not is_lent(checker, value):
        return
    match found:
        case IteratorCall.PRODUCER, _:
            checker.leaving_calls.add(value.shir_id)
        case IteratorCall.CLONE, _:
            cloned = walk_place(value, Step.CALL,
                                crosses_call=lambda call: is_iterator_clone(checker, call)).node
            if not names_an_owner(checker, cloned):
                lend_to_the_caller(checker, cloned)
        case IteratorCall.ADAPTER, callee:
            checker.leaving_calls.add(value.shir_id)
            for source in adapter_inputs(value, callee):
                lend_to_the_caller(checker, source)
        case IteratorCall.PAYLOAD, callee:
            for source in payload_inputs(checker, value, callee):
                lend_to_the_caller(checker, source)


def _adapts_as_lent(callee: object, source: e.ShirExpr) -> bool:
    """Does the built-in `callee` hold the iterator `source` that it takes as lent? A method of
    a `Result` or a `Maybe` does, and a method of an iterator does for its receiver and for the
    second iterator of `zip` and `chain`. It does not for the `init` of `fold`, which can be the
    owned answer."""
    if not isinstance(callee, Builtin):
        return False
    if callee.method.family == ITERATOR_FAMILY:
        return source is callee.recv or callee.method.name in TWO_SOURCE_ADAPTERS
    return can_answer_the_payload(callee.method)


def take_lent_iterator(checker: 'BorrowChecker', callee: object, source: e.ShirExpr,
                       *, lent_position: bool = False) -> bool:
    """Give the lent iterator `source` to a built-in adapter, a `nom self` method of a `Result`,
    or a `nom Iterator@(T)` position of any callee (`lent_position`). True when the callee holds
    it as lent, so the borrow does not leave with it: a `let` that holds the iterator is spent.
    Any other position refuses it (CE2411)."""
    from .consume import consume_named, decide
    adapter = _adapts_as_lent(callee, source)
    if not (adapter or lent_position) or not is_lent(checker, source):
        return False
    if not adapter:
        lend_to_the_caller(checker, source)
    if isinstance(source, e.LocalRef):
        consume_named(checker, source, Provenance.OWNED, source.loc)
    else:
        decide(checker, source, Provenance.FRESH, TypeClass.MOVE)
    return True


def hold_owners_for_the_call(checker: 'BorrowChecker', source: e.ShirExpr,
                             call: Optional[ShirId] = None) -> None:
    """The shared borrow of each owner of a lent iterator that a callee takes, for the
    statement, at the field place of its container. A lent parameter that the call forwards
    borrows itself, and an owner that the iterator reads through a clone is free
    (`loans.clone_copies`). The borrow is of `call`, so a `poke` receiver of the same call
    conflicts with it."""
    from .borrows import acquire_borrow
    callee = builtin_of(checker, source) if is_producer(checker, source) else None
    container = None if callee is None else callee.recv
    found = loans_of(checker, source) if is_lent(checker, source) else ()
    owners = owners_of(found)
    copied = clone_copies(checker, source, found)
    for owner in owners:
        state = checker.borrow_state.get(owner)
        if (state is not None and owner not in checker.moved_in_statement
                and owner not in copied
                and not is_lent_iterator_param(checker, owner)):
            path = (place_of(checker, container).fields
                    if container is not None and owner_of(checker, container) == owner
                    else ())
            acquire_borrow(checker, state, source.loc, is_poke=False, path=path, call=call)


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
    state.kind = BindingKind.LENT_PARAM
    state.borrows_from = (state.local,)


LENT_HELP = ("this iterator borrows {owners}, so it cannot leave the function or be kept: "
             "walk it here, or clone the container first, so that the iterator owns the "
             "copy it walks")

LENT_PARAM_HELP = ("'{name}' can hold an iterator that borrows the caller's storage, so it "
                   "cannot leave the function or be kept: walk it or adapt it here, or "
                   "return it through a `peek` return")


LENT_RECEIVER_HELP = ("'self' can hold an iterator that borrows the caller's storage, so it "
                      "cannot leave the method or be kept: walk it or adapt it here")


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
