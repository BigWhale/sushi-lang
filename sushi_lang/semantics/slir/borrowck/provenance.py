"""The provenance of each value of a SLIR function: the storage that an address in it can point
into, as a forward dataflow over finished SLIR (docs/design/ir.md 8.13). It reads what each
statement does, and of a callee only the facts of its declaration; it reads no owner list of
the lowering, because the verifier compares the two (`verify_provenance.py`)."""
from __future__ import annotations

import enum
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, AbstractSet, Any, Callable, Iterable, Iterator, Mapping, NoReturn
from typing import Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics import method_effects as me
from sushi_lang.semantics.borrowed_return import answered_item, points_into
from sushi_lang.semantics.ffi_boundary import (
    STRING_FROM_VALID_BYTES_FUNCTION, STRING_REPAIRED_FUNCTION)
from sushi_lang.semantics.generics.iterators import CONSUMERS, NEXT, holds_an_iterator, lends_a_part
from sushi_lang.semantics.shir.callee import BuiltinMethod, Intrinsic
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.touches import makes_an_address, through
from sushi_lang.semantics.slir.borrowck.views import forward
from sushi_lang.semantics.slir.function import (
    SlirBlock, SlirFunction, address_locals, held_by_address)
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.place_types import is_inline, type_of_place
from sushi_lang.semantics.slir.printer import show
from sushi_lang.semantics.slir.rows import none, row_of
from sushi_lang.semantics.type_walk import walk_named_types
from sushi_lang.semantics.typesys import (
    ArrayType, IteratorType, PointerType, ReferenceType, Type, deref_type, owns_resource)

if TYPE_CHECKING:
    from sushi_lang.semantics.generics.list import TypeTables

_Node: TypeAlias = st.SlirStatement | tm.SlirTerminator
_Write: TypeAlias = st.Assign | st.Call


class Points(enum.Enum):
    """How a value points at the place of an `Origin`: it is a shallow copy of the value
    there, it is the address of the place, or it holds an address of any part of it."""
    VALUE = "value"
    ADDRESS = "address"
    UNDER = "under"


@dataclass(frozen=True, slots=True)
class Origin:
    """One storage place behind a value. The place has the root that holds it: a local, a
    parameter, a `var` or a constant, never a view or an address local behind another one."""
    place: p.Place
    points: Points


_Origins: TypeAlias = frozenset[Origin]


@dataclass(frozen=True, slots=True)
class Held:
    """The value of a local: what it borrows, and whether it owns the rest of its storage."""
    origins: _Origins = frozenset()
    owns: bool = False

    def joined(self, other: Held) -> Held:
        return Held(self.origins | other.origins, self.owns or other.owns)


_NOTHING = Held()
_NEW = Held(owns=True)


@dataclass(frozen=True, slots=True)
class Regions:
    """The regions of a local on the paths to a point, each as its index in
    `Provenance.begins`: the ones that wait for a write, the ones that hold for its value, and
    whether the value has no region yet."""
    waiting: frozenset[int] = frozenset()
    held: frozenset[int] = frozenset()
    bare: bool = False

    def joined(self, other: Regions) -> Regions:
        return Regions(self.waiting | other.waiting, self.held | other.held,
                       self.bare or other.bare)


@dataclass(slots=True)
class State:
    """The facts at one point: the value and the regions of each local, and the place of the
    `Ref` or the call that gave each address local its address."""
    values: dict[LocalId, Held] = field(default_factory=dict)
    regions: dict[LocalId, Regions] = field(default_factory=dict)
    refs: dict[LocalId, tuple[p.Place, ...]] = field(default_factory=dict)

    def copied(self) -> State:
        return State(dict(self.values), dict(self.regions), dict(self.refs))

    def joined(self, other: State) -> State:
        return State(_met(self.values, other.values, Held.joined),
                     _met(self.regions, other.regions, Regions.joined),
                     _met(self.refs, other.refs,
                          lambda one, two: tuple(dict.fromkeys((*one, *two)))))


