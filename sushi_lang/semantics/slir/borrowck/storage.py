"""Which storage of the function each view holds an address in (docs/design/ir.md 8.6, 8.13).

A loan names the owner of what a view reads. It does not say where the address in the view
points: a slice of a fixed array that is inline in a local, and a `Ref` of a local or of a
part inline in one, point into the storage of that local, also when the local is a copy that
owns nothing. A slice of a `T[]`, of a string and of a `List@(T)` points at the heap, so it
holds the addresses that its base holds.

A forward dataflow gives each view local and each address local, at each point, its addresses
on the paths to that point (`Address`), met by union. The end or the restart of the storage
(`StorageDead`, `StorageLive`) ends each address in it. Two rules read the facts:

- the check of a view: a later round of a loop starts the storage again while a live view reads
  the value of an earlier round (`restarts`, CE2412);
- the verifier: no statement reads a view through an address that ended (`ended_reads`).

The answer of a call can hold an address of an argument only when the regions of the answer
name an owner of the argument. A lent iterator is not judged.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Iterator, Mapping, Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import points_into, viewed_item
from sushi_lang.semantics.method_effects import gives_an_address
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.liveness import uses, written_through_address
from sushi_lang.semantics.slir.borrowck.touches import address_defs, makes_an_address
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.place_types import is_inline, type_of_place
from sushi_lang.semantics.slir.rows import none, nothing, row_of
from sushi_lang.semantics.slir.terminators import successors
from sushi_lang.semantics.typesys import ArrayType


@dataclass(frozen=True, slots=True)
class Address:
    """An address in the storage of `storage`, which the statement at `given` put into the
    view. `ended` says that the storage ended or started again after it."""
    storage: LocalId
    given: Span = field(compare=False)
    ended: bool = False


_Held: TypeAlias = frozenset[Address]
_State: TypeAlias = dict[LocalId, _Held]
_Node: TypeAlias = st.SlirStatement | tm.SlirTerminator
_NONE: _Held = frozenset()


@dataclass(frozen=True, slots=True)
class Restart:
    """The storage `storage` starts again at `span`, the statement `index` of `block`, while
    `view` holds an address in it that the statement at `given` made."""
    block: BlockId
    index: int
    span: Span
    storage: LocalId
    view: LocalId
    given: Span


@dataclass(slots=True)
class _Facts:
    """The views of one function, and the roots of the loans of each local."""
    function: SlirFunction
    addresses: frozenset[LocalId]
    views: frozenset[LocalId]
    loans: dict[LocalId, set[p.Place]] = field(default_factory=dict)

    def roots_of(self, root: p.Place) -> set[p.Place]:
        """`root`, and the root of each loan behind it."""
        found: set[p.Place] = set()
        work = [root]
        while work:
            each = work.pop()
            if each not in found:
                found.add(each)
                work += self.loans.get(each.id, ()) if isinstance(each, p.Local) else ()
        return found


def restarts(function: SlirFunction) -> Iterator[Restart]:
    """Each `StorageLive` of a local while a view holds an address in the storage that the
    local had before. The caller asks whether the view is live."""
    for block, index, node, state in _points(function):
        if isinstance(node, st.StorageLive):
            for view, held in state.items():
                for address in _in_order(held):
                    if address.storage == node.local and not address.ended and view != node.local:
                        yield Restart(block, index, node.span, node.local, view, address.given)


def ended_reads(function: SlirFunction) -> Iterator[tuple[_Node, LocalId, LocalId]]:
    """Each statement that reads a view through an address that ended on a path, with the
    view and the storage."""
    addresses = frozenset(local for local, _ in address_defs(function).values())
    for _block, _index, node, state in _points(function):
        through = written_through_address(node, addresses)
        for view in dict.fromkeys((*uses(node), *(() if through is None else (through,)))):
            for address in _in_order(state.get(view, _NONE)):
                if address.ended:
                    yield node, view, address.storage


def _in_order(held: _Held) -> list[Address]:
    return sorted(held, key=lambda each: (each.storage.index, each.ended))


def _points(function: SlirFunction) -> Iterator[tuple[BlockId, int, _Node, _State]]:
    """Each node that a path reaches, with the addresses of each view before it. A function
    in which no statement puts an address of a local into a view has no point."""
    facts = _facts_of(function)
    if not any(_makes_one(facts, stmt) for block in function.blocks for stmt in block.statements):
        return
    blocks = {block.id: block for block in function.blocks}
    at_top: dict[BlockId, _State] = {function.entry: {}}
    work = [function.entry]
    while work:
        block = blocks[work.pop()]
        state = dict(at_top[block.id])
        for node in (*block.statements, block.terminator):
            row_of(POINTS, node, "the addresses of a view")(facts, state, node)
        for target in successors(block.terminator):
            known = at_top.get(target)
            met = state if known is None else {
                view: known.get(view, _NONE) | state.get(view, _NONE)
                for view in known.keys() | state.keys()}
            if met != known:
                at_top[target] = dict(met)
                work.append(target)
    for block in function.blocks:
        if block.id not in at_top:
            continue
        state = dict(at_top[block.id])
        for index, node in enumerate((*block.statements, block.terminator)):
            yield block.id, index, node, state
            row_of(POINTS, node, "the addresses of a view")(facts, state, node)


def _facts_of(function: SlirFunction) -> _Facts:
    addresses = frozenset(local for local, _ in address_defs(function).values())
    views = addresses | {local.id for local in function.locals if local.view}
    facts = _Facts(function, addresses, views)
    for block in function.blocks:
        for stmt in block.statements:
            if isinstance(stmt, st.BeginBorrow):
                facts.loans.setdefault(stmt.view, set()).update(map(p.root_of, stmt.loans))
    return facts


def _makes_one(facts: _Facts, stmt: st.SlirStatement) -> bool:
    return isinstance(stmt, (st.Assign, st.Call)) and bool(_given(facts, {}, stmt))


# -- the walk ---------------------------------------------------------------------------------


def _writes(facts: _Facts, state: _State, stmt: st.Assign | st.Call) -> None:
    """A write of a whole view gives it new addresses. A write through an address local is no
    write of the local."""
    place = st.written_place(stmt)
    if isinstance(place, p.Local) and place.id in facts.views and (
            place.id not in facts.addresses or makes_an_address(stmt)):
        state[place.id] = _given(facts, state, stmt)


def _ends(_facts: _Facts, state: _State, marker: st.StorageLive | st.StorageDead) -> None:
    state.pop(marker.local, None)
    for view, held in state.items():
        if any(address.storage == marker.local for address in held):
            state[view] = frozenset(replace(address, ended=True)
                                    if address.storage == marker.local else address
                                    for address in held)


#: The row of each class in the dataflow: what it does to the addresses of a view.
POINTS: Mapping[type, Callable[..., None]] = {
    st.Assign: _writes, st.Call: _writes, st.StorageLive: _ends, st.StorageDead: _ends,
    st.BeginBorrow: none, st.Drop: none, st.DropIfSet: none, tm.Goto: none, tm.SwitchInt: none,
    tm.Choice: none, tm.Return: none, tm.Trap: none, tm.Unreachable: none,
}


# -- the addresses of a value -------------------------------------------------------------------


def _given(facts: _Facts, state: _State, stmt: st.Assign | st.Call) -> _Held:
    """The addresses in the value that `stmt` writes."""
    node = stmt.rvalue if isinstance(stmt, st.Assign) else stmt.callee
    return frozenset(replace(address, given=stmt.span)
                     for address in row_of(GIVES, node, "addresses of a value")(
                         facts, state, node, stmt))


def _of(state: _State, place: p.Place) -> _Held:
    """The addresses that the value of `place` holds. An element of an array or of a slice is
    an owned value, never a view (CE2411), so its value holds none: a string or a `T[]` there
    points at the heap."""
    if any(isinstance(each, p.Index) for each in p.with_bases(place)):
        return _NONE
    return _of_root(state, place)


def _of_root(state: _State, place: p.Place) -> _Held:
    """The addresses that the root of `place` holds: `place` is behind one of them when it is
    not inline in the root."""
    root = p.root_of(place)
    return state.get(root.id, _NONE) if isinstance(root, p.Local) else _NONE


def _to(facts: _Facts, state: _State, place: p.Place, span: Span) -> _Held:
    """The address of `place`: in the storage of its root local when `place` is inline there,
    else behind an address that the root holds."""
    root = p.root_of(place)
    if not isinstance(root, p.Local):
        return _NONE
    if root.id not in facts.addresses and is_inline(facts.function, place):
        return frozenset({Address(root.id, span)})
    return _of_root(state, place)


def _of_a_copy(_facts: _Facts, state: _State, node: r.Use, _: object) -> _Held:
    return _of_parts(state, (node.operand,))


def _of_an_aggregate(_facts: _Facts, state: _State, node: r.Aggregate, _: object) -> _Held:
    return _of_parts(state, node.parts)


def _of_parts(state: _State, parts: Iterable[p.Operand]) -> _Held:
    return _NONE.union(*(_of(state, part.place) for part in parts
                         if isinstance(part, (p.Copy, p.Move))))


def _of_a_slice(facts: _Facts, state: _State, node: r.Slice, stmt: st.Assign) -> _Held:
    if isinstance(type_of_place(facts.function, node.place), ArrayType):
        return _to(facts, state, node.place, stmt.span)
    return _of(state, node.place)


def _of_a_ref(facts: _Facts, state: _State, node: r.Ref, stmt: st.Assign) -> _Held:
    return _to(facts, state, node.place, stmt.span)


def _of_an_answer(facts: _Facts, state: _State, _: object, call: st.Call) -> _Held:
    """The answer of a `peek` return: what each argument that it borrows gives. An argument by
    address gives its place too, when it holds a fixed array that the answer can point into."""
    item = viewed_item(type_of_place(facts.function, call.dest))
    if item is None:
        return _NONE
    root = p.root_of(call.dest)
    lent = facts.roots_of(root) - {root}
    held = [each for operand, convention in call.args
            if isinstance(operand, (p.Copy, p.Move))
            and lent & facts.roots_of(p.root_of(operand.place))
            for each in (_of(state, operand.place),
                         _to(facts, state, operand.place, call.span)
                         if convention.by_address and points_into(
                             item, type_of_place(facts.function, operand.place)) else _NONE)]
    return _NONE.union(*held)


def _of_a_builtin(facts: _Facts, state: _State, node: st.Builtin, call: st.Call) -> _Held:
    """The answer of a built-in method reads what its receiver reads. The address of a slot is
    in the storage of a fixed array."""
    receiver: Optional[p.Operand] = call.args[0][0] if call.args else None
    if not isinstance(receiver, (p.Copy, p.Move)):
        return _NONE
    if (isinstance(node.method, BuiltinMethod) and gives_an_address(node.method)
            and isinstance(type_of_place(facts.function, receiver.place), ArrayType)):
        return _to(facts, state, receiver.place, call.span)
    return _of(state, receiver.place)


#: The row of each class of a value in `_given`: an rvalue, or the callee of a call.
GIVES: Mapping[type, Callable[..., Iterable[Address]]] = {
    r.Use: _of_a_copy, r.Aggregate: _of_an_aggregate, r.Slice: _of_a_slice, r.Ref: _of_a_ref,
    r.Binary: nothing, r.Unary: nothing, r.Cast: nothing, r.Clone: nothing,
    r.Discriminant: nothing, r.Len: nothing, r.CharRange: nothing, r.CharDecode: nothing,
    st.Direct: _of_an_answer, st.Indirect: _of_an_answer, st.Builtin: _of_a_builtin,
}
