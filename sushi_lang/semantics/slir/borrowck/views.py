"""The check of a view on SLIR: line 3 of the borrow rule. A `Fault` is a change of a place that
a loan of a view overlaps (`touches.py`), while a later read of the view can come
(`slir/liveness.py`), or a second reference of one storage. The rules are in docs/design/ir.md
8.6."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import partial
from typing import Callable, Iterable, Mapping, Optional, TypeVar

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import answered_item, points_into
from sushi_lang.semantics.method_effects import (ADDRESS_OF, EFFECT_FAMILIES, effect_of)
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.typesys import BorrowMode
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.copies import Copies, TypeOf
from sushi_lang.semantics.slir.borrowck.storage import restarts
from sushi_lang.semantics.slir.borrowck.touches import (
    Touch, VarChanges, address_defs, places_of, through, touches)
from sushi_lang.semantics.slir.function import SlirBlock, SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.liveness import killed_by, live_after, uses
from sushi_lang.semantics.slir.place_types import type_of_place
from sushi_lang.semantics.slir.rows import nothing, row_of
from sushi_lang.semantics.slir.terminators import successors

#: The code of a change of an owner while a view of it is live.
CHANGED_WHILE_VIEWED = er.ERR.CE2412.code
#: A `poke` reference beside a live `poke` reference of the same storage, and a mix of a
#: `peek` and a `poke` reference.
TWO_WRITERS = er.ERR.CE2403.code
WRITER_AND_READER = er.ERR.CE2407.code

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


def check_views(function: SlirFunction, *, var_changes: VarChanges,
                owns: Optional[Callable[[p.Place], bool]] = None,
                type_of: Optional[TypeOf] = None) -> list[Fault]:
    """Each fault of `function`, in the order of its blocks and statements. `owns` says
    whether the value of a place owns storage; with none, each place owns. `type_of` gives the
    type of a place; with none, `type_of_place` of the function."""
    defs = address_defs(function)
    every_address = places_of(defs.values())
    aliases = _changed_while_taken(function, every_address, var_changes, owns)
    begins: dict[_At, st.BeginBorrow] = {
        (block.id.index, at): stmt for block in function.blocks
        for at, stmt in enumerate(block.statements) if isinstance(stmt, st.BeginBorrow)}
    if not begins:
        return aliases
    check = _ViewCheck.of(function, defs, every_address, begins, var_changes, owns,
                          type_of or partial(type_of_place, function))
    check.run()
    return sorted([*_one_fault_each(check.faults), *aliases,
                   *_stored_again(function, check.blocks, check.live, frozenset(check.seen))],
                  key=lambda fault: _key(fault.change.span))


@dataclass(frozen=True, slots=True)
class _Moment:
    """One node in one world: what it changes (`changes`), the region of a `poke` reference
    that it begins (`taken`), its writes through an address local (`written`), the locals that
    its callee reads (`during`), and the live views after it (`live`)."""
    node: st.SlirStatement | tm.SlirTerminator
    block: BlockId
    index: int
    path: _Path
    changes: list[Touch]
    taken: list[Touch]
    written: _Written
    during: frozenset[LocalId]
    live: frozenset[LocalId]


@dataclass(slots=True)
class _ViewCheck:
    """The check of the views of one function. `run` fills `faults`; `seen` holds the owners
    that the faults of each view name, and `reported` the refused second references."""
    function: SlirFunction
    defs: _Defs
    every_address: dict[LocalId, tuple[p.Place, ...]]
    begins: dict[_At, st.BeginBorrow]
    var_changes: VarChanges
    owns: Optional[Callable[[p.Place], bool]]
    blocks: dict[BlockId, SlirBlock]
    address_locals: frozenset[LocalId]
    #: The reference bindings: the address locals that have a name.
    bindings: frozenset[LocalId]
    live: Callable[[BlockId, int], frozenset[LocalId]]
    bound: Callable[[BlockId, int], frozenset[LocalId]]
    readers: _Readers
    copies: Copies
    faults: list[Fault] = field(default_factory=list)
    seen: dict[LocalId, set[p.Place]] = field(default_factory=dict)
    reported: set[LocalId] = field(default_factory=set)

    @staticmethod
    def of(function: SlirFunction, defs: _Defs,
           every_address: dict[LocalId, tuple[p.Place, ...]],
           begins: dict[_At, st.BeginBorrow], var_changes: VarChanges,
           owns: Optional[Callable[[p.Place], bool]], type_of: TypeOf) -> _ViewCheck:
        address_locals = frozenset(local for local, _ in defs.values())
        bindings = frozenset(local for local in address_locals
                             if function.locals[local.index].name is not None)
        return _ViewCheck(
            function, defs, every_address, begins, var_changes, owns,
            blocks={block.id: block for block in function.blocks},
            address_locals=address_locals, bindings=bindings,
            live=live_after(function, frozenset(begin.view for begin in begins.values()),
                            address_locals),
            bound=_bound(function, bindings, begins, every_address, var_changes),
            readers=_Readers.in_function(begins, every_address),
            copies=Copies.of(function, address_locals, owns, type_of))

    def run(self) -> None:
        at_top = _worlds_at_top(self.function, self.defs)
        for block in self.function.blocks:
            if block.id not in at_top:
                continue
            paths = [_Path.of(world, self.begins, self.defs, self.every_address)
                     for world in at_top[block.id]]
            for index, node in enumerate([*block.statements, block.terminator]):
                if self.can_fault(node, block.id, index):
                    for path in _distinct(paths):
                        self.at(node, block.id, index, path)
                for path in paths:
                    path.step(node, (block.id.index, index))

    def can_fault(self, node: st.SlirStatement | tm.SlirTerminator, block: BlockId,
                  index: int) -> bool:
        """Whether `node` can make a fault on some path: a reference begins, or the node
        changes a place that a view reads, and the node or a later read reads the view."""
        if isinstance(node, st.BeginBorrow):
            return node.view in self.address_locals
        viewers = self.readers.of(list(touches(
            node, addresses=self.every_address, var_changes=self.var_changes)))
        return bool(viewers) and not viewers.isdisjoint(_used_views(
            node, self.live(block, index), _through_the_view(node, self.every_address)))

    def at(self, node: st.SlirStatement | tm.SlirTerminator, block: BlockId, index: int,
           path: _Path) -> None:
        """The faults of `node` in the world of `path`: a second reference that begins, and a
        change under each view that is read after it."""
        changes = list(touches(node, addresses=path.addresses, var_changes=self.var_changes))
        second = self.second_reference(node, block, index, path)
        taken = [] if second else _taken_by_a_writer(node, self.address_locals, path.addresses,
                                                     self.owns)
        if not changes and not taken:
            return
        moment = _Moment(node, block, index, path, changes, taken,
                         _through_the_view(node, path.addresses), _read_by_the_callee(node),
                         self.live(block, index))
        viewers = self.readers.of([*changes, *taken])
        for view in path.open_views(viewers & _used_views(node, moment.live, moment.written)):
            if view in self.seen and not any(change.is_move for change in changes):
                continue
            found = self.changes_of(view, moment)
            fault = self.fault_of(view, found, moment) if found else None
            if fault is not None:
                self.faults.append(fault)

    def second_reference(self, node: st.SlirStatement | tm.SlirTerminator, block: BlockId,
                         index: int, path: _Path) -> bool:
        """Whether `node` begins a second reference of a storage (`_second_reference`). Its
        fault goes on the list."""
        if not isinstance(node, st.BeginBorrow) or node.view not in self.address_locals:
            return False
        found = _second_reference(
            node, path, self.address_locals, self.live(block, index),
            self.bound(block, index) if node.view in self.bindings else frozenset(),
            self.seen, frozenset(self.reported))
        if found:
            self.reported.add(node.view)
        self.faults.extend(found)
        return bool(found)

    def changes_of(self, view: LocalId, at: _Moment) -> list[Touch]:
        """The changes of `at` that `view` meets. A change through the view itself is a use of
        it, and so is a change through a refused second reference. While the callee reads the
        view, or a part of it changes through the view, only a change that frees or moves
        storage counts. A change of a `var` by the body of a called function is none for a view
        that is a complete copy (`Copies.complete`); a `poke` in the statement itself is one."""
        changes = at.changes if view not in self.copies.complete else list(touches(
            at.node, addresses=at.path.addresses, var_changes=lambda _: ()))
        every = (changes if view in self.address_locals
                 or view == getattr(at.node, "view", None) else [*changes, *at.taken])
        mine = _without(every, [
            place for other in sorted(self.reported - {view})
            for place in _own_writes(at.written, other) or ()])
        own = _own_writes(at.written, view)
        if own is not None:
            return _freed_or_moved(_without(mine, own))
        if view in at.live and killed_by(at.node) != view:
            return mine
        return _freed_or_moved(mine) if view in at.during else []

    def replaces_an_array(self, view: LocalId, node: st.SlirStatement | tm.SlirTerminator
                          ) -> Callable[[Touch], bool]:
        """Whether a change writes a whole inline array that `view` can point into. The loan of
        the answer of a `peek` call is the whole source, because the signature does not say which
        part the answer points into, so the type of the written place says it (#1713). A reference that begins
        writes nothing."""
        if isinstance(node, st.BeginBorrow):
            return lambda _: False
        local = self.function.locals[view.index]
        item = answered_item(local.ty, local.by_address)
        return lambda change: points_into(item, type_of_place(self.function, change.place))

    def fault_of(self, view: LocalId, found: list[Touch], at: _Moment) -> Optional[Fault]:
        """The fault of `view` for the first change of `found` that reaches one of its loans,
        or None. The call that makes the change is a read of the view too, when its callee
        reads the view or writes through it."""
        begins = [self.begins[each] for each in sorted(at.path.regions(view))]
        spine = all(begin.spine for begin in begins)
        if spine:
            found = [] if _keeps_the_storage(at.node) else self.reaches_a_length(found, at)
        hit = _first_hit(found, begins, at.path, self.replaces_an_array(view, at.node), spine,
                         partial(self.makes_old, view))
        if hit is None or not _first_of_its_owner(self.seen, view, hit[0]):
            return None
        reads = _reads_after(self.blocks, at.block, at.index, view)
        if view in at.during or _own_writes(at.written, view) is not None:
            reads = tuple(sorted([at.node.span, *(read for read in reads
                                                  if read != at.node.span)], key=_key))
        return Fault(CHANGED_WHILE_VIEWED, hit[0], view, hit[1].span, reads)

    def reaches_a_length(self, found: list[Touch], at: _Moment) -> list[Touch]:
        """The changes of `found` that can reach a `spine` region: a change that frees or moves,
        and a write of a whole place by the statement itself. An address in a part of a local names
        its place with no steps (`through`), so the place of a whole write has the type of what
        the statement writes. A callee that changes a plain part of a `var` writes the whole of
        that part (`passes/var_changes.py`)."""
        written = st.written_place(at.node) if isinstance(at.node, (st.Assign, st.Call)) else None
        whole = [] if written is None else [
            place for place in (written, *through(written, at.path.addresses))
            if self.copies.same_type(place, written)]
        if not isinstance(at.node, tm.SlirTerminator):
            whole += [place for place, _ in self.var_changes(at.node)
                      if _is_plain(place, self.owns)]
        return [change for change in found
                if change.frees or change.is_move or change.place in whole]

    def makes_old(self, view: LocalId, change: Touch, reached: list[p.Place]) -> bool:
        """Whether `view` reads a copy of `change.place` (`borrowck/copies.py`), so that it does
        not see the write. `reached` are the places behind its loans."""
        return any(self.copies.holds(read, change.place, same_storage)
                   for read in self.copies.read_by(view, reached))


def _is_plain(place: p.Place, owns: Optional[Callable[[p.Place], bool]]) -> bool:
    """Whether the value of `place` owns no storage. With no `owns`, each place owns."""
    return owns is not None and not owns(place)


def _freed_or_moved(changes: list[Touch]) -> list[Touch]:
    return [change for change in changes if change.frees or change.is_move]


def _stored_again(function: SlirFunction, blocks: dict[BlockId, SlirBlock],
                  live: Callable[[BlockId, int], frozenset[LocalId]],
                  known: frozenset[LocalId]) -> list[Fault]:
    """A later round of a loop writes the hidden storage of the array that a slice reads, while
    a view of an earlier round is live: the change is the answer that it stores. A view of
    `known` has a fault already."""
    return [Fault(CHANGED_WHILE_VIEWED,
                  Touch(p.Local(again.storage), False, False, again.span,
                        st.ChangeOrigin.STORED_AGAIN), again.view, again.given,
                  _reads_after(blocks, again.block, again.index, again.view))
            for again in restarts(function)
            if again.view not in known and again.view in live(again.block, again.index)]


def _first_of_its_owner(seen: dict[LocalId, set[p.Place]], view: LocalId,
                        change: Touch) -> bool:
    """Whether `change` is the first fault of `view`, or a move of an owner of the view that no
    fault of the view named yet. Record it in `seen`."""
    root = p.root_of(change.place)
    known = seen.get(view)
    if known is not None and (not change.is_move or root in known):
        return False
    seen.setdefault(view, set()).add(root)
    return True


def _one_fault_each(faults: list[Fault]) -> list[Fault]:
    """`faults` with no second reference whose own statement changes the live reference: the
    change (CE2412) is the one fault there."""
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
    """The region of a `poke` reference that begins: the begin is a change of the place for each
    other live view of it. The begin beside a live reference is the fault of
    `_second_reference`."""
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
    """The fault of a reference that begins beside a reference of the same storage: CE2403 for
    two `poke` references, CE2407 for a `peek` and a `poke` one, and an empty list when it is no second
    reference (docs/design/borrowing.md 3b). `bound` holds the reference bindings that are still
    bound (`_bound`), and `refused` the references that this check refused."""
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
           var_changes: VarChanges) -> Callable[[BlockId, int], frozenset[LocalId]]:
    """The reference bindings that are still bound before the node `index` of a block, also
    after their last use (docs/design/borrowing.md 3b). It is a forward dataflow of two sets,
    `begun` and `ended`, each met by union: a binding is bound when a path begins it and no path
    ends it."""
    if not bindings:
        return lambda _ident, _index: frozenset()
    loans = _LoansOfBindings.of(bindings, begins, addresses, var_changes)
    blocks = {block.id: block for block in function.blocks}
    nothing_yet: _BoundFacts = (frozenset(), frozenset())

    def after(block: SlirBlock, facts: _BoundFacts) -> _BoundFacts:
        begun, ended = set(facts[0]), set(facts[1])
        for node in [*block.statements, block.terminator]:
            loans.step(node, begun, ended)
        return frozenset(begun), frozenset(ended)

    at_top = forward(function, nothing_yet, after,
                     lambda one, other: (one[0] | other[0], one[1] | other[1]))
    before: dict[BlockId, list[frozenset[LocalId]]] = {}

    def answer(ident: BlockId, index: int) -> frozenset[LocalId]:
        if ident not in before:
            top = at_top.get(ident, nothing_yet)
            begun, ended = set(top[0]), set(top[1])
            found = []
            for node in [*blocks[ident].statements, blocks[ident].terminator]:
                found.append(frozenset(begun - ended))
                loans.step(node, begun, ended)
            before[ident] = found
        return before[ident][index]

    return answer


#: The bindings that a path began, and the bindings that a path ended.
_BoundFacts = tuple[frozenset[LocalId], frozenset[LocalId]]


@dataclass(frozen=True, slots=True)
class _LoansOfBindings:
    """The loans of each reference binding, and the bindings with a loan of each root."""
    bindings: frozenset[LocalId]
    addresses: dict[LocalId, tuple[p.Place, ...]]
    var_changes: VarChanges
    loans: dict[LocalId, list[p.Place]]
    by_root: dict[p.Place, set[LocalId]]

    @staticmethod
    def of(bindings: frozenset[LocalId], begins: dict[_At, st.BeginBorrow],
           addresses: dict[LocalId, tuple[p.Place, ...]],
           var_changes: VarChanges) -> _LoansOfBindings:
        loans: dict[LocalId, list[p.Place]] = {}
        by_root: dict[p.Place, set[LocalId]] = {}
        for begin in begins.values():
            if begin.view in bindings:
                found = [each for loan in begin.loans
                         for each in _closure(loan, addresses, lambda _: ())]
                loans.setdefault(begin.view, []).extend(found)
                for each in found:
                    by_root.setdefault(_blind(p.root_of(each)), set()).add(begin.view)
        return _LoansOfBindings(bindings, addresses, var_changes, loans, by_root)

    def step(self, node: st.SlirStatement | tm.SlirTerminator, begun: set[LocalId],
             ended: set[LocalId]) -> None:
        """Give `begun` and `ended` the facts after `node`: a change of the storage of a binding
        that is not a write through it ends the binding."""
        if isinstance(node, (st.StorageLive, st.StorageDead)):
            begun.discard(node.local)
            ended.discard(node.local)
            return
        ended |= self.changed(node, begun - ended)
        if isinstance(node, st.BeginBorrow) and node.view in self.bindings:
            begun.add(node.view)
            ended.discard(node.view)

    def changed(self, node: st.SlirStatement | tm.SlirTerminator,
                bound: set[LocalId]) -> set[LocalId]:
        """The bindings of `bound` whose storage `node` changes by another way."""
        if not bound:
            return set()
        changes = list(touches(node, addresses=self.addresses, var_changes=self.var_changes))
        reached = bound.intersection(set().union(*(
            self.by_root.get(_blind(p.root_of(change.place)), ()) for change in changes)))
        written = _through_the_view(node, self.addresses) if reached else []
        return {binding for binding in reached if any(
            same_storage(change.place, loan)
            for change in _without(changes, _own_writes(written, binding) or [])
            for loan in self.loans.get(binding, ()))}


_Fact = TypeVar("_Fact")


def forward(function: SlirFunction, entry: _Fact, step: Callable[[SlirBlock, _Fact], _Fact],
            meet: Callable[[_Fact, _Fact], _Fact]) -> dict[BlockId, _Fact]:
    """The fact at the top of each block that a path reaches. `entry` is the fact at the top of
    the entry block, `step` gives the fact after a block, and `meet` joins two paths."""
    blocks = {block.id: block for block in function.blocks}
    at_top = {function.entry: entry}
    work = [function.entry]
    while work:
        block = blocks[work.pop()]
        after = step(block, at_top[block.id])
        for target in successors(block.terminator):
            known = at_top.get(target)
            met = after if known is None else meet(known, after)
            if met != known:
                at_top[target] = met
                work.append(target)
    return at_top


def _changed_while_taken(function: SlirFunction, addresses: dict[LocalId, tuple[p.Place, ...]],
                         var_changes: VarChanges,
                         owns: Optional[Callable[[p.Place], bool]]) -> list[Fault]:
    """A call that takes a `var` by address, or an owning `var` where it is, while its body
    changes a part of the `var` that owns storage by its name. One fault for each call, with no
    view: the argument is the view."""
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
                        if not _is_plain(changed, owns)
                        and any(same_storage(changed, place) for place in taken)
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
               replaces: Callable[[Touch], bool], spine: bool,
               makes_old: Callable[[Touch, list[p.Place]], bool]
               ) -> Optional[tuple[Touch, st.BeginBorrow]]:
    """The first change that reaches a loan of a region, or a part under it that the view holds a
    copy of (`makes_old`), with the region. The loans are the
    closure through each address local and each view local. A change of the place behind an
    address local comes before the change of the local, so one change has one owner."""
    def through_an_address(change: Touch) -> bool:
        root = p.root_of(change.place)
        return isinstance(root, p.Local) and root.id in path.addresses

    for change in sorted(changes, key=through_an_address):
        for region in regions:
            loans = [found for loan in region.loans for found in path.reach(loan)]
            if any(_reaches(change, loan, replaces, spine) for loan in loans) or (
                    any(same_storage(change.place, loan) for loan in loans)
                    and makes_old(change, loans)):
                return change, region
    return None


def _reaches(change: Touch, loan: p.Place, replaces: Callable[[Touch], bool],
             spine: bool = False) -> bool:
    """Whether `change` reaches the storage that `loan` names. A write that frees nothing
    and moves nothing, of a part under the loan (a plain element or field), keeps the
    storage of the view: a view that is a descriptor reads the new value, and for a view that is
    a copy `_ViewCheck.makes_old` has the answer. A write of a whole inline array that the
    view can point into (`replaces`) reaches the view. A `spine` region (the length that a
    walk reads, `BeginBorrow.spine`) is reached by no change of a part under its loans."""
    if not same_storage(change.place, loan):
        return False
    under = _under(_blind(change.place), _blind(loan))
    if spine and under:
        return False
    return change.frees or change.is_move or not under or replaces(change)


def _keeps_the_storage(node: st.SlirStatement | tm.SlirTerminator) -> bool:
    """Whether `node` calls a built-in method that writes its receiver in place (`fill`,
    `reverse`): the storage and the length stay."""
    return (isinstance(node, st.Call) and isinstance(node.callee, st.Builtin)
            and isinstance(node.callee.method, BuiltinMethod)
            and node.callee.method.family in EFFECT_FAMILIES
            and not effect_of(node.callee.method.name.removeprefix(ADDRESS_OF)).moves_storage)


def _under(place: p.Place, loan: p.Place) -> bool:
    """Whether `place` is a projection of `loan`, and not `loan` itself."""
    return place != loan and p.within(loan, place)


def same_storage(one: p.Place, other: p.Place) -> bool:
    """Whether `one` and `other` share storage (`places.overlaps`), with each index read
    as any slot, and a `var` known by its symbol."""
    return p.overlaps(_blind(one), _blind(other))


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
    `view`, or through an address local whose place is under `view`. None when it writes nothing
    through it. Such a change is a use of the view, and no change of its region."""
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
