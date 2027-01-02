"""SHIR to SLIR: the direct walks and the iterator values (docs/design/ir.md 7.7, 8.6, 8.7, 8.9).

A `Cursor` is `Len` into a local, then the shape of a counted loop: the binder reads the
element at the counter. A `HashMapCursor` has a hidden cursor local, and each round a `Call`
of the `cursor_next` row of its view writes a view local of a `Maybe`; a switch on its tag
leaves the loop or goes to the body, and the binder reads the payload. SLIR does not see the
buckets. A `continue` goes to the header.

A bare binder of an owning item is a view local, and a `peek` or a `poke` binder is an address
local (`lower_control._bind`), in a region over the root of the container. The container
is the place of its receiver, a copy of the view when the receiver is a view local, or a new
value in a temporary of the loop statement, which drops at the end of the statement. The loop
statement holds the cursor and the counter too.

A producer, a range and `Iterator.new` as a value are ONE `Aggregate(AggIterator)`, with the
row of the source and the heap decision of `borrow`. An `IteratorValue` walk and a `Protocol`
walk hold the iterator in a temporary of the loop statement, which drops by the rules of a
temporary (8.10, rule 7), or walk it where it is. Each round is an `Indirect` call through
`next_fn`, or a `Direct` call of the `next()` of the type, a switch on the tag of the `Maybe`,
and the body. An item that the walk owns moves into the binder, and the `None` edge drops the
`Maybe`. A lent item is a view of the `Maybe`.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Optional, Sequence, cast

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.iterators import item_parts, lends_a_part, produces_from_a_text
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.method_effects import CURSOR_NEXT
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import Builtin, Method
from sushi_lang.semantics.shir.ids import LocalId as ShirLocalId
from sushi_lang.semantics.shir.loop_kind import (
    HASHMAP_VIEWS, Cursor, HashMapCursor, IteratorValue, Keys, Protocol)
from sushi_lang.semantics.slir import lower_aggregate as agg
from sushi_lang.semantics.slir import lower_arrays as arrays
from sushi_lang.semantics.slir import lower_calls as calls
from sushi_lang.semantics.slir import lower_control as ctl
from sushi_lang.semantics.slir import lower_views as views
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.function import Walk
from sushi_lang.semantics.slir.lower_values import Value, ViewValue
from sushi_lang.semantics.slir.place_types import is_inline, type_of_place
from sushi_lang.semantics.typesys import (
    ArrayType, BuiltinType, EnumType, FunctionType, IteratorType, PointerType, Type, deref_type,
)

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.typeck import ResolvedCall
    from sushi_lang.semantics.slir.drops import FlowState
    from sushi_lang.semantics.slir.ids import LocalId
    from sushi_lang.semantics.slir.lower import Block, Lowering


def loop(low: Lowering, stmt: s.Loop) -> None:
    """A loop, by the kind that typecheck gave it: a direct walk here, any other in
    `lower_control.py`."""
    source = stmt.source
    kind = low.typeck.loop_kind_of(stmt.shir_id)
    if isinstance(source, s.Items) and isinstance(kind, Cursor):
        _cursor(low, stmt, source)
    elif isinstance(source, s.Items) and isinstance(kind, HashMapCursor):
        _map_cursor(low, stmt, source, kind)
    elif isinstance(source, s.Items) and isinstance(kind, (IteratorValue, Protocol)):
        _value_walk(low, stmt, source, kind)
    else:
        ctl.loop(low, stmt)


def _record_walk(low: Lowering, stmt: s.Loop, source: s.Items,
                 view: Optional[p.Place], copy: Optional[LocalId] = None) -> None:
    """Record the walk of `stmt` (`Walk`), which reads `view` on each round, and the `copy` of
    a view that it walks."""
    def crosses(call: e.ShirExpr) -> bool:
        resolved = low.typeck.callee_of(call.shir_id)
        return resolved is not None and isinstance(resolved.callee, Builtin)

    root = walk_place(source.iterable, Step.MEMBER | Step.INDEX | Step.TRY | Step.CALL,
                      crosses_call=crosses).node
    read = (low.ids[root.local], root.loc) if (
        isinstance(root, e.LocalRef) and root.local in low.ids) else None
    low.walks.append(Walk(view.id if isinstance(view, p.Local) else None, stmt.loc,
                          stmt.body.loc, source.iterable.loc, read, copy))


def _producer(low: Lowering, iterable: e.ShirExpr) -> Builtin:
    """The callee row of the producer of a direct walk."""
    resolved = low.typeck.callee_of(iterable.shir_id)
    if resolved is None or not isinstance(resolved.callee, Builtin):
        er.raise_internal_error("CE0000", span=iterable.loc,
                                detail="a direct walk with no producer reached SLIR")
    return resolved.callee


def _container(low: Lowering, producer: Builtin, span: Span
               ) -> tuple[p.Place, list[p.Place], Optional[LocalId]]:
    """The place of the container of a direct walk, its owners, and its local when it is a copy
    of a view. The walk reads a view one time: the container of a walk of a view local is a
    copy of the view in a hidden view local of the loop statement, so a rebind of the view in
    the body does not reach the walk. A temporary has no name, so no body can rebind it."""
    place = views.reference_place(low, producer.recv, new_value=True)
    root = p.root_of(place)
    if not isinstance(root, p.Local) or not low.locals[root.id.index].view:
        return place, [place], None
    owners = views.owners_of(low, place)
    if low.placement.is_temporary(root.id):
        return place, owners, None
    copy = _copy_of_a_view(low, producer, place, span)
    return p.Local(copy), owners, copy


def _copy_of_a_view(low: Lowering, producer: Builtin, place: p.Place, span: Span,
                    held: bool = False) -> LocalId:
    """A hidden view local of the statement, or with `held` of the block, with a copy of the
    container `place`, which is in a view local."""
    view = ViewValue(r.Use(p.Copy(place)), tuple(views.owners_of(low, place)))
    return low.temporary(view, cast(Type, deref_type(low.type_of(producer.recv))), span, held)


def _lent_container(low: Lowering, producer: Builtin, span: Span) -> p.Place:
    """The place that a lent iterator walks. In the iterable of a `foreach` and in the value of
    a `let`, a fixed array in a view local is a copy of the view, as the container of a direct
    walk is: the iterator holds the address of a fixed array, so a rebind of the view must not
    reach it. The copy lives as long as the iterator (`iterator_life`). A view local with no
    name has no rebind, so the iterator walks what that local holds: the answer of a call with a
    `peek` return is read where it is, and a part of a temporary in the temporary, which the
    statement drops at its end. The state of any other container is its own copy of the
    view."""
    place = views.reference_place(low, producer.recv, temporary=True)
    root = p.root_of(place)
    if (low.iterator_life is not None and isinstance(root, p.Local)
            and low.locals[root.id.index].view and low.locals[root.id.index].name is not None
            and is_inline(low, place)
            and isinstance(type_of_place(low, place), ArrayType)):
        return p.Local(_copy_of_a_view(low, producer, place, span,
                                       held=low.iterator_life == "block"))
    return place


def let_value(low: Lowering, expr: e.ShirExpr,
              local: ShirLocalId) -> tuple[Value, list[p.Place]]:
    """The value of a `let` that owns its value, and the owners of the region of the local,
    from the write of the value on: the call that answers the value may change an owner (a
    `poke self` method). Only a `let` that holds a lent iterator has owners: the ones that the
    iterator walks (`Lowering.lent_owners`), and the owners of its loan rows. A view local of
    a row is no owner by itself, because the iterator has a copy of the view: `lent_owners`
    names the local when the iterator holds its address."""
    if low.answers.ownership.loans_of_view(local) is None:
        return low.value(expr), []
    outer, low.iterator_life = low.iterator_life, "block"
    try:
        value = low.value(expr)
    finally:
        low.iterator_life = outer
    named = (place for place in views.loan_places(low, local, expr.loc)
             if not views.is_view_local(low, place))
    return value, list(dict.fromkeys((*low.lent_owners(value), *named)))


def _cursor(low: Lowering, stmt: s.Loop, source: s.Items) -> None:
    """`Len` into a local, then the shape of a counted loop. The local of the length is
    in a region over the container (or the owners of a view): each round reads it, and a
    change that moves the storage of the container makes it stale. The length of a fixed array
    is a constant, so there the counter is in that region."""
    producer = _producer(low, source.iterable)
    base, owners, copy = _container(low, producer, stmt.loc)
    count = arrays.length_of(low, base, low.type_of(producer.recv), stmt.loc)
    counter = None
    if isinstance(count, p.Copy) and isinstance(count.place, p.Local):
        read = count.place.id
    else:
        read = counter = ctl.counter_of(low, stmt.loc)
        owners = _can_change(low, owners)
    low.emit(low.placement.begin_region(read, owners, stmt.loc, spine=True))
    _record_walk(low, stmt, source, p.Local(read), copy)
    ctl.counted_walk(low, stmt, count, lambda at: _binds(source, p.Index(base, at)),
                     counter=counter)


def _can_change(low: Lowering, owners: list[p.Place]) -> list[p.Place]:
    """The places of `owners` that a body can change: a constant never changes, and no source
    name reaches a temporary."""
    return [owner for owner in owners if not isinstance(root := p.root_of(owner), p.Static)
            and not (isinstance(root, p.Local) and low.placement.is_temporary(root.id))]


def _binds(source: s.Items, element: p.Place) -> tuple[ctl.Binds, ...]:
    """What the body writes first: the binder, with the value or the address of the place
    of its item."""
    if isinstance(source.binder, s.Discard):
        return ()
    value: r.Rvalue = (r.Ref(element, source.by.mode) if isinstance(source.by, s.Ref)
                       else r.Use(p.Copy(element)))
    return ((None, ((source.binder, value),)),)


def _map_cursor(low: Lowering, stmt: s.Loop, source: s.Items, kind: HashMapCursor) -> None:
    """The hidden cursor, then a header that steps it and switches on the tag of the answer,
    the body, which binds the payload, and the exit. A key of a walk of `.keys()` is in a
    region over the keys of the map (`KEY_SLOT`): a write of a value slot reaches no key. The
    cursor is in a region over the map, as the length of a `Cursor` walk is: a change that
    moves the storage of the map makes it stale (#956). The blocks are made in the order
    header, body, the block of the tag on the `None` edge, exit."""
    span = stmt.loc
    producer = _producer(low, source.iterable)
    owner, owners, copy = _container(low, producer, span)
    answer, some = _step_answer(low, source, span)
    stepped = _step_local(low, answer, True, owner, span)
    if isinstance(kind.view, Keys):
        low.walk_owners[stepped] = p.Index(low.walk_owners[stepped], p.KEY_SLOT)
    cursor = low.temporary(r.Use(ctl.i64(0)), BuiltinType.I64, span)
    low.emit(low.placement.begin_region(cursor, owners, span, spine=True))
    _record_walk(low, stmt, source, p.Local(cursor), copy)
    method = replace(producer.method, name=f"{CURSOR_NEXT}{kind.view.name}")
    step = _header_step(low, stmt, stepped, st.Builtin(method, ()), (
        (p.Copy(owner), Convention.IN_GUARANTEED),
        (p.Copy(p.Local(cursor)), Convention.INOUT)))
    payload: p.Place = p.Field(p.Downcast(p.Local(stepped), "Some"), 0)
    if isinstance(source.by, s.Ref):
        payload = p.Deref(payload)
    _rounds(low, stmt, step, _binds(source, payload), some)


def _step_local(low: Lowering, answer: EnumType, view: bool, owner: p.Place,
                span: Span) -> LocalId:
    """The temporary of the loop statement that takes the answer of each step."""
    stepped = low.new_local(answer, None, None, view=view)
    low.placement.temporary(stepped, False)
    low.emit([st.StorageLive(stepped, span)])
    low.walk_owners[stepped] = p.root_of(owner, keep_fields=True)
    return stepped


@dataclass(frozen=True, slots=True)
class _Step:
    """The header of a walk that steps: the tag of the answer, the header block, the state
    at the header, and the blocks of the body, of the `None` edge and of the exit."""
    tag: LocalId
    header: Block
    state: tuple[tuple[LocalId, ...], FlowState]
    body: Block
    done: Block
    exit: Block


def _header_step(low: Lowering, stmt: s.Loop, stepped: LocalId, callee: st.SlirCallee,
                 args: tuple[tuple[p.Operand, Convention], ...],
                 vars_changed: tuple[tuple[p.Place, bool], ...] = ()) -> _Step:
    """The header, which calls the step into `stepped` and reads the tag of its answer. The
    step of a walk of a value can change a `var` (`vars_changed`, the row of the walk)."""
    span = stmt.loc
    header = ctl.enter_header(low, stmt)
    state = ctl.header_state(low, stmt)
    low.placement.open_statement()
    low.emit([st.Call(p.Local(stepped), callee, args, span, vars_changed=vars_changed)])
    tag = low.temporary(r.Discriminant(p.Local(stepped)), BuiltinType.I32, span)
    low.placement.detach(tag)
    low.emit(low.placement.close_scope(span))
    return _Step(tag, header, state, low.new_block(), low.new_block(), low.new_block())


def _rounds(low: Lowering, stmt: s.Loop, step: _Step, binds: Sequence[ctl.Binds], some: int,
            held: Sequence[tuple[p.Place, Type]] = ()) -> None:
    """The rounds of a walk that steps: the `None` edge leaves."""
    ctl.rounds(low, stmt, (p.Copy(p.Local(step.tag)), step.tag, stmt.loc), step.body,
               step.header, step.done, step.exit, step.state, binds, leaves_at=1 - some,
               held=held)


def _step_answer(low: Lowering, source: s.Items, span: Span) -> tuple[EnumType, int]:
    """The type of the answer of a step, and the tag of its `Some`: `Maybe@(item)`, or
    `Maybe@(item*)` for a binder that points into the slot (ir.md 8.6)."""
    item = cast(IteratorType, deref_type(low.type_of(source.iterable))).element_type
    return ctl.maybe_of(low, PointerType(item) if isinstance(source.by, s.Ref) else item, span)


def producer_value(low: Lowering, node: e.Call, callee: Builtin) -> r.Aggregate:
    """A producer as a value. A lent one reads the place of its container, and an owned one
    moves the temporary into its state. A producer over a text reads its text where it is
    (`text_value`)."""
    ownership = low.answers.ownership
    lent = ownership.lent_of(node.shir_id)
    if lent is None:
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="an iterator producer with no state reached SLIR")
    heap = not lent or bool(ownership.lent_on_heap(node.shir_id))
    if produces_from_a_text(callee.method.family, callee.method.name, len(node.args)):
        return _text_value(low, node, callee, lent, heap)
    part = (p.Copy(_lent_container(low, callee, node.loc)) if lent
            else low.operand(callee.recv))
    container = cast(Type, deref_type(low.type_of(callee.recv)))
    view = HASHMAP_VIEWS.get(callee.method.name)
    source: r.IterSource = (r.IterElements(container, lent) if view is None
                            else r.IterMapView(container, view.name, lent))
    return r.Aggregate(r.AggIterator(low.type_of(node), source, heap), (part,))


def _text_value(low: Lowering, node: e.Call, callee: Builtin, lent: bool,
                heap: bool) -> r.Aggregate:
    """A producer over a text: a lent one reads its text, as a method of the string family
    reads its receiver, and an owned one moves the temporary into its state. The delimiter of
    `split` is moved when `borrow` took it (a temporary), and read when it is a place: the
    state of a lent iterator holds a view of it, and an owned one its own copy."""
    parts = [low.operand(callee.recv, in_place=True) if lent else low.operand(callee.recv)]
    delimiter: Optional[r.Delimiter] = None
    if node.args:
        held = node.args[0].value
        if low.answers.ownership.ownership_of(held.shir_id) is not None:
            delimiter = "taken"
            parts.append(low.operand(held))
        else:
            delimiter = "view" if lent else "copied"
            parts.append(low.operand(held, in_place=True))
    source = r.IterText(callee.method.name, lent, delimiter)
    return r.Aggregate(r.AggIterator(low.type_of(node), source, heap), tuple(parts))


def adapter_value(low: Lowering, node: e.Call, callee: Builtin) -> r.Aggregate:
    """A lazy adapter as a value: the move of its receiver, then the move of each argument,
    with the heap decision of `borrow`. A lent adapter reads the same answer as each other
    link of its chain."""
    ownership = low.answers.ownership
    lent = ownership.lent_of(node.shir_id)
    if lent is None:
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="an iterator adapter with no state reached SLIR")
    heap = not lent or bool(ownership.lent_on_heap(node.shir_id))
    parts = (calls.receiver(low, callee, node)[0][0],
             *(calls.argument(low, node, index, arg)[0] for index, arg in enumerate(node.args)))
    source = _iterator_type(low, callee.recv)
    argument = deref_type(low.type_of(node.args[0].value)) if node.args else None
    row = _adapter_row(callee.method.name, source, argument, node.loc)
    return r.Aggregate(r.AggIterator(low.type_of(node), row, heap), parts)


def _iterator_type(low: Lowering, value: e.ShirExpr) -> IteratorType:
    ty = deref_type(low.type_of(value))
    if not isinstance(ty, IteratorType):
        er.raise_internal_error("CE0000", span=value.loc,
                                detail=f"an adapter over {display_type(ty)} reached SLIR")
    return ty


_COUNTED: dict[str, type[r.IterTake | r.IterSkip | r.IterStepBy]] = {
    "take": r.IterTake, "skip": r.IterSkip, "step_by": r.IterStepBy}


def _adapter_row(name: str, source: IteratorType, argument: Type | None,
                 span: Span) -> r.IterAdapter:
    """The row of the source table of a lazy adapter (ir.md 8.7)."""
    if name in ("map", "filter") and isinstance(argument, FunctionType):
        return (r.IterMap if name == "map" else r.IterFilter)(source, argument)
    if name == "zip" and isinstance(argument, IteratorType):
        return r.IterZip(source, argument)
    if name == "enumerate" and argument is None:
        return r.IterEnumerate(source)
    if name == "clone_each" and argument is None:
        return r.IterCloneEach(source)
    if name in _COUNTED and argument is not None:
        return _COUNTED[name](source)
    if name == "chain" and isinstance(argument, IteratorType):
        return r.IterChain(source)
    if name == "take_while" and isinstance(argument, FunctionType):
        return r.IterTakeWhile(source, argument)
    if name == "flat_map" and isinstance(argument, FunctionType):
        return r.IterFlatMap(source, argument)
    er.raise_internal_error("CE0000", span=span,
                            detail=f"the adapter '{name}' with no row reached SLIR")


def range_value(low: Lowering, node: e.Range) -> r.Aggregate:
    """A range as a value (ir.md 8.9): an owned iterator, with its first value and its count."""
    if not low.typeck.range_value_of(node.shir_id):
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="a range that is no value reached SLIR as a value")
    start, end = ctl.bound(low, node.start), ctl.bound(low, node.end)
    first, count = ctl.range_operands(low, node, start, end)
    source = r.IterRange(-1 if node.reverse else 1)
    return r.Aggregate(r.AggIterator(low.type_of(node), source, True), (first, count))


def new_value(low: Lowering, node: e.Call, next_row: ResolvedCall,
              next_: st.SlirCallee) -> r.Aggregate:
    """`Iterator.new(nom x)`: an owned iterator, with the `next()` of `x`, whose callee row is
    `next_row`."""
    if not isinstance(next_, st.Direct):
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="an Iterator.new whose next() is no direct call reached SLIR")
    value = node.args[0].value
    source = r.IterNew(cast(Type, deref_type(low.type_of(value))), next_.symbol,
                       cast(Method, next_row.callee).receiver)
    return r.Aggregate(r.AggIterator(low.type_of(node), source, True), (low.operand(value),))


def _value_walk(low: Lowering, stmt: s.Loop, source: s.Items,
                kind: IteratorValue | Protocol) -> None:
    """The iterator, then a header that calls `next_fn`, or the `next()` of a `Protocol` walk
    with the iterator by the convention of its `self`, and switches on the tag of the answer,
    the body, and the exit. The blocks are made in the order header, body, the block of the
    tag on the `None` edge, exit."""
    span = stmt.loc
    iterator = _walked_iterator(low, stmt, source.iterable)
    _record_walk(low, stmt, source, iterator)
    target: st.SlirCallee
    owned_parts: tuple[tuple[int, Type], ...] = ()
    if isinstance(kind, Protocol):
        method = cast(Method, kind.next.callee)
        item, peeks = kind.item, False
        target = calls.user_method(low, method, kind.next)
        args: tuple[tuple[p.Operand, Convention], ...] = (
            (p.Copy(iterator), method.receiver),)
    else:
        ty = cast(IteratorType, deref_type(low.type_of(source.iterable)))
        item, peeks = ty.element_type, lends_a_part(ty)
        target, args = st.Indirect(p.Copy(iterator)), ()
        owned_parts = _owned_parts(low, ty)
    answer, some = ctl.maybe_of(low, item, span)
    takes_item = low.owns(item) and not peeks
    stepped = _step_local(low, answer, low.owns(item) and not takes_item and not owned_parts,
                          iterator, span)
    step = _header_step(low, stmt, stepped, target, args, views.var_change_places(
        low, low.answers.ownership.var_changes_of(source.iterable.shir_id), span))
    if takes_item or owned_parts:
        step.done.statements.append(low.placement.drop_step(stepped, span))
    payload: p.Place = p.Field(p.Downcast(p.Local(stepped), "Some"), 0)
    binds: tuple[ctl.Binds, ...] = ()
    if not isinstance(source.binder, s.Discard):
        read = p.Move(payload) if takes_item else p.Copy(payload)
        binds = ((None, ((source.binder, r.Use(read)),)),)
    elif takes_item:
        step.body.statements.append(low.placement.drop_step(stepped, span))
    held = tuple((p.Field(payload, index), part) for index, part in owned_parts)
    _rounds(low, stmt, step, binds, some, held)


def _owned_parts(low: Lowering, ty: IteratorType) -> tuple[tuple[int, Type], ...]:
    """The owning parts of a tuple item whose parts differ in mode: the round holds each one
    in a hidden owner local, and the binder views the item."""
    if len(ty.peeks) <= 1:
        return ()
    return tuple((index, part) for index, (part, lent) in enumerate(
        zip(item_parts(ty), ty.peeks, strict=True)) if not lent and low.owns(part))


def _walked_iterator(low: Lowering, stmt: s.Loop, iterable: e.ShirExpr) -> p.Place:
    """The place of the iterator of a walk: where it is for a walk in place, else a temporary
    of the loop statement, which takes the value."""
    if low.answers.ownership.in_place_of(stmt.shir_id):
        return agg.place_of(low, cast(e.LocalRef, iterable))
    outer, low.iterator_life = low.iterator_life, "loop"
    try:
        value = low.operand(iterable)
    finally:
        low.iterator_life = outer
    return p.Local(low.temporary(r.Use(value), low.type_of(iterable), stmt.loc))
