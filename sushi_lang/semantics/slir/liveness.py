"""The liveness of locals over the blocks of a SLIR function (docs/design/ir.md 8.6).

A local is live at a point when a path from there reads it before a write of the whole
local. A write of the whole local, and its storage markers, end its life. It is a backward
dataflow over `successors`, and the caller says what a read is. For the check of a view a
read is a use of the local as a value (`uses`): an operand, a place that a statement writes
through a projection of the local, a drop of a part of it, the operand of a switch or the
arguments of a trap; a drop of the whole local is no read. The verifier counts each local
that a statement names (`verify_flow._named`).
"""
from __future__ import annotations

from typing import Callable, Iterable, Iterator, Mapping, Optional, TypeAlias

from sushi_lang.semantics.method_effects import gives_an_address
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.rows import none, nothing, row_of
from sushi_lang.semantics.slir.terminators import successors

Node: TypeAlias = st.SlirStatement | tm.SlirTerminator


def uses(node: Node) -> Iterator[LocalId]:
    """The locals that `node` reads as a value: each operand, the base of a place that it
    writes or drops in part, the operand of a switch and the arguments of a trap."""
    for part in row_of(USES, node, "uses")(node):
        place = part.place if isinstance(part, (p.Copy, p.Move)) else part
        if isinstance(place, (p.Local, p.Global, p.Static, p.Field, p.Index, p.Downcast,
                              p.Deref)):
            yield from p.locals_read(place)


Reads: TypeAlias = Callable[[Node], Iterable[LocalId]]


def live_after(function: SlirFunction, locals_: frozenset[LocalId],
               addresses: frozenset[LocalId] = frozenset(), reads: Reads = uses
               ) -> Callable[[BlockId, int], frozenset[LocalId]]:
    """The locals of `locals_` that a path reads after the statement `index` of a block. The
    index of the terminator is the count of the statements; -1 is the top of the block. A
    write or a drop of a whole local of `addresses` (an address local) goes through its
    address: it reads the local, and ends nothing. `reads` gives the locals that count as
    read at a node."""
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
            _step(node, live, locals_, addresses, reads)
        found = frozenset(live)
        if found != live_in[ident]:
            live_in[ident] = found
            work.extend(preds.get(ident, ()))

    after: dict[BlockId, list[frozenset[LocalId]]] = {}

    def of_block(ident: BlockId) -> list[frozenset[LocalId]]:
        """The live set after each node of the block: one backward walk for each block."""
        block = blocks[ident]
        live = set(at_exit(ident))
        found = []
        for node in reversed([*block.statements, block.terminator]):
            found.append(frozenset(live))
            _step(node, live, locals_, addresses, reads)
        return found[::-1]

    def answer(ident: BlockId, index: int) -> frozenset[LocalId]:
        if index == -1:
            return live_in[ident]
        if ident not in after:
            after[ident] = of_block(ident)
        return after[ident][index]

    return answer


def _step(node: Node, live: set[LocalId], locals_: frozenset[LocalId],
          addresses: frozenset[LocalId], reads: Reads) -> None:
    """The locals live before `node`, from those live after it."""
    through = written_through_address(node, addresses)
    killed = killed_by(node)
    if killed is not None and killed != through:
        live.discard(killed)
    live.update(local for local in reads(node) if local in locals_)
    if through is not None and through in locals_:
        live.add(through)


def written_through_address(node: Node, addresses: frozenset[LocalId]) -> LocalId | None:
    """The address local of `addresses` that `node` writes or drops as a whole, through its
    address. The statement that gives the local its address (a `Ref`, a call that answers
    an address) writes the local itself."""
    place = row_of(WRITES_THROUGH, node, "written_through_address")(node)
    return place.id if isinstance(place, p.Local) and place.id in addresses else None


def _place(node: st.Assign | st.Drop | st.DropIfSet) -> p.Place:
    return node.place


def _assigned(node: st.Assign) -> Optional[p.Place]:
    return None if isinstance(node.rvalue, r.Ref) else node.place


def _answered(node: st.Call) -> Optional[p.Place]:
    address = (isinstance(node.callee, st.Builtin)
               and isinstance(node.callee.method, BuiltinMethod)
               and gives_an_address(node.callee.method))
    return None if address else node.dest


#: The row of each class in `written_through_address`: the place that it writes or drops.
WRITES_THROUGH: Mapping[type, Callable[..., Optional[p.Place]]] = {
    st.Assign: _assigned, st.Call: _answered, st.Drop: _place, st.DropIfSet: _place,
    st.BeginBorrow: none, st.StorageLive: none, st.StorageDead: none,
    tm.Goto: none, tm.SwitchInt: none, tm.Choice: none, tm.Return: none, tm.Trap: none,
    tm.Unreachable: none,
}


def killed_by(node: Node) -> LocalId | None:
    """The local whose value `node` ends: a write of the whole local, or a storage marker."""
    return row_of(KILLS, node, "killed_by")(node)


def _whole(place: p.Place) -> Optional[LocalId]:
    return place.id if isinstance(place, p.Local) else None


#: The row of each class in `killed_by`.
KILLS: Mapping[type, Callable[..., Optional[LocalId]]] = {
    st.Assign: lambda node: _whole(node.place), st.Call: lambda node: _whole(node.dest),
    st.Drop: none, st.DropIfSet: none, st.BeginBorrow: none,
    st.StorageLive: lambda node: node.local, st.StorageDead: lambda node: node.local,
    tm.Goto: none, tm.SwitchInt: none, tm.Choice: none, tm.Return: none, tm.Trap: none,
    tm.Unreachable: none,
}


_Parts = tuple[p.Operand | p.Place, ...]


def _in_part(place: p.Place) -> _Parts:
    """`place`, when it is a part: a write or a drop of it reads its base."""
    return () if isinstance(place, p.Local) else (place,)


def _assign_parts(node: st.Assign) -> _Parts:
    written = () if isinstance(node.rvalue, r.Ref) else _in_part(node.place)
    return (*st.operands_of(node), *written)


#: The row of each class in `uses`: the operands and the places that it reads.
USES: Mapping[type, Callable[..., Iterable[p.Operand | p.Place]]] = {
    st.Assign: _assign_parts,
    st.Call: lambda node: (*st.operands_of(node), *_in_part(node.dest)),
    st.Drop: lambda node: _in_part(node.place), st.DropIfSet: lambda node: _in_part(node.place),
    st.BeginBorrow: nothing, st.StorageLive: nothing, st.StorageDead: nothing,
    tm.SwitchInt: lambda node: (node.operand,), tm.Trap: lambda node: node.args,
    tm.Goto: nothing, tm.Choice: nothing, tm.Return: nothing, tm.Unreachable: nothing,
}
