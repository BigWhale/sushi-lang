"""What a SLIR statement touches: each place that it writes, moves or frees (docs/design/ir.md
8.6). It is the one rule of a change of an owner on SLIR.

Four kinds are direct: a write of a place, a move out of a place, a drop, and an argument
that the callee can write (`Inout`). Two need a fact: a write through an address local
touches the place of each of its `Ref`s, and a call touches each unit `var` that its body
can change (`passes/var_changes.py`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, Mapping, Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.method_effects import gives_an_address
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.slir.rows import nothing, row_of


@dataclass(frozen=True, slots=True)
class Touch:
    """A change of `place` at `span`: the span of the operand of a move where lowering knows
    it, else the span of the statement. `frees` says that the change can free storage under
    the place (a drop, an `Inout` argument, a call that changes a `var`), and `is_move` that
    it moves the value out. `origin` is the source form, for the text of a diagnostic."""
    place: p.Place
    frees: bool
    is_move: bool
    span: Span
    origin: Optional[st.ChangeOrigin]


Addresses: TypeAlias = Mapping[LocalId, tuple[p.Place, ...]]
VarChanges: TypeAlias = Callable[[st.SlirStatement], tuple[tuple[p.Place, bool], ...]]


def touches(node: st.SlirStatement | tm.SlirTerminator, *, addresses: Addresses,
            var_changes: VarChanges) -> Iterator[Touch]:
    """Each place that `node` changes. A place under the `Deref` of an address local is also
    the same part of each place that its `Ref`s name."""
    yield from row_of(TOUCHES, node, "touches")(node, addresses, var_changes)


def _of_drop(node: st.Drop | st.DropIfSet, addresses: Addresses,
             var_changes: VarChanges) -> Iterator[Touch]:
    yield from _each(node.place, True, False, node.span, node.origin, addresses)
    yield from _of_vars(node, st.ChangeOrigin.VAR_BY_DROP, var_changes)


def _of_write(node: st.Assign | st.Call, addresses: Addresses,
              var_changes: VarChanges) -> Iterator[Touch]:
    yield from _of_vars(node, st.ChangeOrigin.VAR_BY_CALL, var_changes)
    origin = node.origin
    for part in st.operands_of(node):
        if isinstance(part, p.Move):
            yield from _each(part.place, False, True, part.span or node.span, origin, addresses)
    written = node.place if isinstance(node, st.Assign) else node.dest
    if makes_an_address(node):
        yield Touch(written, False, False, node.span, origin)
    else:
        yield from _each(written, False, False, node.span, origin, addresses)


def _of_call(node: st.Call, addresses: Addresses, var_changes: VarChanges) -> Iterator[Touch]:
    yield from _of_write(node, addresses, var_changes)
    for operand, convention in node.args:
        if isinstance(operand, p.Copy) and convention is Convention.INOUT:
            yield from _each(operand.place, True, False, node.span, node.origin, addresses)


def _of_vars(node: st.SlirStatement, by: st.ChangeOrigin,
             var_changes: VarChanges) -> Iterator[Touch]:
    for place, frees in var_changes(node):
        yield Touch(place, frees, False, node.span, by)


#: The row of each class in `touches`.
TOUCHES: Mapping[type, Callable[..., Iterable[Touch]]] = {
    st.Assign: _of_write, st.Call: _of_call, st.Drop: _of_drop, st.DropIfSet: _of_drop,
    st.BeginBorrow: nothing, st.StorageLive: nothing, st.StorageDead: nothing,
    tm.Goto: nothing, tm.SwitchInt: nothing, tm.Choice: nothing, tm.Return: nothing, tm.Trap: nothing,
    tm.Unreachable: nothing,
}


def _each(place: p.Place, frees: bool, is_move: bool, span: Span,
          origin: Optional[st.ChangeOrigin],
          addresses: Mapping[LocalId, tuple[p.Place, ...]]) -> Iterator[Touch]:
    yield Touch(place, frees, is_move, span, origin)
    for target in through(place, addresses):
        yield Touch(target, frees, is_move, span, origin)


def makes_an_address(node: st.Assign | st.Call) -> bool:
    """Whether `node` writes an address local with its address (a `Ref`, or the call of an
    `address_of` row): that is no write through it."""
    if isinstance(node, st.Assign):
        return isinstance(node.rvalue, r.Ref)
    return (isinstance(node.callee, st.Builtin) and isinstance(node.callee.method, BuiltinMethod)
            and gives_an_address(node.callee.method))


def places_of(defs: Iterable[tuple[LocalId, p.Place]]) -> dict[LocalId, tuple[p.Place, ...]]:
    """The places of each address local, on every path: the values of `address_defs`."""
    found: dict[LocalId, tuple[p.Place, ...]] = {}
    for local, place in defs:
        found[local] = tuple(dict.fromkeys((*found.get(local, ()), place)))
    return found


def address_defs(function: SlirFunction) -> dict[tuple[int, int], tuple[LocalId, p.Place]]:
    """Each statement that gives an address local its address, with the local and the place:
    the place of a `Ref`, or any slot of the container of an `address_of` row."""
    found: dict[tuple[int, int], tuple[LocalId, p.Place]] = {}
    for block in function.blocks:
        for at, stmt in enumerate(block.statements):
            if (isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Ref)
                    and isinstance(stmt.place, p.Local)):
                found[(block.id.index, at)] = (stmt.place.id, stmt.rvalue.place)
            elif (isinstance(stmt, st.Call) and isinstance(stmt.dest, p.Local)
                    and isinstance(stmt.callee, st.Builtin)
                    and isinstance(stmt.callee.method, BuiltinMethod)
                    and gives_an_address(stmt.callee.method) and stmt.args
                    and isinstance(stmt.args[0][0], p.Copy)):
                found[(block.id.index, at)] = (
                    stmt.dest.id, p.Index(stmt.args[0][0].place, p.ANY_SLOT))
    return found


def through(place: p.Place, addresses: Mapping[LocalId, tuple[p.Place, ...]],
            seen: frozenset[LocalId] = frozenset()) -> list[p.Place]:
    """The places that `place` names through an address local (its `Deref`, or the local
    itself as an `Inout` argument or the place of a write, which the backend reads as its
    address): the place of
    each `Ref` of the local (or the container of the slot that a call answers the address
    of), with the steps of `place` after the `Deref`. An address in a part of the local (the
    payload of a `Maybe` of an address) names any part of its place. An address local whose
    place is under another address local is read through that one too. The address locals
    already read (`seen`) are the one bound of the walk: a cycle ends there."""
    steps: list[p.Field | p.Index | p.Downcast] = []
    while isinstance(place, (p.Field, p.Index, p.Downcast)):
        steps.append(place)
        place = place.base
    if isinstance(place, p.Local) and place.id in addresses:
        place = p.Deref(place)
    if not isinstance(place, p.Deref):
        return []
    root = p.root_of(place.base)
    if not isinstance(root, p.Local) or root.id in seen:
        return []
    found = []
    for target in addresses.get(root.id, ()):
        if place.base == root:
            for step in reversed(steps):
                target = _rebase(step, target)
        found.append(target)
        found += through(target, addresses, seen | {root.id})
    return found


def _rebase(step: p.Field | p.Index | p.Downcast, base: p.Place) -> p.Place:
    if isinstance(step, p.Capture):
        return p.Capture(base, step.index)
    if isinstance(step, p.Field):
        return p.Field(base, step.index)
    if isinstance(step, p.Index):
        return p.Index(base, step.index)
    return p.Downcast(base, step.variant)
