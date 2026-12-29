"""The liveness of locals over the blocks of a SLIR function (docs/design/ir.md 8.6).

A local is live at a point when a path from there reads it before a write of the whole
local. A read is a use of the local as a value (`uses`): an operand, a place that a statement
writes through a projection of the local, a drop of a part of it, the operand of a switch or
the arguments of a trap. A write of the whole local, and its storage markers, end its life.
A drop of the whole local is no read. It is a backward dataflow over `successors`.
"""
from __future__ import annotations

from typing import Callable, Iterator

from sushi_lang.semantics.method_effects import gives_an_address
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.verify_flow import successors


def live_after(function: SlirFunction, locals_: frozenset[LocalId],
               addresses: frozenset[LocalId] = frozenset()
               ) -> Callable[[BlockId, int], frozenset[LocalId]]:
    """The locals of `locals_` that a path reads after the statement `index` of a block. The
    index of the terminator is the count of the statements; -1 is the top of the block. A
    write or a drop of a whole local of `addresses` (an address local) goes through its
    address: it reads the local, and ends nothing."""
    blocks = {block.id: block for block in function.blocks}
    preds: dict[BlockId, list[BlockId]] = {ident: [] for ident in blocks}
    for block in function.blocks:
        for target in successors(block.terminator):
            preds.setdefault(target, []).append(block.id)
    live_in: dict[BlockId, frozenset[LocalId]] = {ident: frozenset() for ident in blocks}

    def at_exit(ident: BlockId) -> frozenset[LocalId]:
        return frozenset().union(*(live_in.get(target, frozenset())
                                   for target in successors(blocks[ident].terminator)))

    work = list(blocks)
    while work:
        ident = work.pop()
        block = blocks[ident]
        live = set(at_exit(ident))
        for node in reversed([*block.statements, block.terminator]):
            _step(node, live, locals_, addresses)
        found = frozenset(live)
        if found != live_in[ident]:
            live_in[ident] = found
            work.extend(preds.get(ident, ()))

    after: dict[BlockId, list[frozenset[LocalId]]] = {}

    def of_block(ident: BlockId) -> list[frozenset[LocalId]]:
        """The live set after each node of the block, and before the first one at the end
        (index -1): one backward walk for each block."""
        block = blocks[ident]
        nodes = [*block.statements, block.terminator]
        live = set(at_exit(ident))
        found = [frozenset(live)]
        for node in reversed(nodes):
            _step(node, live, locals_, addresses)
            found.append(frozenset(live))
        found.reverse()
        return [*found[1:], found[0]]

    def answer(ident: BlockId, index: int) -> frozenset[LocalId]:
        if ident not in after:
            after[ident] = of_block(ident)
        return after[ident][index]

    return answer


def _step(node: st.SlirStatement | tm.SlirTerminator, live: set[LocalId],
          locals_: frozenset[LocalId], addresses: frozenset[LocalId] = frozenset()) -> None:
    """The locals live before `node`, from those live after it."""
    through = written_through_address(node, addresses)
    killed = killed_by(node)
    if killed is not None and killed != through:
        live.discard(killed)
    live.update(local for local in uses(node) if local in locals_)
    if through is not None and through in locals_:
        live.add(through)


def written_through_address(node: st.SlirStatement | tm.SlirTerminator,
                            addresses: frozenset[LocalId]) -> LocalId | None:
    """The address local of `addresses` that `node` writes or drops as a whole, through its
    address. The statement that gives the local its address (a `Ref`, a call that answers
    an address) writes the local itself."""
    if isinstance(node, (st.Drop, st.DropIfSet)):
        place = node.place
    elif isinstance(node, st.Assign) and not isinstance(node.rvalue, r.Ref):
        place = node.place
    elif isinstance(node, st.Call) and not (
            isinstance(node.callee, st.Builtin) and isinstance(node.callee.method, BuiltinMethod)
            and gives_an_address(node.callee.method)):
        place = node.dest
    else:
        return None
    return place.id if isinstance(place, p.Local) and place.id in addresses else None


def killed_by(node: st.SlirStatement | tm.SlirTerminator) -> LocalId | None:
    """The local whose value `node` ends: a write of the whole local, or a storage marker."""
    if isinstance(node, (st.StorageLive, st.StorageDead)):
        return node.local
    if isinstance(node, st.Assign) and isinstance(node.place, p.Local):
        return node.place.id
    if isinstance(node, st.Call) and isinstance(node.dest, p.Local):
        return node.dest.id
    return None


def uses(node: st.SlirStatement | tm.SlirTerminator) -> Iterator[LocalId]:
    """The locals that `node` reads as a value: each operand, the base of a place that it
    writes or drops in part, the operand of a switch and the arguments of a trap."""
    parts: list[p.Operand | p.Place] = []
    if isinstance(node, (st.Assign, st.Call)):
        parts += st.operands_of(node)
        written = node.place if isinstance(node, st.Assign) else node.dest
        if not isinstance(written, p.Local) and not (
                isinstance(node, st.Assign) and isinstance(node.rvalue, r.Ref)):
            parts.append(written)
    elif isinstance(node, (st.Drop, st.DropIfSet)) and not isinstance(node.place, p.Local):
        parts.append(node.place)
    elif isinstance(node, tm.SwitchInt):
        parts.append(node.operand)
    elif isinstance(node, tm.Trap):
        parts += list(node.args)
    for part in parts:
        place = part.place if isinstance(part, (p.Copy, p.Move)) else part
        if isinstance(place, (p.Local, p.Global, p.Static, p.Field, p.Index, p.Downcast,
                              p.Deref)):
            yield from p.locals_read(place)