def _met(one: dict, other: dict, join: Callable[[Any, Any], Any]) -> dict:
    found = dict(one)
    for key, value in other.items():
        known = found.get(key)
        found[key] = value if known is None or known == value else join(known, value)
    return found


#: The positions in `Call.args` of the sources of the answer of a `Direct` callee, by its
#: declaration: empty for an owned answer, None when no declaration is known.
Sources: TypeAlias = Callable[[st.Direct], Optional[tuple[int, ...]]]
Fail: TypeAlias = Callable[[str, Optional[Span]], NoReturn]

#: The count of the heap steps (an element, a pointee) that a place keeps. It bounds the walk
#: of a list of nodes, and a deeper place reads as any part of the place at the bound.
_HEAP_STEPS = 2


@dataclass(slots=True)
class Provenance:
    """The dataflow of one function."""
    function: SlirFunction
    drops: AbstractSet[str]
    types: TypeTables
    sources: Sources
    fail: Fail
    addresses: frozenset[LocalId] = frozenset()
    #: Each local that a region is for.
    viewed: frozenset[LocalId] = frozenset()
    begins: list[st.BeginBorrow] = field(default_factory=list)
    _index: dict[int, int] = field(default_factory=dict)
    _holds: dict[Optional[Type], bool] = field(default_factory=dict)

    def points(self) -> Iterator[tuple[BlockId, int, _Node, State]]:
        """Each node that a path reaches, its block and its index there, with the facts before
        it. The caller reads a state before it asks for the next one."""
        function = self.function
        self.addresses = address_locals(function)
        self.begins = [stmt for block in function.blocks for stmt in block.statements
                       if isinstance(stmt, st.BeginBorrow)]
        self.viewed = frozenset(region.view for region in self.begins)
        self._index = {id(region): at for at, region in enumerate(self.begins)}
        at_top = forward(
            function, State({local: self._brought_in(local) for local, _ in function.params}),
            self._after, State.joined)
        for block in function.blocks:
            if block.id in at_top:
                state = at_top[block.id].copied()
                for index, node in enumerate((*block.statements, block.terminator)):
                    yield block.id, index, node, state
                    self.step(state, node)

    def _after(self, block: SlirBlock, state: State) -> State:
        state = state.copied()
        for node in (*block.statements, block.terminator):
            self.step(state, node)
        return state

    def _brought_in(self, param: LocalId) -> Held:
        """The value of a parameter. SLIR does not say whether an iterator owns what it walks:
        the pointee of the parameter stands for that storage, which the caller keeps."""
        place = p.Local(param)
        if holds_an_iterator(deref_type(self.type_of(place))):
            return Held(frozenset({Origin(p.Deref(place), Points.UNDER)}))
        return _NEW

    def index_of(self, region: st.BeginBorrow) -> int:
        return self._index[id(region)]

    def step(self, state: State, node: _Node) -> None:
        row_of(STEPS, node, "provenance")(self, state, node)

    # -- types ---------------------------------------------------------------------------

    def type_of(self, place: p.Place) -> Optional[Type]:
        return type_of_place(self.function, place, self.types)

    def holds(self, ty: Optional[Type]) -> bool:
        """Whether a value of type `ty` can hold an address, or is a resource that its owner
        frees. An unknown type can."""
        if ty not in self._holds:
            self._holds[ty] = ty is None or owns_resource(ty, self.drops) or any(
                isinstance(each, (PointerType, ReferenceType)) for each in walk_named_types(ty))
        return self._holds[ty]

    def inline(self, base: p.Place) -> bool:
        """Whether an element of `base` is in the storage of `base`: a fixed array."""
        return isinstance(deref_type(self.type_of(base)), ArrayType)

    # -- places --------------------------------------------------------------------------

    def part(self, base: p.Place, step: p.Place) -> tuple[p.Place, bool]:
        """The part of `base` that the last step of `step` names, with each index read as any
        slot, and False when the bound of the heap steps ends the place at `base`."""
        if isinstance(step, p.Capture):
            return p.Capture(base, step.index), True
        if isinstance(step, p.Field):
            return p.Field(base, step.index), True
        if isinstance(step, p.Downcast):
            return p.Downcast(base, step.variant), True
        if isinstance(step, p.Deref) and isinstance(self.type_of(base), ReferenceType):
            return base, True
        if sum(isinstance(each, (p.Index, p.Deref)) for each in p.with_bases(base)) >= _HEAP_STEPS:
            return base, False
        if isinstance(step, p.Index):
            return p.Index(base, p.KEY_SLOT if step.index == p.KEY_SLOT else p.ANY_SLOT), True
        return p.Deref(base), True

    def normal(self, place: p.Place) -> p.Place:
        """`place` in the form of the place of an `Origin`. The bound of the heap steps ends it,
        and each later step is a part of the place there."""
        steps, exact = p.with_bases(place)[::-1], True
        place = steps[0]
        for step in steps[1:]:
            place, exact = self._stepped(place, exact, step)
        return place

    def storage(self, state: State, place: p.Place) -> frozenset[tuple[p.Place, bool]]:
        """Where `place` is: each place with its own root, and whether it is exact. Not exact
        is any part of it."""
        if isinstance(place, p.Local):
            if place.id not in self.addresses and not held_by_address(self.function, place):
                return frozenset({(place, True)})
            return frozenset((each.place, each.points is Points.ADDRESS)
                             for each in state.values.get(place.id, _NOTHING).origins)
        if not isinstance(place, (p.Field, p.Index, p.Downcast, p.Deref)):
            return frozenset({(place, True)})
        if (isinstance(place, p.Deref) and isinstance(place.base, p.Local)
                and place.base.id in self.addresses):
            return self.storage(state, place.base)
        if isinstance(place, (p.Field, p.Downcast)) or (
                isinstance(place, p.Index) and self.inline(place.base)):
            return frozenset(self._stepped(base, exact, place)
                             for base, exact in self.storage(state, place.base))
        return frozenset(self._loaded(each, place) for each in self.read(state, place.base))

    def _stepped(self, base: p.Place, exact: bool, step: p.Place) -> tuple[p.Place, bool]:
        return self.part(base, step) if exact else (base, False)

    def _loaded(self, origin: Origin, step: p.Index | p.Deref) -> tuple[p.Place, bool]:
        """The place behind the pointer `origin`."""
        if origin.points is Points.ADDRESS and isinstance(step, p.Deref):
            return origin.place, True
        return self._stepped(origin.place, origin.points is not Points.UNDER, step)

    # -- values --------------------------------------------------------------------------

    def read(self, state: State, place: p.Place) -> _Origins:
        """What a shallow copy of the value at `place` points into."""
        found: set[Origin] = set()
        for at, exact in self.storage(state, place):
            held = self.holder(state, at)
            if held is None or held.owns:
                found.add(Origin(at, Points.VALUE if exact else Points.UNDER))
            if held is not None:
                found |= self.projected(held.origins, at, exact)
        return frozenset(found)

    def taken(self, state: State, place: p.Place) -> Held:
        """The value that a move takes out of `place`: its owner is the reader."""
        taken = _NOTHING
        for at, exact in self.storage(state, place):
            held = self.holder(state, at)
            taken = taken.joined(_NEW if held is None else Held(
                self.projected(held.origins, at, exact), held.owns))
        return taken

    def holder(self, state: State, at: p.Place) -> Optional[Held]:
        root = p.with_bases(at)[-1]
        return state.values.get(root.id) if isinstance(root, p.Local) else None

    def projected(self, origins: _Origins, at: p.Place, exact: bool) -> _Origins:
        """`origins` of a whole local, read at the part `at` of it."""
        steps = p.with_bases(at)[-2::-1]
        if not origins or exact and not steps:
            return origins
        found = set()
        for each in origins:
            place, known = each.place, exact and each.points is Points.VALUE
            for step in steps if known else ():
                place, known = self._stepped(place, known, step)
            found.add(Origin(place, Points.VALUE if known else Points.UNDER))
        return frozenset(found)

    def operand(self, state: State, operand: p.Operand) -> Held:
        if isinstance(operand, p.Const):
            return Held(frozenset({Origin(_static(operand.constant), Points.VALUE)}), True)
        if not self.holds(self.type_of(operand.place)):
            return _NEW
        if isinstance(operand, p.Move):
            return self.taken(state, operand.place)
        return Held(self.read(state, operand.place))

    def parts(self, state: State, operands: Iterable[p.Operand]) -> Held:
        """The value that holds each of `operands`."""
        found = _NOTHING
        for each in operands:
            found = found.joined(self.operand(state, each))
        return Held(under(found.origins), found.owns)

    def given(self, state: State, stmt: _Write) -> Held:
        """The value that `stmt` writes. A plain value holds no address, but a view local, a
        temporary that holds the answer of a get-out, and a length in a region name the owner of
        what they read."""
        dest = st.written_place(stmt)
        assert dest is not None
        node = stmt.rvalue if isinstance(stmt, st.Assign) else stmt.callee
        local = self.function.locals[dest.id.index] if isinstance(dest, p.Local) else None
        ty = self.type_of(dest)
        views = local is not None and (
            local.view or local.by_address or local.name is None and local.id.index != 0 and _gets_out(node)
            or isinstance(node, r.Len) and local.id in self.viewed)
        if not views and not makes_an_address(stmt) and not self.holds(ty):
            return _NEW
        held = row_of(PROVENANCE, node, "provenance of a value")(self, state, node, stmt)
        if (local is not None and local.view and held == _NEW and self.holds(ty)
                and not isinstance(node, r.Aggregate)):
            self.fail(f"{show(stmt)} gives a view a new value, which no owner keeps", stmt.span)
        return Held(held.origins) if local is not None and local.view else held

    def written_local(self, stmt: _Write) -> Optional[LocalId]:
        """The local that `stmt` gives a whole value. A write through an address local gives it
        none."""
        place = st.written_place(stmt)
        whole = isinstance(place, p.Local) and (
            place.id not in self.addresses or makes_an_address(stmt))
        return place.id if whole and isinstance(place, p.Local) else None

    def written_view(self, stmt: _Write) -> Optional[LocalId]:
        """The local of a region that `stmt` gives a whole value."""
        local = self.written_local(stmt)
        return local if local in self.viewed else None

    # -- the loans of a region -------------------------------------------------------------

    def named(self, state: State, loans: Iterable[p.Place]) -> set[p.Place]:
        """Each place that a region over `loans` names, as the check of a view reads it: a
        loan, its place behind an address local, and the loans of each view under it."""
        found: dict[p.Place, None] = {}
        work = list(loans)
        while work:
            each = work.pop()
            if each in found:
                continue
            found[each] = None
            work += through(each, state.refs)
            root = p.root_of(each)
            if isinstance(root, p.Local) and root.id in state.regions and root.id not in state.refs:
                regions = state.regions[root.id]
                work += [loan for at in regions.held | regions.waiting
                         for loan in self.begins[at].loans]
        return {self.normal(each) for each in found}


