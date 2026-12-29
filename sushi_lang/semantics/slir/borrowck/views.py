"""The check of a view on SLIR: line 3 of the borrow rule (docs/design/ir.md 8.6).

A `BeginBorrow` names a view and its loans: each place that the value of the view reads. A
statement that touches a place that overlaps a loan of a view (`touches.py`), while a later
read of the view can come (`liveness.py`), is a fault: the read gets storage that the change
wrote, moved or freed. One change and one view give ONE fault, with each read of the view
that the change reaches. Each view is exact to its part (a sibling field is no overlap), and
two elements of one array overlap: two indexes can name one slot.

A statement that writes the whole view gives it a new value, so a change there reaches no
old read. A write through an address local is no change of the region of that local.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from sushi_lang.internals.report import Span
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.liveness import killed_by, live_after, uses
from sushi_lang.semantics.slir.borrowck.touches import Touch, touches
from sushi_lang.semantics.slir.function import SlirBlock, SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, BorrowId, LocalId
from sushi_lang.semantics.slir.verify_flow import overlaps, successors

#: The code of a change of an owner while a view of it is live.
CHANGED_WHILE_VIEWED = "CE2412"

_Begun = dict[LocalId, frozenset[BorrowId]]


@dataclass(frozen=True, slots=True)
class Fault:
    """The change `change` touches a loan of `view`, which the `BeginBorrow` at `loan_span`
    began, and each span of `reads` reads the view after the change."""
    code: str
    change: Touch
    view: LocalId
    loan_span: Span
    reads: tuple[Span, ...]


def check_views(function: SlirFunction, *,
                var_changes: Callable[[st.Call], tuple[str, ...]]) -> list[Fault]:
    """Each fault of `function`, in the order of its blocks and statements."""
    begins: dict[BorrowId, list[st.BeginBorrow]] = {}
    for block in function.blocks:
        for stmt in block.statements:
            if isinstance(stmt, st.BeginBorrow):
                begins.setdefault(stmt.id, []).append(stmt)
    if not begins:
        return []
    views = frozenset(begin.view for each in begins.values() for begin in each)
    addresses = address_places(function)
    live = live_after(function, views)
    blocks = {block.id: block for block in function.blocks}
    at_top = _begun_at_top(function)
    faults: list[Fault] = []
    seen: set[tuple[LocalId, tuple[int, int, int, int]]] = set()
    for block in function.blocks:
        begun = dict(at_top.get(block.id, {}))
        if block.id not in at_top:
            continue
        nodes = [*block.statements, block.terminator]
        for index, node in enumerate(nodes):
            if begun:
                changes = list(touches(node, addresses=addresses, var_changes=var_changes))
                live_here = live(block.id, index) if changes else frozenset()
                for view, regions in begun.items():
                    if view not in live_here or killed_by(node) == view \
                            or view in _written_through(node):
                        continue
                    hit = _first_hit(changes, [begin for ident in sorted(regions)
                                               for begin in begins[ident]])
                    if hit is None or (view, _key(hit[0].span)) in seen:
                        continue
                    seen.add((view, _key(hit[0].span)))
                    faults.append(Fault(CHANGED_WHILE_VIEWED, hit[0], view, hit[1].span,
                                        _reads_after(blocks, block.id, index, view)))
            _apply(node, begun)
    return faults


def address_places(function: SlirFunction) -> dict[LocalId, tuple[p.Place, ...]]:
    """The places of the `Ref`s of each address local."""
    found: dict[LocalId, tuple[p.Place, ...]] = {}
    for block in function.blocks:
        for stmt in block.statements:
            if (isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Ref)
                    and isinstance(stmt.place, p.Local)):
                found[stmt.place.id] = tuple(dict.fromkeys(
                    (*found.get(stmt.place.id, ()), stmt.rvalue.place)))
    return found


def _key(span: Span) -> tuple[int, int, int, int]:
    return (span.line, span.col, span.end_line, span.end_col)


def _first_hit(changes: list[Touch], regions: list[st.BeginBorrow]
               ) -> Optional[tuple[Touch, st.BeginBorrow]]:
    for change in changes:
        for region in regions:
            if any(same_storage(change.place, loan) for loan in region.loans):
                return change, region
    return None


def same_storage(one: p.Place, other: p.Place) -> bool:
    """Whether `one` and `other` share storage (`verify_flow.overlaps`), with each index read
    as any slot, and a `var` known by its symbol."""
    return overlaps(_blind(one), _blind(other))


_ANY_SLOT = p.Const(None)  # type: ignore[arg-type]


def _blind(place: p.Place) -> p.Place:
    if isinstance(place, p.Global):
        return p.Global(place.symbol, None)  # type: ignore[arg-type]
    if isinstance(place, p.Capture):
        return p.Capture(_blind(place.base), place.index)
    if isinstance(place, p.Field):
        return p.Field(_blind(place.base), place.index)
    if isinstance(place, p.Index):
        return p.Index(_blind(place.base), _ANY_SLOT)
    if isinstance(place, p.Downcast):
        return p.Downcast(_blind(place.base), place.variant)
    if isinstance(place, p.Deref):
        return p.Deref(_blind(place.base))
    return place


def _written_through(node: st.SlirStatement | tm.SlirTerminator) -> set[LocalId]:
    """The address locals through whose `Deref` `node` writes or changes a place."""
    places: list[p.Place] = []
    if isinstance(node, st.Assign):
        places.append(node.place)
    elif isinstance(node, st.Call):
        places.append(node.dest)
        places += [operand.place for operand, _ in node.args if isinstance(operand, p.Copy)]
    elif isinstance(node, (st.Drop, st.DropIfSet)):
        places.append(node.place)
    found = set()
    for place in places:
        while isinstance(place, (p.Field, p.Index, p.Downcast, p.Deref)):
            if isinstance(place, p.Deref) and isinstance(place.base, p.Local):
                found.add(place.base.id)
            place = place.base
    return found


def _apply(node: st.SlirStatement | tm.SlirTerminator, begun: _Begun) -> None:
    if isinstance(node, st.BeginBorrow):
        begun[node.view] = frozenset({node.id})
    elif isinstance(node, (st.StorageLive, st.StorageDead)):
        begun.pop(node.local, None)


def _begun_at_top(function: SlirFunction) -> dict[BlockId, _Begun]:
    """The regions that each path into a block began and did not end, for each view (the
    meet is the union)."""
    blocks = {block.id: block for block in function.blocks}
    at_top: dict[BlockId, _Begun] = {function.entry: {}}
    work = [function.entry]
    while work:
        block = blocks[work.pop()]
        begun = dict(at_top[block.id])
        for node in block.statements:
            _apply(node, begun)
        for target in successors(block.terminator):
            known = at_top.get(target)
            met = dict(begun) if known is None else {
                view: known.get(view, frozenset()) | begun.get(view, frozenset())
                for view in known.keys() | begun.keys()}
            if met != known:
                at_top[target] = met
                work.append(target)
    return at_top


def _reads_after(blocks: dict[BlockId, SlirBlock], start: BlockId, index: int,
                 view: LocalId) -> tuple[Span, ...]:
    """The span of each read of `view` that a path from after the node `index` of the block
    `start` reaches before a new value of the view."""
    found: list[Span] = []
    seen: set[BlockId] = set()
    work: list[tuple[BlockId, int]] = [(start, index + 1)]
    while work:
        ident, at = work.pop()
        block = blocks[ident]
        nodes = [*block.statements, block.terminator]
        ended = False
        for node in nodes[at:]:
            if view in uses(node) and node.span not in found:
                found.append(node.span)
            if killed_by(node) == view:
                ended = True
                break
        if ended:
            continue
        for target in successors(block.terminator):
            if target not in seen:
                seen.add(target)
                work.append((target, 0))
    return tuple(sorted(found, key=_key))
