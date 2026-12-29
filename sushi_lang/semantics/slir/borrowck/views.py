"""The check of a view on SLIR: line 3 of the borrow rule (docs/design/ir.md 8.6).

A `BeginBorrow` names a view and its loans: each place that the value of the view reads. A
statement that touches a place that overlaps a loan of a view (`touches.py`), while a later
read of the view can come (`liveness.py`), is a fault: the read gets storage that the change
wrote, moved or freed. A view has ONE fault, at the first change that reaches it (in the
order of the blocks), with each read of the view that the change reaches: a later change
of the same view is not reported again. Each view is exact to its part (a sibling field is no overlap), and
two elements of one array overlap: two indexes can name one slot. A write of a plain part
under a loan frees and moves nothing, so the view stays (a plain element of an array).

A statement that writes the whole view gives it a new value, so a change there reaches no
old read. A write through an address local is no change of the region of that local.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from sushi_lang.internals.report import Span
from sushi_lang.semantics.method_effects import answers_address
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.liveness import killed_by, live_after, uses
from sushi_lang.semantics.slir.borrowck.touches import Touch, touches
from sushi_lang.semantics.slir.function import SlirBlock, SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.verify_flow import overlaps, successors

#: The code of a change of an owner while a view of it is live.
CHANGED_WHILE_VIEWED = "CE2412"

#: The place of a `BeginBorrow`: its block, and its index in the block.
_At = tuple[int, int]
_Begun = dict[LocalId, frozenset[_At]]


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
    begins: dict[_At, st.BeginBorrow] = {
        (block.id.index, at): stmt for block in function.blocks
        for at, stmt in enumerate(block.statements) if isinstance(stmt, st.BeginBorrow)}
    if not begins:
        return []
    views = frozenset(begin.view for begin in begins.values())
    addresses = address_places(function)
    live = live_after(function, views)
    blocks = {block.id: block for block in function.blocks}
    at_top = _begun_at_top(function)
    faults: list[Fault] = []
    seen: set[LocalId] = set()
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
                            or view in _written_through(node, addresses):
                        continue
                    hit = _first_hit(changes, [begins[at] for at in sorted(regions)])
                    if hit is None or view in seen:
                        continue
                    seen.add(view)
                    faults.append(Fault(CHANGED_WHILE_VIEWED, hit[0], view, hit[1].span,
                                        _reads_after(blocks, block.id, index, view)))
            _apply(node, begun, (block.id.index, index))
    return faults


def address_places(function: SlirFunction) -> dict[LocalId, tuple[p.Place, ...]]:
    """The places of the `Ref`s of each address local, and the container of the slot of each
    local that an `address_of` row answers (ir.md 8.6)."""
    found: dict[LocalId, tuple[p.Place, ...]] = {}
    for block in function.blocks:
        for stmt in block.statements:
            place: Optional[p.Place] = None
            if (isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Ref)
                    and isinstance(stmt.place, p.Local)):
                local, place = stmt.place.id, stmt.rvalue.place
            elif (isinstance(stmt, st.Call) and isinstance(stmt.dest, p.Local)
                    and isinstance(stmt.callee, st.Builtin)
                    and isinstance(stmt.callee.method, BuiltinMethod)
                    and answers_address(stmt.callee.method) and stmt.args
                    and isinstance(stmt.args[0][0], p.Copy)):
                local, place = stmt.dest.id, stmt.args[0][0].place
            if place is not None:
                found[local] = tuple(dict.fromkeys((*found.get(local, ()), place)))
    return found


def _key(span: Span) -> tuple[int, int, int, int]:
    return (span.line, span.col, span.end_line, span.end_col)


def _first_hit(changes: list[Touch], regions: list[st.BeginBorrow]
               ) -> Optional[tuple[Touch, st.BeginBorrow]]:
    for change in changes:
        for region in regions:
            if any(_reaches(change, loan) for loan in region.loans):
                return change, region
    return None


def _reaches(change: Touch, loan: p.Place) -> bool:
    """Whether `change` reaches the storage that `loan` names. A write that frees nothing
    and moves nothing, of a part under the loan (a plain element or field), keeps the
    storage of the view: the view reads the new value."""
    if not same_storage(change.place, loan):
        return False
    return change.frees or change.is_move or not _under(_blind(change.place), _blind(loan))


def _under(place: p.Place, loan: p.Place) -> bool:
    """Whether `place` is a projection of `loan`, and not `loan` itself."""
    return place != loan and overlaps(place, loan) and not overlaps_within(loan, place)


def overlaps_within(outer: p.Place, place: p.Place) -> bool:
    """Whether `outer` is `place` or a projection of it."""
    while True:
        if outer == place:
            return True
        if not isinstance(outer, (p.Field, p.Index, p.Downcast, p.Deref)):
            return False
        outer = outer.base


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


def _written_through(node: st.SlirStatement | tm.SlirTerminator,
                     addresses: dict[LocalId, tuple[p.Place, ...]]) -> set[LocalId]:
    """The root local of each place that `node` writes or changes, and each address local
    that it writes through (the chain of a reference of a reference): a write through an
    address local is no change of the region of that local."""
    places: list[p.Place] = []
    if isinstance(node, st.Assign):
        places.append(node.place)
    elif isinstance(node, st.Call):
        places.append(node.dest)
        places += [operand.place for operand, _ in node.args if isinstance(operand, p.Copy)]
    elif isinstance(node, (st.Drop, st.DropIfSet)):
        places.append(node.place)
    found: set[LocalId] = set()
    work = list(places)
    while work:
        root = p.root_of(work.pop())
        if isinstance(root, p.Local) and root.id not in found:
            found.add(root.id)
            work.extend(addresses.get(root.id, ()))
    return found


def _apply(node: st.SlirStatement | tm.SlirTerminator, begun: _Begun, at: _At) -> None:
    if isinstance(node, st.BeginBorrow):
        begun[node.view] = frozenset({at})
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
        for index, node in enumerate(block.statements):
            _apply(node, begun, (block.id.index, index))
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