def under(origins: _Origins) -> _Origins:
    """`origins` of a value that holds the value with them."""
    return frozenset(each if each.points is Points.UNDER else replace(each, points=Points.UNDER)
                     for each in origins)


def _static(constant: k.Constant) -> p.Static:
    return p.Static(constant, None)  # type: ignore[arg-type]


def _gets_out(node: object) -> bool:
    return (isinstance(node, st.Builtin) and isinstance(node.method, BuiltinMethod)
            and me.answers_view(node.method))


# -- the walk -----------------------------------------------------------------------------------


def _writes(flow: Provenance, state: State, stmt: _Write) -> None:
    place = st.written_place(stmt)
    assert place is not None
    held = flow.given(state, stmt)
    local = flow.written_local(stmt)
    if local is not None:
        state.values[local] = held
        if local in flow.viewed:
            waiting = state.regions.get(local, Regions()).waiting
            state.regions[local] = Regions(held=waiting, bare=not waiting)
        address = _address_of(stmt)
        if address is not None:
            state.refs[local] = (address,)
        return
    if not held.origins:
        return
    for at, _ in flow.storage(state, place):
        root = p.with_bases(at)[-1]
        if isinstance(root, p.Local):
            state.values[root.id] = state.values.get(root.id, _NEW).joined(
                Held(under(held.origins)))


