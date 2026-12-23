"""Storage in the stack frame of the function, and the views that hold an address of it
(#1649, docs/design/borrow-model.md S10h).

The buffer of a `T[]`, a `List@(T)` or a `string` is behind a pointer, so a copy of the value
views the same buffer. A `T[N]` is INLINE in its value, so a copy of the value holds a copy of
the elements. A slice of a `T[N]` and an iterator over one hold the address of that storage,
and the frame of the function is gone when it returns. So a `peek` return asks here which
storage its answer points at.

Two questions, one for a place and one for a value:

- `frame_place`: is the storage of a place in the frame? A name with no reference type has a
  slot there: a plain parameter, a `let`, a bare binder. A reference has the answer of the
  place that it points at (`BorrowState.frame_place`). A field, a tuple part and an element of
  a `T[N]` are where their base is. An element of a `T[]` is where the `T[]` points. The value
  of a call is a temporary, which has a slot too.
- `frame_view`: does a value hold an address of the frame? Only a `T[]` and an iterator can. A
  name has the answer of the value that it took (`BorrowState.frame_view`), which a rebind
  changes, so it is a fact of the path (`flow.FlowFacts`).

Each answers the storage, for the diagnostic: the local that owns the slot, or the temporary.
A call is judged from its signature and never from the body of the callee, as the source set
is: the answer can view each inline array of its element type in a source that goes by address.
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Iterable, Optional, cast

from sushi_lang.semantics.borrowed_return import RECEIVER_POSITION, call_sources, ok_payload
from sushi_lang.semantics.method_effects import can_answer_the_payload
from sushi_lang.semantics.places import (
    Step, is_place_call, names_a_place, reaches_storage, slot_receiver, walk_place)
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin, Method
from sushi_lang.semantics.type_walk import walk_named_types
from sushi_lang.semantics.typesys import (
    ArrayType, DynamicArrayType, IteratorType, ReferenceType, Type, deref_type)

from .borrows import BY_ADDRESS
from .iterators import is_producer, iterator_inputs
from .reads import read_type
from .state import TemporaryOwner

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker
    from .state import BorrowState, Owner


def frame_place(checker: 'BorrowChecker', place: e.ShirExpr, *,
                by_reference: bool = False) -> Optional[Owner]:
    """The storage of the frame that `place` is in, or None. `by_reference`: a reference or the
    producer of an iterator points into the place, so a call of a place (`o.get()`,
    `m.get_or_insert(k, v)`) is the slot itself. In a value it is a copy of the slot, in a
    temporary."""
    walked = walk_place(_unmarked(place), Step.MEMBER | Step.INDEX)
    for step in walked.path:
        # The outermost step that goes through a pointer says where the place is.
        if isinstance(step, e.Index) and not isinstance(_type_of(checker, step.base), ArrayType):
            return frame_element(checker, step.base, by_reference=by_reference)
    root = cast(e.ShirExpr, walked.node)
    if isinstance(root, e.LocalRef):
        state = checker.borrow_state.get(root.local)
        if state is None:
            return None
        return state.frame_place if isinstance(state.var_type, ReferenceType) else root.local
    if isinstance(root, (e.StorageRef, e.ConstRef)) or (
            by_reference and is_place_call(root) and _builtin(checker, root) is not None):
        return None
    return TemporaryOwner(root.shir_id, root)


def frame_element(checker: 'BorrowChecker', container: e.ShirExpr, *,
                  by_reference: bool = False) -> Optional[Owner]:
    """The storage of the frame that an element of `container` is in, or None. A `List@(T)`, a
    `HashMap@(K, V)` and an `Own@(T)` keep their elements on the heap."""
    held = _type_of(checker, container)
    if isinstance(held, ArrayType):
        return frame_place(checker, container, by_reference=by_reference)
    if isinstance(held, DynamicArrayType):
        return frame_view(checker, container, by_reference=by_reference)
    return None


def frame_view(checker: 'BorrowChecker', value: e.ShirExpr, *,
               by_reference: bool = False) -> Optional[Owner]:
    """The storage of the frame that the value `value` holds an address of, or None. A field
    and an element hold none, because no slice goes into a container (CE2411)."""
    if _item_of(checker, _type_of(checker, value)) is None:
        return None
    value = cast(e.ShirExpr, walk_place(_unmarked(value), Step.TRY).node)
    if isinstance(value, e.LocalRef):
        state = checker.borrow_state.get(value.local)
        return None if state is None else state.frame_view
    if isinstance(value, e.Slice):
        return frame_element(checker, value.base, by_reference=by_reference)
    if not isinstance(value, e.Call):
        return None
    if checker.answers().sources_of(value.shir_id) is not None:
        return _view_of_a_borrowed_call(checker, value)
    callee = _builtin(checker, value)
    if callee is None:
        return None
    if is_producer(checker, value):
        return frame_element(checker, callee.recv, by_reference=True)
    inputs = iterator_inputs(checker, value)
    if can_answer_the_payload(callee.method):
        inputs = (*inputs, callee.recv)
    return _first(frame_view(checker, source) for source in inputs)


def _view_of_a_borrowed_call(checker: 'BorrowChecker', call: e.Call) -> Optional[Owner]:
    """The storage of the frame that the answer of a call with a `peek` return can view: what
    a source views, or a source that goes by address, when it holds an inline array that the
    answer can point into."""
    item = _item_of(checker, _type_of(checker, call))
    found = []
    for position, source in call_sources(checker.answers(), call):
        held = _type_of(checker, source)
        if _by_address(checker, call, position) and _can_point_into(checker, item, held):
            found.append(frame_place(checker, source))
        viewed = _item_of(checker, held)
        if viewed is not None and _can_point_into(checker, item, ArrayType(viewed, 1)):
            found.append(frame_view(checker, source))
    return _first(found)


def _by_address(checker: 'BorrowChecker', call: e.Call, position: int) -> bool:
    """Does the source at `position` of `call` go to the callee by its address?"""
    if position != RECEIVER_POSITION:
        return call.args[position].marker in BY_ADDRESS
    resolved = checker.answers().callee_of(call.shir_id)
    callee = resolved.callee if resolved is not None else None
    return isinstance(callee, Method) and callee.receiver in BY_ADDRESS


def _can_point_into(checker: 'BorrowChecker', item: Optional[Type],
                    held: Optional[Type]) -> bool:
    """Can a view of items `item` point into the inline storage of a value of type `held`? A
    slice has the element type of its array. An adapter changes the item of an iterator, so
    an iterator (`item` is an `IteratorType`) can walk each inline array."""
    return any(isinstance(inner, ArrayType)
               and (isinstance(item, IteratorType)
                    or checker.types.resolve_named(inner.base_type) == item)
               for inner in walk_named_types(held, inline_only=True,
                                             resolve=checker.types.resolve_named))


def _item_of(checker: 'BorrowChecker', ty: Optional[Type]) -> Optional[Type]:
    """What a view of type `ty`, or a `Result` with one in its `Ok`, points at: the element of
    a `T[]`, or the iterator type itself. None for a type that views no inline array."""
    held = checker.types.resolve_named(ok_payload(ty))
    if isinstance(held, DynamicArrayType):
        return checker.types.resolve_named(held.base_type)
    return held if isinstance(held, IteratorType) else None


def _unmarked(value: e.ShirExpr) -> e.ShirExpr:
    return value.place if isinstance(value, (e.Take, e.Borrow)) else value


def _type_of(checker: 'BorrowChecker', value: e.ShirExpr) -> Optional[Type]:
    return checker.types.resolve_named(deref_type(read_type(checker, value)))


def _builtin(checker: 'BorrowChecker', call: e.ShirExpr) -> Optional[Builtin]:
    resolved = checker.answers().callee_of(call.shir_id)
    callee = resolved.callee if resolved is not None else None
    return callee if isinstance(callee, Builtin) else None


def _first(found: Iterable[Optional[Owner]]) -> Optional[Owner]:
    return next((storage for storage in found if storage is not None), None)


def slot_of(checker: 'BorrowChecker', storage: Owner) -> Optional[e.ShirExpr]:
    """The slot (`o.get()`, `m.get_or_insert(k, v)`) that the temporary copy `storage` was read
    out of, when a `let peek` can point into it, or None: a view out of that `let` is a view
    of no copy. The answer of a `peek T` function has no slot to point into."""
    if (isinstance(storage, TemporaryOwner) and names_a_place(storage.value)
            and reaches_storage(checker.answers(), storage.value)):
        return storage.value
    return None


# ---------------------------------------------------------------------------------------
# The facts of a name


def note_value(checker: 'BorrowChecker', state: BorrowState, value: e.ShirExpr) -> None:
    """`state` took `value`, in a `let` or a rebind."""
    state.frame_view = frame_view(checker, value)


def note_reference(checker: 'BorrowChecker', state: BorrowState, place: e.ShirExpr) -> None:
    """`state` is a reference into `place`."""
    state.frame_place = frame_place(checker, place, by_reference=True)
    state.frame_view = frame_view(checker, place, by_reference=True)


def note_item(checker: 'BorrowChecker', state: BorrowState, container: e.ShirExpr) -> None:
    """`state` is a `peek` or a `poke` item of a walk of `container`."""
    state.frame_place = frame_element(checker, container, by_reference=True)


def note_binder(checker: 'BorrowChecker', local: LocalId, root: e.ShirExpr) -> None:
    """`local` is a binder of a pattern over `root`, one time for each root of a `|`. A
    reference binder over a get-out of a slot (`match xs.get(0):`) points into the slot."""
    state = checker.borrow_state.get(local)
    if state is None:
        return
    state.frame_view = state.frame_view or frame_view(checker, root)
    if state.frame_place is None and isinstance(state.var_type, ReferenceType):
        slot = slot_receiver(checker.answers(), root)
        state.frame_place = (frame_place(checker, root) if slot is None
                             else frame_element(checker, slot, by_reference=True))
