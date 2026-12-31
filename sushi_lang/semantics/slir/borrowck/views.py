"""The check of a view on SLIR: line 3 of the borrow rule (docs/design/ir.md 8.6).

A `BeginBorrow` names a view and its loans: each place that the value of the view reads. A
statement that touches a place that overlaps a loan of a view (`touches.py`), while a later
read of the view can come (`liveness.py`), is a fault: the read gets storage that the change
wrote, moved or freed. A view has ONE fault, at the first change that reaches it (in the
order of the blocks), with each read of the view that the change reaches: a later change
of the same view is not reported again, but a move of another owner of the view is (#1637). Each view is exact to its part (a sibling field is no overlap), and
two elements of one array overlap: two indexes can name one slot. A write of a plain part
under a loan frees and moves nothing, so the view stays (a plain element of an array).

A statement that writes the whole view gives it a new value, so a change there reaches no
old read. A write through an address local is no change of the region of that local. A round
of a loop that starts the storage of a view again (`storage.py`) while the view of an earlier
round is live is a change too.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Optional

from sushi_lang.internals.report import Span
from sushi_lang.semantics.method_effects import (ADDRESS_OF, EFFECT_FAMILIES, effect_of)
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.typesys import BorrowMode
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.liveness import killed_by, live_after, uses
from sushi_lang.semantics.slir.borrowck.storage import restarts
from sushi_lang.semantics.slir.borrowck.touches import (
    Touch, address_defs, places_of, through, touches)
from sushi_lang.semantics.slir.function import SlirBlock, SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.rows import nothing, row_of
from sushi_lang.semantics.slir.terminators import successors
from sushi_lang.semantics.slir.verify_flow import overlaps

#: The code of a change of an owner while a view of it is live.
CHANGED_WHILE_VIEWED = "CE2412"
#: A `poke` reference beside a live `poke` reference of the same storage, and a mix of a
#: `peek` and a `poke` reference.
TWO_WRITERS = "CE2403"
WRITER_AND_READER = "CE2407"

#: The place of a `BeginBorrow`: its block, and its index in the block.
_At = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Fault:
    """The change `change` touches a loan of `view`, which the `BeginBorrow` at `loan_span`
    began, and each span of `reads` reads the view after the change. A fault with no view
    is a call that changes a `var` that it takes by address (`_changed_while_taken`)."""
    code: str
    change: Touch
    view: Optional[LocalId]
    loan_span: Span
    reads: tuple[Span, ...]


def check_views(function: SlirFunction, *,
                var_changes: Callable[[st.SlirStatement],
                                       tuple[tuple[p.Place, bool], ...]],
                owns: Optional[Callable[[p.Place], bool]] = None
                ) -> list[Fault]:
    """Each fault of `function`, in the order of its blocks and statements. `owns` says
    whether the value of a place owns storage; with none, each place owns."""
    defs = address_defs(function)
    every_address = places_of(defs.values())
    aliases = _changed_while_taken(function, every_address, var_changes)
    begins: dict[_At, st.BeginBorrow] = {
        (block.id.index, at): stmt for block in function.blocks
        for at, stmt in enumerate(block.statements) if isinstance(stmt, st.BeginBorrow)}
    if not begins:
        return aliases
    blocks = {block.id: block for block in function.blocks}
    views = frozenset(begin.view for begin in begins.values())
    address_locals = frozenset(local for local, _ in defs.values())
    live = live_after(function, views, address_locals)
    bindings = frozenset(local for local in address_locals
                         if function.locals[local.index].name is not None)
    bound = _bound(function, bindings, begins, every_address, var_changes)
    at_top = _worlds_at_top(function, defs)
    faults: list[Fault] = []
    seen: dict[LocalId, set[p.Place]] = {}
    reported: set[LocalId] = set()
    readers = _Readers.in_function(begins, every_address)

    def can_fault(node: st.SlirStatement | tm.SlirTerminator, at: _At) -> bool:
        """Whether `node` can make a fault on some path: a reference begins, or the node
        changes a place that a view reads, and the node or a later read reads the view."""
        if isinstance(node, st.BeginBorrow):
            return node.view in address_locals
        changes = list(touches(node, addresses=every_address, var_changes=var_changes))
        viewers = readers.of(changes)
        return bool(viewers) and not viewers.isdisjoint(_used_views(
            node, live(BlockId(at[0]), at[1]), _through_the_view(node, every_address)))

    for block in function.blocks:
        if block.id not in at_top:
            continue
        paths = [_Path.of(world, begins, defs, every_address) for world in at_top[block.id]]
        nodes = [*block.statements, block.terminator]
        for index, node in enumerate(nodes):
            for path in _distinct(paths) if can_fault(node, (block.id.index, index)) else ():
                addresses = path.addresses
                changes = list(touches(node, addresses=addresses, var_changes=var_changes))
                second: list[Fault] = []
                if isinstance(node, st.BeginBorrow) and node.view in address_locals:
                    second = _second_reference(
                        node, path, address_locals, live(block.id, index),
                        (bound(block.id, index) if node.view in bindings else frozenset()),
                        seen, frozenset(reported))
                    if second:
                        reported.add(node.view)
                    faults.extend(second)
                taken = [] if second else _taken_by_a_writer(node, address_locals, addresses,
                                                             owns)
                if not changes and not taken:
                    continue
                during = _read_by_the_callee(node)
                live_here = live(block.id, index)
                written = _through_the_view(node, addresses)
                viewers = readers.of([*changes, *taken])
                for view in path.open_views(viewers & _used_views(node, live_here, written)):
                    regions = path.regions(view)
                    if view in seen and not any(change.is_move for change in changes):
                        continue
                    every = changes if view in address_locals or view == getattr(
                        node, "view", None) else [*changes, *taken]
                    mine = _without(every, [
                        place for other in sorted(reported - {view})
                        for place in _own_writes(written, other) or ()])
                    own = _own_writes(written, view)
                    if own is not None:
                        found = [change for change in _without(mine, own)
                                 if change.frees or change.is_move]
                    elif killed_by(node) == view and view not in during:
                        continue
                    elif view in live_here and killed_by(node) != view:
                        found = mine
                    elif view in during:
                        found = [change for change in mine if change.frees or change.is_move]
                    else:
                        continue
                    if not found:
                        continue
                    spine = all(begins[at].spine for at in regions)
                    if spine:
                        found = [] if _keeps_the_storage(node) else [
                            change for change in found if change.frees or change.is_move]
                    hit = _first_hit(found, [begins[at] for at in sorted(regions)], path,
                                     spine)
                    if hit is None or not _first_of_its_owner(seen, view, hit[0]):
                        continue
                    reads = _reads_after(blocks, block.id, index, view)
                    if view in during or own is not None:
                        reads = tuple(sorted([node.span, *(read for read in reads
                                                           if read != node.span)], key=_key))
                    faults.append(Fault(CHANGED_WHILE_VIEWED, hit[0], view, hit[1].span, reads))
            for path in paths:
                path.step(node, (block.id.index, index))
    return sorted([*_one_fault_each(faults), *aliases,
                   *_stored_again(function, blocks, live, frozenset(seen))],
                  key=lambda fault: _key(fault.change.span))


def _stored_again(function: SlirFunction, blocks: dict[BlockId, SlirBlock],
                  live: Callable[[BlockId, int], frozenset[LocalId]],
                  known: frozenset[LocalId]) -> list[Fault]:
    """A later round of a loop writes the hidden storage of the array that a slice reads, while
    a view of an earlier round is live (#1685): the change is the answer that it stores.
    A view of `known` has a fault already."""
    return [Fault(CHANGED_WHILE_VIEWED,
                  Touch(p.Local(again.storage), False, False, again.span,
                        st.ChangeOrigin.STORED_AGAIN), again.view, again.given,
                  _reads_after(blocks, again.block, again.index, again.view))
            for again in restarts(function)
            if again.view not in known and again.view in live(again.block, again.index)]


def _first_of_its_owner(seen: dict[LocalId, set[p.Place]], view: LocalId,
                        change: Touch) -> bool:
    """Whether `change` is the first fault of `view`, or a move of an owner of the view that
    no fault of the view named yet: each such move is a fault of its own (#1637). Record it."""
    root = p.root_of(change.place)
    known = seen.get(view)
    if known is not None and (not change.is_move or root in known):
        return False
    seen.setdefault(view, set()).add(root)
    return True


def _one_fault_each(faults: list[Fault]) -> list[Fault]:
    """`faults` with no second reference whose own statement changes the live reference: the
    change (CE2412) is the one fault there (#1640). A change through the second reference
    is no change of another view (`reported` in `check_views`): the second reference is the
    one fault there."""
    changes = [fault for fault in faults if fault.code == CHANGED_WHILE_VIEWED]
    return [fault for fault in faults if fault.code == CHANGED_WHILE_VIEWED or not any(
        change.view == fault.view and _within(change.change.span, fault.change.span)
        for change in changes)]


def _within(inner: Span, outer: Span) -> bool:
    return (outer.line, outer.col) <= (inner.line, inner.col) and (
        inner.end_line, inner.end_col) <= (outer.end_line, outer.end_col)


def _taken_by_a_writer(node: st.SlirStatement | tm.SlirTerminator,
                       address_locals: frozenset[LocalId],
                       addresses: dict[LocalId, tuple[p.Place, ...]],
                       owns: Optional[Callable[[p.Place], bool]]) -> list[Touch]:
    """The region of a `poke` reference that begins: the reference can write its place, and
    free the storage of an owning value there, so the begin is a change of the place for
    each other live view of it. A write of a plain place frees nothing (`_reaches`). A live
    reference beside it is a second reference (`_second_reference`): that is the one fault
    of the begin."""
    if (not isinstance(node, st.BeginBorrow) or node.mode is not BorrowMode.POKE
            or node.view not in address_locals):
        return []
    return [Touch(each, owns is None or owns(place), False, node.span,
                  st.ChangeOrigin.POKE_ARGUMENT)
            for place in addresses.get(node.view, ())
            for each in (place, *through(place, addresses))]


def _second_reference(node: st.BeginBorrow, path: _Path, address_locals: frozenset[LocalId],
                      live_here: frozenset[LocalId], bound: frozenset[LocalId],
                      seen: dict[LocalId, set[p.Place]],
                      refused: frozenset[LocalId]) -> list[Fault]:
    """The region of a reference that begins beside the region of a live reference of the
    same storage: CE2403 for two `poke` references, CE2407 for a `peek` and a `poke` one.
    Two `peek` references share. A new reference binding meets each live reference and each
    reference binding that is still bound (`bound`, `_bound`); a reference of a call meets
    the live ones only. A live reference is reported before a bound one. A reference that
    this check `refused` holds no borrow: one fault, one error. The storage of a loan is
    each place that it names through an address local and each view local (`_closure`). A
    reference that reaches its place through the live reference, also through a view, is
    derived from it, and is no second reference. One fault for each new reference."""
    if node.view in seen or not node.loans:
        return []
    mine = path.reach(node.loans[0])
    derived_from = {root.id for place in mine
                    if isinstance(root := p.root_of(place), p.Local)}
    for other in sorted(path.open_views(live_here | bound),
                        key=lambda each: (each not in live_here, each.index)):
        if (other == node.view or other not in address_locals or other in refused
                or other in derived_from):
            continue
        for at in sorted(path.regions(other)):
            begin = path.begins[at]
            if node.mode is not BorrowMode.POKE and begin.mode is not BorrowMode.POKE:
                continue
            theirs = path.reach(begin.loans[0]) if begin.loans else []
            if not any(same_storage(one, two) for one in mine for two in theirs):
                continue
            code = (TWO_WRITERS if node.mode is BorrowMode.POKE and begin.mode is BorrowMode.POKE
                    else WRITER_AND_READER)
            seen.setdefault(node.view, set()).add(p.root_of(node.loans[0]))
            change = Touch(node.loans[0], False, False, node.span, None)
            return [Fault(code, change, other, begin.span, ())]
    return []


def _bound(function: SlirFunction, bindings: frozenset[LocalId],
           begins: dict[_At, st.BeginBorrow], addresses: dict[LocalId, tuple[p.Place, ...]],
           var_changes: Callable[[st.SlirStatement], tuple[tuple[p.Place, bool], ...]]
           ) -> Callable[[BlockId, int], frozenset[LocalId]]:
    """The reference bindings that are still bound before the node `index` of a block.
    A reference binding (a `let` reference or a reference name of a pattern: an address local
    with a source name) is block-scoped for the rule of one exclusive borrow (borrowing.md
    3b): it is bound from its `BeginBorrow` to the end of its scope, also after its last use.
    A statement that touches a place that overlaps its loans, other than through the binding,
    ends it early, also a write that frees nothing. A later read of the binding is then
    `_reaches`'s concern, not this one. A binding is bound when a path begins it and no
    path ends it: a change on SOME path to the node ends it. A forward dataflow of two sets,
    `begun` and `ended`, each met by union; a `BeginBorrow`, `StorageLive` or `StorageDead`
    of the binding clears its mark in `ended`."""
    if not bindings:
        return lambda _ident, _index: frozenset()
    loans: dict[LocalId, list[p.Place]] = {}
    by_root: dict[p.Place, set[LocalId]] = {}
    for begin in begins.values():
        if begin.view in bindings:
            found = [each for loan in begin.loans
                     for each in _closure(loan, addresses, lambda _: ())]
            loans.setdefault(begin.view, []).extend(found)
            for each in found:
                by_root.setdefault(_blind(p.root_of(each)), set()).add(begin.view)

    def step(node: st.SlirStatement | tm.SlirTerminator, begun: set[LocalId],
             ended: set[LocalId]) -> None:
        if isinstance(node, (st.StorageLive, st.StorageDead)):
            begun.discard(node.local)
            ended.discard(node.local)
            return
        bound = begun - ended
        if bound:
            changes = list(touches(node, addresses=addresses, var_changes=var_changes))
            reached = bound.intersection(set().union(*(
                by_root.get(_blind(p.root_of(change.place)), ()) for change in changes)))
            written = _through_the_view(node, addresses) if reached else []
            for binding in reached:
                own = _own_writes(written, binding)
                if any(same_storage(change.place, loan)
                       for change in (_without(changes, own) if own else changes)
                       for loan in loans.get(binding, ())):
                    ended.add(binding)
        if isinstance(node, st.BeginBorrow) and node.view in bindings:
            begun.add(node.view)
            ended.discard(node.view)

    _Facts = tuple[frozenset[LocalId], frozenset[LocalId]]
    blocks = {block.id: block for block in function.blocks}
    at_top: dict[BlockId, _Facts] = {function.entry: (frozenset(), frozenset())}
    work = [function.entry]
    while work:
        block = blocks[work.pop()]
        begun, ended = set(at_top[block.id][0]), set(at_top[block.id][1])
        for node in [*block.statements, block.terminator]:
            step(node, begun, ended)
        for target in successors(block.terminator):
            known = at_top.get(target)
            met = ((frozenset(begun), frozenset(ended)) if known is None
                   else (known[0] | begun, known[1] | ended))
            if met != known:
                at_top[target] = met
                work.append(target)
    before: dict[BlockId, list[frozenset[LocalId]]] = {}

    def answer(ident: BlockId, index: int) -> frozenset[LocalId]:
        if ident not in before:
            top = at_top.get(ident, (frozenset(), frozenset()))
            begun, ended = set(top[0]), set(top[1])
            found = []
            for node in [*blocks[ident].statements, blocks[ident].terminator]:
                found.append(frozenset(begun - ended))
                step(node, begun, ended)
            before[ident] = found
        return before[ident][index]

    return answer


def _changed_while_taken(function: SlirFunction, addresses: dict[LocalId, tuple[p.Place, ...]],
                         var_changes: Callable[[st.SlirStatement],
                                               tuple[tuple[p.Place, bool], ...]]
                         ) -> list[Fault]:
    """A call that takes a `var` by address (`peek` or `poke`) while its body changes the
    `var` by its name: the callee reads or writes the `var` through its argument while the
    body changes it. A `Guaranteed` copy of an owning `var` (the lowering reads it where it is,
    and a plain one goes into a temporary first) is a view of its storage too: a change of
    the `var` that frees the storage is a fault. One fault for each call, with no view: the
    argument is the view."""
    found: list[Fault] = []
    for block in function.blocks:
        for stmt in block.statements:
            if not isinstance(stmt, st.Call):
                continue
            taken = [place for operand, convention in stmt.args
                     if isinstance(operand, p.Copy) and convention.by_address
                     for place in (operand.place, *through(operand.place, addresses))]
            shared = [operand.place for operand, convention in stmt.args
                      if isinstance(operand, p.Copy) and convention is Convention.GUARANTEED
                      and isinstance(p.root_of(operand.place), p.Global)]
            hit = next(((changed, frees) for changed, frees in var_changes(stmt)
                        if any(same_storage(changed, place) for place in taken)
                        or frees and any(same_storage(changed, place) for place in shared)),
                       None)
            if hit is not None:
                change = Touch(hit[0], hit[1], False, stmt.span, st.ChangeOrigin.VAR_BY_CALL)
                found.append(Fault(CHANGED_WHILE_VIEWED, change, None, stmt.span, (stmt.span,)))
    return found


#: The two kinds of a fact of a path: the region of a view, and the address of an address
#: local, each with the statement that began it.
_VIEW, _ADDRESS = 0, 1
_World = frozenset[tuple[int, LocalId, _At]]
#: The facts of one path at one node: the statements that began each region and each address.
#: The walk of a block changes it in place, and a block keeps the `_World` of it at its top.
_Held = dict[tuple[int, LocalId], tuple[_At, ...]]

#: A meet of more paths than this keeps one world with the facts of each path (their union).
_MOST_WORLDS = 16


def _read_by_the_callee(node: st.SlirStatement | tm.SlirTerminator) -> frozenset[LocalId]:
    """The locals that the callee of a call reads while it runs: each argument. A change
    that the call makes (an `Inout` argument, a move into the call, a `var` of its row)
    happens while the callee reads them."""
    if not isinstance(node, st.Call):
        return frozenset()
    return frozenset(local for operand, _ in node.args
                     if isinstance(operand, (p.Copy, p.Move))
                     for local in p.locals_read(operand.place))


def _key(span: Span) -> tuple[int, int, int, int]:
    return (span.line, span.col, span.end_line, span.end_col)


def _used_views(node: st.SlirStatement | tm.SlirTerminator, live_here: frozenset[LocalId],
                written: _Written) -> frozenset[LocalId]:
    """The locals that `node` or a later node reads: a change by `node` is a fault of no other
    view. `live_here` are the live views after `node`, and `written` are its writes through an
    address local (`_through_the_view`)."""
    return live_here.union(_read_by_the_callee(node), *(roots for roots, _ in written))


@dataclass(slots=True)
class _Path:
    """The facts of one world (a set of paths into a node), from the top of a block on:
    `step` gives the facts after a node. The places of each address local (`addresses`) and
    the `_closure` of each loan (`reach`) are built when a check first asks after a change of
    the facts."""
    begins: dict[_At, st.BeginBorrow]
    defs: _Defs
    every_address: dict[LocalId, tuple[p.Place, ...]]
    held: _Held
    named: Optional[dict[LocalId, tuple[p.Place, ...]]] = None
    reached: dict[p.Place, list[p.Place]] = field(default_factory=dict)

    @staticmethod
    def of(world: _World, begins: dict[_At, st.BeginBorrow], defs: _Defs,
           every_address: dict[LocalId, tuple[p.Place, ...]]) -> _Path:
        return _Path(begins, defs, every_address, _held(world))

    def step(self, node: st.SlirStatement | tm.SlirTerminator, at: _At) -> None:
        if _apply(self.held, node, at, self.defs):
            self.named = None
            self.reached = {}

    @property
    def addresses(self) -> dict[LocalId, tuple[p.Place, ...]]:
        """The places of each address local: on this path, or on every path for a local that
        this path gave no address."""
        if self.named is None:
            self.named = {**self.every_address, **{
                local: tuple(dict.fromkeys(self.defs[at][1] for at in ats))
                for (kind, local), ats in self.held.items() if kind == _ADDRESS}}
        return self.named

    def regions(self, view: LocalId) -> tuple[_At, ...]:
        """The open regions of `view`."""
        return self.held.get((_VIEW, view), ())

    def open_views(self, views: Iterable[LocalId]) -> list[LocalId]:
        """The views of `views` that have an open region, the last local first: the faults of
        one change keep this order."""
        return sorted((view for view in views if (_VIEW, view) in self.held), reverse=True)

    def reach(self, loan: p.Place) -> list[p.Place]:
        """`_closure` of `loan` on this world."""
        found = self.reached.get(loan)
        if found is None:
            found = self.reached[loan] = _closure(loan, self.addresses, lambda view: [
                each for at in self.regions(view) for each in self.begins[at].loans])
        return found


def _distinct(paths: list[_Path]) -> list[_Path]:
    """`paths` in the order of their facts, with one path for each world."""
    if len(paths) == 1:
        return paths
    found = {tuple(sorted((kind, local.index, at) for (kind, local), ats in path.held.items()
                          for at in ats)): path for path in paths}
    return [found[facts] for facts in sorted(found)]


def _closure(loan: p.Place, addresses: dict[LocalId, tuple[p.Place, ...]],
             loans_of: Callable[[LocalId], Iterable[p.Place]]) -> list[p.Place]:
    """`loan`, each place that it names through an address local, and the loans of each
    view local under it that is no address local (`loans_of`): a view of a view reads the
    storage of the first view. An address local names its place exactly (`through`). The
    places already found are the one bound of the walk."""
    found: dict[p.Place, None] = {}
    work = [loan]
    while work:
        each = work.pop()
        if each in found:
            continue
        found[each] = None
        work += through(each, addresses)
        root = p.root_of(each)
        if isinstance(root, p.Local) and root.id not in addresses:
            work += loans_of(root.id)
    return list(found)


@dataclass(slots=True)
class _Readers:
    """Which locals can read a root, on every path together: the views with a loan of it, and
    the views behind each view and each address local that names it. `_closure` gives no other
    root on any path, and a place shares no storage with a place of another root. `direct` are
    the locals with a loan of a root or an address in it."""
    direct: dict[p.Place, set[LocalId]]
    found: dict[p.Place, frozenset[LocalId]] = field(default_factory=dict)

    @staticmethod
    def in_function(begins: dict[_At, st.BeginBorrow],
                    addresses: dict[LocalId, tuple[p.Place, ...]]) -> _Readers:
        direct: dict[p.Place, set[LocalId]] = {}
        loans = [(begin.view, begin.loans) for begin in begins.values()]
        for local, places in (*loans, *addresses.items()):
            for place in places:
                direct.setdefault(_blind(p.root_of(place)), set()).add(local)
        return _Readers(direct)

    def of(self, changes: list[Touch]) -> frozenset[LocalId]:
        """The locals that can read a place that `changes` change."""
        return frozenset().union(*(self._of_root(_blind(p.root_of(change.place)))
                                   for change in changes))

    def _of_root(self, root: p.Place) -> frozenset[LocalId]:
        known = self.found.get(root)
        if known is None:
            found: set[LocalId] = set()
            work = [root]
            while work:
                new = self.direct.get(work.pop(), set()) - found
                found |= new
                work += map(p.Local, new)
            known = self.found[root] = frozenset(found)
        return known


def _first_hit(changes: list[Touch], regions: list[st.BeginBorrow], path: _Path,
               spine: bool = False) -> Optional[tuple[Touch, st.BeginBorrow]]:
    """The first change that reaches a loan of a region. A loan of an address local is
    also a loan of each place that the local names: a view of a reference reads them. A
    loan of a view local is also a loan of each loan of that view. A change of the place
    behind an address local comes before the change of the local: one change has one
    owner, the place that it changes."""
    def through_an_address(change: Touch) -> bool:
        root = p.root_of(change.place)
        return isinstance(root, p.Local) and root.id in path.addresses

    for change in sorted(changes, key=through_an_address):
        for region in regions:
            loans = [found for loan in region.loans for found in path.reach(loan)]
            if any(_reaches(change, loan, spine) for loan in loans):
                return change, region
    return None


def _reaches(change: Touch, loan: p.Place, spine: bool = False) -> bool:
    """Whether `change` reaches the storage that `loan` names. A write that frees nothing
    and moves nothing, of a part under the loan (a plain element or field), keeps the
    storage of the view: the view reads the new value. A `spine` region (the length that a
    walk reads, `BeginBorrow.spine`) is reached by no change of a part under its loans."""
    if not same_storage(change.place, loan):
        return False
    under = _under(_blind(change.place), _blind(loan))
    if spine and under:
        return False
    return change.frees or change.is_move or not under


def _keeps_the_storage(node: st.SlirStatement | tm.SlirTerminator) -> bool:
    """Whether `node` calls a built-in method that writes its receiver in place (`fill`,
    `reverse`): the storage and the length stay (#956)."""
    return (isinstance(node, st.Call) and isinstance(node.callee, st.Builtin)
            and isinstance(node.callee.method, BuiltinMethod)
            and node.callee.method.family in EFFECT_FAMILIES
            and not effect_of(node.callee.method.name.removeprefix(ADDRESS_OF)).moves_storage)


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


def _blind(place: p.Place) -> p.Place:
    if isinstance(place, p.Global):
        return p.Global(place.symbol, None)  # type: ignore[arg-type]
    if isinstance(place, p.Capture):
        return p.Capture(_blind(place.base), place.index)
    if isinstance(place, p.Field):
        return p.Field(_blind(place.base), place.index)
    if isinstance(place, p.Index):
        return p.Index(_blind(place.base),
                       p.KEY_SLOT if place.index == p.KEY_SLOT else p.ANY_SLOT)
    if isinstance(place, p.Downcast):
        return p.Downcast(_blind(place.base), place.variant)
    if isinstance(place, p.Deref):
        return p.Deref(_blind(place.base))
    return place


#: Each place that a node can write through an address local, with the root local of the
#: place and of each place that an address local on the way names.
_Written = list[tuple[set[LocalId], list[p.Place]]]


def _through_the_view(node: st.SlirStatement | tm.SlirTerminator,
                     addresses: dict[LocalId, tuple[p.Place, ...]]) -> _Written:
    """The places that `node` can write through an address local, each with the places that it
    names. A write of a whole local that is no address local is no write through it
    (`killed_by`)."""
    def through_it(place: p.Place) -> bool:
        return not isinstance(place, p.Local) or place.id in addresses

    return [(_roots_through(place, addresses), [place, *through(place, addresses)])
            for place in row_of(WRITTEN, node, "written")(node, through_it)]


def _own_writes(written: _Written, view: LocalId) -> Optional[list[p.Place]]:
    """The places that a node with the writes `written` changes through the address local
    `view` (or through an address local whose place is under `view`, the chain of a reference
    of a reference), or None when it writes nothing through it. A change through the view is
    no change of its region. The node uses the view when it writes through it, after each
    other part: a change by another part that frees or moves the place of the view is a fault
    there."""
    own = [each for roots, places in written if view in roots for each in places]
    return own or None


def _written_by_call(node: st.Call, through_it: Callable[[p.Place], bool]) -> list[p.Place]:
    return [*filter(through_it, (node.dest,)),
            *(operand.place for operand, convention in node.args
              if isinstance(operand, p.Copy) and convention is Convention.INOUT)]


def _dropped(node: st.Drop | st.DropIfSet, _: object) -> tuple[p.Place, ...]:
    return (node.place,)


#: The row of each class in `_through_the_view`: the places that it can write through an
#: address local.
WRITTEN: Mapping[type, Callable[..., Iterable[p.Place]]] = {
    st.Assign: lambda node, through_it: filter(through_it, (node.place,)),
    st.Call: _written_by_call, st.Drop: _dropped, st.DropIfSet: _dropped,
    st.BeginBorrow: nothing, st.StorageLive: nothing, st.StorageDead: nothing,
    tm.Goto: nothing, tm.SwitchInt: nothing, tm.Choice: nothing, tm.Return: nothing, tm.Trap: nothing,
    tm.Unreachable: nothing,
}


def _without(changes: list[Touch], own: list[p.Place]) -> list[Touch]:
    """`changes` with one change of each place of `own`: the change of another part of the
    same place stays (a receiver and an argument that name one place)."""
    left = list(own)
    found = []
    for change in changes:
        if change.place in left:
            left.remove(change.place)
        else:
            found.append(change)
    return found


def _roots_through(place: p.Place, addresses: dict[LocalId, tuple[p.Place, ...]]
                   ) -> set[LocalId]:
    """The root local of `place`, and of each place that an address local on the way names."""
    found: set[LocalId] = set()
    work = [place]
    while work:
        root = p.root_of(work.pop())
        if isinstance(root, p.Local) and root.id not in found:
            found.add(root.id)
            work.extend(addresses.get(root.id, ()))
    return found


_Defs = dict[_At, tuple[LocalId, p.Place]]


def _held(world: _World) -> _Held:
    """The facts of `world`, in the order of their statements: a diagnostic can name the first."""
    held: _Held = {}
    for kind, local, at in sorted(world):
        held[kind, local] = (*held.get((kind, local), ()), at)
    return held


def _apply(held: _Held, node: st.SlirStatement | tm.SlirTerminator, at: _At,
           defs: _Defs) -> bool:
    """Give `held` the facts of the path after `node`. False when no fact changes."""
    return row_of(FACTS, node, "facts")(held, node, at, defs)


def _begins(held: _Held, node: st.BeginBorrow, at: _At, _: _Defs) -> bool:
    held[_VIEW, node.view] = (at,)
    return True


def _addresses(held: _Held, _: st.Assign | st.Call, at: _At, defs: _Defs) -> bool:
    if at not in defs:
        return False
    held[_ADDRESS, defs[at][0]] = (at,)
    return True


def _ends(held: _Held, node: st.StorageLive | st.StorageDead, _: _At, __: _Defs) -> bool:
    ended = [held.pop((kind, node.local), None) for kind in (_VIEW, _ADDRESS)]
    return any(ended)


def _keeps(*_: object) -> bool:
    return False


#: The row of each class in `_apply`.
FACTS: Mapping[type, Callable[..., bool]] = {
    st.BeginBorrow: _begins, st.Assign: _addresses, st.Call: _addresses,
    st.StorageLive: _ends, st.StorageDead: _ends, st.Drop: _keeps, st.DropIfSet: _keeps,
    tm.Goto: _keeps, tm.SwitchInt: _keeps, tm.Choice: _keeps, tm.Return: _keeps, tm.Trap: _keeps,
    tm.Unreachable: _keeps,
}


def _worlds_at_top(function: SlirFunction, defs: dict[_At, tuple[LocalId, p.Place]]
                   ) -> dict[BlockId, frozenset[_World]]:
    """The facts of each path into a block. The region of a view and the address of an
    address local stay together on one path: a `poke` binder and a view of the other root of
    `(poke w, v) | (v, poke w)` are disjoint on each path. Past `_MOST_WORLDS` paths, a
    block keeps one world with the facts of each path."""
    blocks = {block.id: block for block in function.blocks}
    at_top: dict[BlockId, frozenset[_World]] = {function.entry: frozenset({frozenset()})}
    merged: set[BlockId] = set()
    work = [function.entry]
    while work:
        block = blocks[work.pop()]
        paths = [_held(world) for world in at_top[block.id]]
        for index, node in enumerate(block.statements):
            for held in paths:
                _apply(held, node, (block.id.index, index), defs)
        worlds = frozenset(frozenset((kind, local, at) for (kind, local), ats in held.items()
                                     for at in ats) for held in paths)
        for target in successors(block.terminator):
            known = at_top.get(target, frozenset())
            met = known | worlds
            if target in merged or len(met) > _MOST_WORLDS:
                merged.add(target)
                met = frozenset({frozenset().union(*met)})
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