def _address_of(stmt: _Write) -> Optional[p.Place]:
    """The place that an address local names after `stmt`, as `touches.address_defs`."""
    if not makes_an_address(stmt):
        return None
    if isinstance(stmt, st.Assign):
        return stmt.rvalue.place if isinstance(stmt.rvalue, r.Ref) else None
    receiver = stmt.args[0][0]
    return p.Index(receiver.place, p.ANY_SLOT) if isinstance(receiver, p.Copy) else None


def _begins(flow: Provenance, state: State, region: st.BeginBorrow) -> None:
    known = state.regions.get(region.view, Regions())
    here = frozenset({flow.index_of(region)})
    state.regions[region.view] = (Regions(held=here) if known.bare
                                  else Regions(waiting=here, held=known.held))


def _ends(_flow: Provenance, state: State, marker: st.StorageLive | st.StorageDead) -> None:
    for facts in (state.values, state.regions, state.refs):
        facts.pop(marker.local, None)  # type: ignore[attr-defined]


#: The row of each class in the dataflow.
STEPS: Mapping[type, Callable[..., None]] = {
    st.Assign: _writes, st.Call: _writes, st.BeginBorrow: _begins,
    st.StorageLive: _ends, st.StorageDead: _ends, st.Drop: none, st.DropIfSet: none,
    tm.Goto: none, tm.SwitchInt: none, tm.Choice: none, tm.Return: none, tm.Trap: none,
    tm.Unreachable: none,
}


