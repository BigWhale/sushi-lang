"""The view-local rules and the address-local rules of the SLIR verifier (docs/design/ir.md
8.6, 8.13).

A view local (8.2) is written by a `Copy` or a `Slice` of a place, or by a call whose answer
is a view. The `_0` of a function with a `peek` return is a view local too. A view local owns
nothing (rule `VIEW`): it is never the place of a `Drop` or a `DropIfSet` and never `Move`d,
at its root or at a projection of it, and no `Owned` argument takes an owning part of it: a
`Copy` of a plain part takes nothing. One `Ref` writes an address local on each path (8.2),
and it is never dropped as a whole and never moved. The `Ref` comes before each use of the address local on every path (a
dataflow: a block knows the address locals that each path into it wrote). An address local
is the place of a `Drop` as a whole only at a rebind through it: the next statement of its
block writes the local (8.10, rules 6 and 8). No statement reads a view through a slice or a
reference of a local whose storage ended on a path (rule `IN_STORAGE`, `borrowck/storage.py`).

No statement ends a region. Where a region ends, a change of an owner in it, and a write of
a view local, are the check of a view (`borrowck/`), which runs before the verifier and
reports to the user.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Iterable, Iterator, Mapping, NoReturn, Optional, Sequence

from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.liveness import uses
from sushi_lang.semantics.slir.borrowck.storage import ended_reads
from sushi_lang.semantics.slir.function import SlirFunction, address_locals
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.printer import show
from sushi_lang.semantics.slir.rows import nothing, row_of
from sushi_lang.semantics.slir.terminators import successors
from sushi_lang.semantics.slir.verify_rules import ADDRESS_LOCAL, IN_STORAGE, VIEW

if TYPE_CHECKING:
    from typing import TypeAlias

    from sushi_lang.semantics.slir.verify import Check

    Fail: TypeAlias = Callable[[str, str, Optional[Span]], NoReturn]


def check_regions(check: Check, function: SlirFunction) -> None:
    """CE0158 at the first view-local rule or address-local rule that `function` breaks."""
    fail = check.fail
    views = {local.id for local in function.locals if local.view}
    if views:
        _view_locals(check, function, views)
    for node, view, storage in ended_reads(function):
        fail(IN_STORAGE, f"reads _{view.index}, an address in the storage of _{storage.index}, "
                         f"after the end of that storage", _span(node))
    addresses = address_locals(function)
    if addresses:
        _address_locals(function, addresses, fail)
        _written_before_use(function, addresses, fail)
        _one_ref_on_each_path(function, addresses, fail)


def _written_before_use(function: SlirFunction, addresses: frozenset[LocalId],
                        fail: Fail) -> None:
    """The `Ref` of each address local comes before each use of it, on every path: a block
    knows the address locals that each path into it wrote (the meet is the intersection)."""
    blocks = {block.id: block for block in function.blocks}
    at_top: dict[BlockId, frozenset[LocalId]] = {function.entry: frozenset()}
    work = [function.entry]
    while work:
        block = blocks[work.pop()]
        written = set(at_top[block.id])
        for stmt in [*block.statements, block.terminator]:
            for local in _uses(stmt):
                if local in addresses and local not in written:
                    fail(ADDRESS_LOCAL, f"_{local.index} is used before its Ref on a path",
                         _span(stmt))
            if isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Ref) \
                    and isinstance(stmt.place, p.Local):
                written.add(stmt.place.id)
        for target in successors(block.terminator):
            known = at_top.get(target)
            meet = frozenset(written) if known is None else known & written
            if meet != known:
                at_top[target] = meet
                work.append(target)


def _one_ref_on_each_path(function: SlirFunction, addresses: frozenset[LocalId],
                          fail: Fail) -> None:
    """ONE `Ref` writes an address local on each path: a block knows the statements that each
    path into it wrote each local with (the meet is the union), and the storage markers of the
    local forget them. Two paths that each wrote the local one time can meet (the binders of
    an alternative, ir.md 8.9), and a later round of a loop writes it again with the same
    statement."""
    blocks = {block.id: block for block in function.blocks}
    at_top: dict[BlockId, dict[LocalId, frozenset[tuple[int, int]]]] = {function.entry: {}}
    work = [function.entry]
    while work:
        block = blocks[work.pop()]
        writers = dict(at_top[block.id])
        for at, stmt in enumerate(block.statements):
            if isinstance(stmt, (st.StorageLive, st.StorageDead)):
                writers.pop(stmt.local, None)
                continue
            target = _written(stmt)
            if target is None or not (target.id in addresses and isinstance(stmt, st.Assign)
                                      and isinstance(stmt.rvalue, r.Ref)):
                continue
            here = (block.id.index, at)
            if writers.get(target.id, frozenset()) - {here}:
                fail(ADDRESS_LOCAL, f"{show(target)} is written by a Ref two times on a path",
                     stmt.span)
            writers[target.id] = frozenset({here})
        for target_id in successors(block.terminator):
            known = at_top.get(target_id)
            meet = writers if known is None else {
                local: known.get(local, frozenset()) | writers.get(local, frozenset())
                for local in known.keys() | writers.keys()}
            if meet != known:
                at_top[target_id] = meet
                work.append(target_id)


def _uses(node: st.SlirStatement | tm.SlirTerminator) -> Iterator[LocalId]:
    """The locals that `node` reads or writes as a value. The write of a `Ref` and the
    storage and region markers are no use."""
    yield from uses(node)
    for place in row_of(USED, node, "uses of an address local")(node):
        yield from p.locals_read(place)


#: The row of each class in `_uses`: the place that it writes or drops as a value.
USED: Mapping[type, Callable[..., Iterable[p.Place]]] = {
    st.Assign: lambda node: () if isinstance(node.rvalue, r.Ref) else (node.place,),
    st.Call: lambda node: (node.dest,),
    st.Drop: lambda node: (node.place,), st.DropIfSet: lambda node: (node.place,),
    st.BeginBorrow: nothing, st.StorageLive: nothing, st.StorageDead: nothing,
    tm.Goto: nothing, tm.SwitchInt: nothing, tm.Choice: nothing, tm.Return: nothing,
    tm.Trap: nothing, tm.Unreachable: nothing,
}


def _span(node: st.SlirStatement | tm.SlirTerminator) -> Optional[Span]:
    return getattr(node, "span", None)


def _copied(value: r.Rvalue, slot: bool) -> bool:
    """A view local is written by a `Copy` or a `Slice`; the `_0` of a `peek` return also by
    an aggregate (ir.md 8.13)."""
    if isinstance(value, r.Slice):
        return True
    if isinstance(value, r.Use):
        return isinstance(value.operand, p.Copy)
    return slot and isinstance(value, r.Aggregate)


def _view_locals(check: Check, function: SlirFunction, views: set[LocalId]) -> None:
    for block in function.blocks:
        for stmt in block.statements:
            target = _written(stmt)
            if target is not None and target.id in views:
                if isinstance(stmt, st.Assign) and not _copied(stmt.rvalue, target.id.index == 0):
                    check.fail(VIEW, f"{show(target)} is written by no copy", stmt.span)
            for place, what in _spends(check, stmt):
                local = p.root_of(place)
                if isinstance(local, p.Local) and local.id in views:
                    check.fail(VIEW, f"{what} the view {show(place)}, which owns "
                                           f"nothing", stmt.span)


def _address_locals(function: SlirFunction, addresses: frozenset[LocalId],
                    fail: Fail) -> dict[LocalId, frozenset[p.Place]]:
    """A `Ref` writes the address local itself, not a part of it (`_one_write_on_each_path`
    counts the `Ref`s on each path). The local is never moved, at its root or at a part, and
    never dropped as a whole but at a rebind through it, where the next statement writes it:
    a write of an owning part drops the old part through the address (rule 6). Answers the
    roots of the places of the `Ref`s of each address local."""
    refs: dict[LocalId, frozenset[p.Place]] = {}
    for block in function.blocks:
        for at, stmt in enumerate(block.statements):
            if isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Ref):
                if not isinstance(stmt.place, p.Local):
                    fail(ADDRESS_LOCAL, f"a Ref writes {show(stmt.place)}, which is no local",
                         stmt.span)
                refs[stmt.place.id] = refs.get(stmt.place.id, frozenset()) | {
                    p.root_of(stmt.rvalue.place)}
            following = block.statements[at + 1:at + 2]
            for place, what in _drops_and_moves(stmt):
                local = p.root_of(place)
                whole = what == "drops" and isinstance(place, p.Local) and not (
                    isinstance(stmt, st.Drop) and _writes(following, place))
                if isinstance(local, p.Local) and local.id in addresses and (
                        whole or what == "moves"):
                    fail(ADDRESS_LOCAL, f"{what} the address local {show(place)}, which owns "
                                        f"nothing", stmt.span)
    return refs


def _writes(statements: Sequence[st.SlirStatement], place: p.Local) -> bool:
    """Whether the one statement of `statements` writes `place` with no `Ref`."""
    return any(isinstance(stmt, st.Assign) and stmt.place == place
               and not isinstance(stmt.rvalue, r.Ref) for stmt in statements)


def _written(stmt: st.SlirStatement) -> Optional[p.Local]:
    place = st.written_place(stmt)
    return place if isinstance(place, p.Local) else None


def _drops_and_moves(stmt: st.SlirStatement) -> Iterator[tuple[p.Place, str]]:
    if isinstance(stmt, (st.Drop, st.DropIfSet)):
        yield stmt.place, "drops"
    yield from ((part.place, "moves") for part in st.operands_of(stmt)
                if isinstance(part, p.Move))


def _spends(check: Check, stmt: st.SlirStatement) -> Iterator[tuple[p.Place, str]]:
    """Each place whose value `stmt` takes. A `Copy` of a plain value takes nothing."""
    yield from _drops_and_moves(stmt)
    if isinstance(stmt, st.Call):
        yield from ((operand.place, "gives to an owned argument")
                    for operand, convention in stmt.args
                    if isinstance(operand, p.Copy) and convention is Convention.OWNED
                    and check.owns(operand.place, stmt.span))