# -- the value of each rvalue -------------------------------------------------------------------


def _new(*_: object) -> Held:
    return _NEW


def _of_a_use(flow: Provenance, state: State, node: r.Use, stmt: st.Assign) -> Held:
    """A constant is static storage, and the local that holds it owns none. A local by address
    gets the address of the place, or of a copy that is its own storage."""
    if held_by_address(flow.function, stmt.place):
        if not node.copied and isinstance(node.operand, p.Copy):
            return _address_in(flow, state, node.operand.place)
        if not flow.holds(flow.type_of(stmt.place)):
            return _NOTHING
    if isinstance(node.operand, p.Copy):
        return Held(flow.read(state, node.operand.place))
    held = flow.operand(state, node.operand)
    return Held(held.origins) if isinstance(node.operand, p.Const) else held


def _of_a_len(flow: Provenance, state: State, node: r.Len, _: st.Assign) -> Held:
    """A length is read from the value that holds the items, so a change that moves the items
    makes it stale."""
    return Held(flow.read(state, node.place))


def _of_a_clone(flow: Provenance, state: State, node: r.Clone, _: st.Assign) -> Held:
    """A deep copy is a new value. The copy of an iterator has a state of its own, with a copy
    of each container that the state owns, and it walks each storage that the state borrows."""
    if isinstance(node.operand, p.Const) or not holds_an_iterator(
            deref_type(flow.type_of(node.operand.place))):
        return _NEW
    read = flow.read(state, node.operand.place)
    walked = frozenset(each for each in read if each.points is not Points.VALUE)
    return Held(walked, walked != read)


def _of_an_aggregate(flow: Provenance, state: State, node: r.Aggregate, _: st.Assign) -> Held:
    if isinstance(node.kind, r.AggIterator):
        return row_of(ITERATORS, node.kind.source, "provenance of an iterator")(
            flow, state, node.kind.source, node.parts)
    parts = node.parts
    if isinstance(node.kind, r.AggArray):
        parts = tuple(_moved_in(node.kind.runs, parts))
    held = flow.parts(state, parts)
    allocates = not parts or isinstance(node.kind, (r.AggArray, r.AggClosure))
    return Held(held.origins, held.owns or allocates)


def _moved_in(runs: Iterable[r.ArrayRun], parts: tuple[p.Operand, ...]) -> Iterator[p.Operand]:
    """The parts that an array holds: each slot of a repeated value is a deep copy of it."""
    at = 0
    for run in runs:
        if isinstance(run, r.RunOne):
            yield parts[at]
        at += r.run_width(run)


def _of_a_slice(flow: Provenance, state: State, node: r.Slice, _: st.Assign) -> Held:
    return Held(_lent(flow, state, node.place))


def _lent(flow: Provenance, state: State, place: p.Place) -> _Origins:
    """What a view of the items of `place` points into: the storage of a fixed array, and what
    a shallow copy that holds the array borrows; the buffer of any other value."""
    if not flow.inline(place):
        return flow.read(state, place)
    found: set[Origin] = set()
    for at, exact in flow.storage(state, place):
        found.add(Origin(at, Points.ADDRESS if exact else Points.UNDER))
        held = flow.holder(state, at)
        if held is not None:
            found |= under(flow.projected(held.origins, at, exact))
    return frozenset(found)


def _of_a_ref(flow: Provenance, state: State, node: r.Ref, _: st.Assign) -> Held:
    return _address_in(flow, state, node.place)


def _address_in(flow: Provenance, state: State, place: p.Place) -> Held:
    return Held(frozenset(Origin(at, Points.ADDRESS if exact else Points.UNDER)
                          for at, exact in flow.storage(state, place)))


# -- the value of each iterator -----------------------------------------------------------------


def _walks_a_container(flow: Provenance, state: State,
                       source: r.IterElements | r.IterMapView | r.IterText,
                       parts: tuple[p.Operand, ...]) -> Held:
    """A lent cursor walks what it reads, and an owned one the container or the text that it
    took, or its own copy of a plain array. The state can hold its own copy of the delimiter of
    `split`, and no item points into the delimiter."""
    if isinstance(source, r.IterText) and source.delimiter == "copied":
        parts = parts[:1]
    read = [_lent(flow, state, part.place) if source.lent and isinstance(part, p.Copy)
            else flow.operand(state, part).origins for part in parts]
    owns = not (source.lent and isinstance(parts[0], p.Copy)) and flow.operand(
        state, parts[0]).owns
    return Held(under(frozenset().union(*read)), owns)


def _walks_no_storage(*_: object) -> Held:
    return _NOTHING


def _walks_one(flow: Provenance, state: State, _: r.IterSource,
               parts: tuple[p.Operand, ...]) -> Held:
    """An adapter walks its inner iterator. Its function gives no address (a function value has
    no `peek` return), and its count is plain."""
    return flow.parts(state, parts[:1])


def _walks_two(flow: Provenance, state: State, _: r.IterSource,
               parts: tuple[p.Operand, ...]) -> Held:
    return flow.parts(state, parts)


#: The row of each producer and each adapter.
ITERATORS: Mapping[type, Callable[..., Held]] = {
    r.IterElements: _walks_a_container, r.IterMapView: _walks_a_container,
    r.IterText: _walks_a_container, r.IterRange: _walks_no_storage, r.IterNew: _walks_one,
    r.IterMap: _walks_one, r.IterFilter: _walks_one, r.IterEnumerate: _walks_one,
    r.IterZip: _walks_two, r.IterCloneEach: _walks_one, r.IterTake: _walks_one,
    r.IterSkip: _walks_one, r.IterStepBy: _walks_one, r.IterChain: _walks_two,
    r.IterTakeWhile: _walks_one, r.IterFlatMap: _walks_one,
}


def _item(flow: Provenance, state: State, iterator: p.Place) -> Held:
    """An item of `iterator`: a new value, or a view of the storage that the iterator walks."""
    ty = deref_type(flow.type_of(iterator))
    if isinstance(ty, IteratorType) and not lends_a_part(ty):
        return _NEW
    return Held(under(_copied_out(flow, state, flow.read(state, iterator), None)))


def _copied_out(flow: Provenance, state: State, walked: _Origins,
                item: Optional[Type]) -> _Origins:
    """What a shallow copy of an item points into, when its iterator walks `walked`. A local
    that owns nothing holds views only, and the copy of one points behind that local, except
    for a view of items of the type `item` (`points_into`)."""
    def holds_views(origin: Origin) -> bool:
        held = flow.holder(state, origin.place)
        return (held is not None and not held.owns and is_inline(flow.function, origin.place)
                and not points_into(item, flow.type_of(origin.place)))
    return frozenset(each for each in walked if not holds_views(each))


# -- the answer of each callee --------------------------------------------------------------------


def _answer_of_a_function(flow: Provenance, state: State, callee: st.Direct,
                          call: st.Call) -> Held:
    """The answer of a `peek` return reads each source of the declaration
    (`borrowed_return.source_positions`). Any other answer is a new value: its function cannot
    give back an iterator that it took (CE2411). A method of a type parameter has no declaration: a
    view that it writes reads each argument."""
    positions = flow.sources(callee)
    unknown = isinstance(call.dest, p.Local) and flow.function.locals[call.dest.id.index].view
    if positions == () or positions is None and not unknown:
        return _NEW
    item = answered_item(flow.type_of(call.dest), callee.answers_address)
    found = _NOTHING
    for operand, convention in (call.args if positions is None
                                else [call.args[at] for at in positions]):
        given = Held(flow.read(state, operand.place)) if isinstance(
            operand, p.Copy) else flow.operand(state, operand)
        if not isinstance(operand, p.Const) and isinstance(
                deref_type(flow.type_of(operand.place)), IteratorType):
            given = Held(_copied_out(flow, state, given.origins, item), given.owns)
        found = found.joined(given)
        if (convention.by_address and isinstance(operand, p.Copy)
                and points_into(item, flow.type_of(operand.place))):
            found = found.joined(Held(frozenset(
                Origin(at, Points.UNDER) for at, _ in flow.storage(state, operand.place))))
    return Held(under(found.origins))


def _answer_of_a_value(flow: Provenance, state: State, callee: st.Indirect,
                       _: st.Call) -> Held:
    """The step of an iterator, or the call of a function value, which has no `peek` return."""
    operand = callee.operand
    if not isinstance(operand, p.Const) and isinstance(
            deref_type(flow.type_of(operand.place)), IteratorType):
        return _item(flow, state, operand.place)
    return _NEW


def _answer_of_a_builtin(flow: Provenance, state: State, callee: st.Builtin,
                         call: st.Call) -> Held:
    method = callee.method
    if isinstance(method, Intrinsic):
        if method.name in NEW_VALUES:
            return Held(flow.parts(state, [
                each for each, _ in call.args if isinstance(each, p.Move)]).origins, True)
    elif method.family in FAMILIES:
        return FAMILIES[method.family](flow, state, method, call)
    flow.fail(f"{show(call)} can give an address, and its callee has no transfer rule", call.span)


#: The intrinsics whose answer can hold an address: each one makes a new value.
NEW_VALUES = frozenset({
    "string.from_bytes", STRING_REPAIRED_FUNCTION, STRING_FROM_VALID_BYTES_FUNCTION, "List.new",
    "List.with_capacity", "HashMap.new", "Own.alloc", "interp", "to_str"})


#: The methods of a container or a string whose answer is a new value. A method with the effect
#: `gives_held` hands over a value that its receiver owned, and needs no row.
NEW_ANSWERS = frozenset({
    (me.ARRAY_FAMILY, "s"), (me.ARRAY_FAMILY, "ss"), (me.STRING_FAMILY, "concat")})


def _of_a_container(flow: Provenance, state: State, method: BuiltinMethod, call: st.Call) -> Held:
    """A method of a container or a string: the address of a slot, a view of what the receiver
    holds (the rows of `VIEW_ANSWERS`), or a new value (`NEW_ANSWERS`)."""
    receiver = call.args[0][0] if call.args else None
    if me.gives_an_address(method) and isinstance(receiver, p.Copy):
        keys = method.name == f"{me.CURSOR_NEXT}keys"
        slot = p.Index(receiver.place, p.KEY_SLOT if keys else p.ANY_SLOT)
        whole = isinstance(flow.type_of(call.dest), PointerType)
        return Held(frozenset(Origin(at, Points.ADDRESS if whole and exact else Points.UNDER)
                              for at, exact in flow.storage(state, slot)))
    if me.answers_view(method) and receiver is not None:
        if isinstance(receiver, p.Const):
            return flow.operand(state, receiver)
        if method.family == me.OWN_FAMILY:
            return Held(flow.read(state, p.Deref(p.Field(receiver.place, 0))))
        if method.family == me.STRING_FAMILY:
            return Held(under(flow.read(state, receiver.place)))
        return Held(under(flow.read(state, p.Index(receiver.place, p.ANY_SLOT))))
    if (method.family, method.name) not in NEW_ANSWERS and not (
            method.family != me.STRING_FAMILY and me.effect_of(method.name).gives_held):
        flow.fail(f"{show(call)} can give an address, and its method has no transfer rule",
                  call.span)
    return _NEW


def _of_a_wrapper(flow: Provenance, state: State, method: BuiltinMethod, call: st.Call) -> Held:
    """A method of a `Result` or a `Maybe` answers the payload of its receiver or an argument.
    The function of a `map_err` gives no address (`_walks_one`)."""
    given = call.args[:1] if method.name == "map_err" else call.args
    return flow.parts(state, [each for each, _ in given])


def _of_an_iterator(flow: Provenance, state: State, method: BuiltinMethod, call: st.Call) -> Held:
    """An item, or the new value of a consumer. A `fold` can answer an iterator that it took as
    its first value; its function answers no view of an item."""
    receiver = call.args[0][0] if call.args else None
    if method.name == NEXT and isinstance(receiver, (p.Copy, p.Move)):
        return _item(flow, state, receiver.place)
    if method.name in CONSUMERS:
        first = [each for each, _ in call.args[1:] if isinstance(each, p.Move)]
        walks = holds_an_iterator(flow.type_of(call.dest))
        return Held(flow.parts(state, first).origins, True) if walks else _NEW
    flow.fail(f"{show(call)} can give an address, and its method has no transfer rule", call.span)


#: The row of each family of `METHOD_TYPE_REGISTRY`.
FAMILIES: Mapping[str, Callable[..., Held]] = {
    me.ARRAY_FAMILY: _of_a_container, me.LIST_FAMILY: _of_a_container,
    me.HASHMAP_FAMILY: _of_a_container, me.OWN_FAMILY: _of_a_container,
    me.STRING_FAMILY: _of_a_container, me.RESULT_FAMILY: _of_a_wrapper,
    me.MAYBE_FAMILY: _of_a_wrapper, me.ITERATOR_FAMILY: _of_an_iterator,
    me.PRIMITIVE_FAMILY: _new, me.FUNCTION_FAMILY: _new, me.FOREIGN_PTR_FAMILY: _new,
    me.CLONE_FAMILY: _new, me.ARRAY_HASH_FAMILY: _new, me.DERIVED_HASH_FAMILY: _new,
    me.CONTRACT_FAMILY: _new,
}

#: The row of each rvalue class and each callee class.
PROVENANCE: Mapping[type, Callable[..., Held]] = {
    r.Use: _of_a_use, r.Clone: _of_a_clone, r.Aggregate: _of_an_aggregate,
    r.Slice: _of_a_slice, r.Ref: _of_a_ref, r.Binary: _new, r.Unary: _new, r.Cast: _new,
    r.Discriminant: _new, r.Len: _of_a_len, r.CharRange: _new, r.CharDecode: _new,
    st.Direct: _answer_of_a_function, st.Indirect: _answer_of_a_value,
    st.Builtin: _answer_of_a_builtin,
}
