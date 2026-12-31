"""The check of a move on SLIR (docs/design/ir.md 8.13): a use of a local after a move of it.

A dataflow over the CFG gives each local, at each point, the set of the events that the
paths to that point can give it: no event (it holds its value), a move, or a `destroy`. A
join takes the union. A read, a move or a drop of a part of a local that a path moved is a
fault (CE2405, or CE2435 when the move is the receiver of a `nom self` method). A write of
the whole local, its `StorageLive` and its `StorageDead` give it no event again. The `Drop`
and the `DropIfSet` of a whole local are no use: the drop placement drops a local by its
state.

The event of a `destroy` names its PLACE: the local or a part of it, and through a reference
the place that the reference names. A use of a place that overlaps it is CE2406: the part, a
part of it, or a value that holds it. A sibling part stays valid. A write of the place, or of
a value that holds it, ends the event. A drop of the place is no use (the storage holds no
value), but a drop of a value that holds it is one when a `drop()` that the program declares
runs there. `destroys.py` refuses the `destroy` of a place that this check cannot follow.

A `Move` of a part moves its root. A later `Move` of a disjoint part of that root in the same
block is the same take, and so is a read of a disjoint part in the statement of the take; a
write, the storage or a drop of the root, or the end of the block, ends the take. A `nom self`
method takes its receiver after its arguments.

A read that lowering gives no span of its own has the span of its statement: a use inside
that span of the same local after the same move is the one fault there.

A move of a local that a path moved is a fault too. In a loop it is the move of the next
round: the use and the move are the same operand. Such a move gives the local no new event:
a later use names the first move, as the use after it does.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Iterator, Mapping, Optional, TypeAlias

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.destroys import (
    CallSite, Destroys, call_of, destroyed_by, lasts, no_destroy)
from sushi_lang.semantics.slir.borrowck.touches import (
    Addresses, address_defs, makes_an_address, places_of, through)
from sushi_lang.semantics.slir.function import SlirBlock, SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.rows import none, row_of
from sushi_lang.semantics.slir.terminators import successors
from sushi_lang.semantics.slir.verify_flow import overlaps

#: Whether the drop of the value of a place runs a `drop()` that the program declares.
RunsDrop: TypeAlias = Callable[[p.Place], bool]


@dataclass(frozen=True, slots=True)
class MoveFault:
    """A use at `use` of `local` after the event at `moved_at`: a move (CE2405, CE2435), or a
    `destroy` (CE2406). `method` is the `nom self` method of CE2435, and `statement` the span
    of the source statement of the move, when lowering knows it. `how` is what the use does:
    it reads the local, it takes it (`taken`), or a `nom self` method takes it as its
    receiver (`receiver`), it reads a part of an element (`element`), which views the
    storage of its array, it stores into a part of the local (`store`), the SLIR
    statement reads it with no operand of its own (`statement`: a bound check, a length), or
    the `drop()` of a value that holds it can read it (`drop`: `use` is then the `destroy`,
    and `holder` the value whose type has the `drop()`).
    `apart` is false when the use and the move are one SLIR statement: two takes of one call.
    `place` is the place that a `destroy` ended, and `call` the call that ended it, with the
    place as the call names it."""
    code: str
    use: Span
    moved_at: Span
    local: LocalId
    method: Optional[str] = None
    statement: Optional[Span] = field(default=None, compare=False)
    how: str = "read"
    apart: bool = True
    place: Optional[p.Place] = None
    holder: Optional[p.Place] = None
    call: Optional[tuple[CallSite, p.Place]] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class _Event:
    code: str
    span: Span
    method: Optional[str]
    statement: Optional[Span]
    at: int = field(default=0, compare=False)
    #: The place that a `destroy` ended; a move ends its whole local.
    place: Optional[p.Place] = None
    call: Optional[tuple[CallSite, p.Place]] = field(default=None, compare=False)


#: The events of a local on each path: an index into the events, or `_HELD` for no event.
_HELD = -1
_State: TypeAlias = dict[int, frozenset[int]]


def one_error_per_move(faults: list[MoveFault],
                       told: Iterable[tuple[LocalId, Span, Optional[Span]]]
                       ) -> tuple[list[MoveFault], list[MoveFault]]:
    """One move is one error (#1443, #1640, #995): the faults to report, and the reads in
    place that the error of a view gets as notes.

    A use that the source writes before the move (it ends where the move begins, or before),
    in the same statement, and that a later
    SLIR statement makes, reads or takes the local where it is after the move ran: it is a
    read in place. Two takes of one call, a store after its value and a read that has only
    the span of its SLIR statement are no read in place (#1620). The reads in place
    of a move that the check of a view tells (`told`: the local, the span of the change, and
    the header of the walk of a `foreach` when the view is one) are notes of that error; the
    reads in place of any other move make one CE2401. A move or a `destroy` that the check
    of a view tells, or a move with a read in place, gives no error for a later use in the
    same statement, nor for a use that comes round the back edge of the walk of a `foreach`
    (a use that the source writes before the move, or the move itself): the walk tells the
    move (#995). A use after a `destroy` is an error in each round. A move of the next round
    of any other loop, and a use in a later statement, are errors of their own."""
    loans: dict[tuple[LocalId, tuple[int, int, int, int]], list[Span]] = {}
    for local, span, loan in told:
        loans.setdefault((local, _at(span)), []).extend(() if loan is None else (loan,))
    early = [fault for fault in faults if fault.code == er.ERR.CE2405.code and fault.apart
             and fault.how not in ("store", "statement")
             and _inside(fault.use, fault.statement)
             and (fault.use.end_line, fault.use.end_col) <= (fault.moved_at.line,
                                                             fault.moved_at.col)]
    attached = [fault for fault in early if (fault.local, _at(fault.moved_at)) in loans]
    for fault in early:
        loans.setdefault((fault.local, _at(fault.moved_at)), [])
    kept = []
    for fault in faults:
        spent = loans.get((fault.local, _at(fault.moved_at)))
        if fault in early and fault not in attached:
            kept.append(replace(fault, code=er.ERR.CE2401.code))
        elif fault in early:
            continue
        elif spent is None or not (
                (spent and fault.code != er.ERR.CE2406.code
                 and _at(fault.use) <= _at(fault.moved_at))
                or (fault.use != fault.moved_at and _inside(fault.use, fault.statement))):
            kept.append(fault)
    return kept, attached


def _at(span: Span) -> tuple[int, int, int, int]:
    return (span.line, span.col, span.end_line, span.end_col)


def _inside(span: Span, outer: Optional[Span]) -> bool:
    """Whether `span` is inside `outer`; with no `outer`, it is not."""
    return outer is not None and ((outer.line, outer.col) <= (span.line, span.col)
                                  and (span.end_line, span.end_col)
                                  <= (outer.end_line, outer.end_col))


def _no_drop(_place: p.Place) -> bool:
    return False


def check_moves(function: SlirFunction,
                destroys: Optional[Destroys] = None,
                runs_drop: RunsDrop = _no_drop) -> list[MoveFault]:
    """Each use of a local of `function` after a move or a `destroy` of it on some path, in
    the order of the blocks. `destroys` names the places that a call destroys, by the
    effects of its callee, and `runs_drop` the values whose drop runs a `drop()`."""
    return _Moves(function, destroys or no_destroy, runs_drop,
                  places_of(address_defs(function).values())).run()


def destroyed_at_return(function: SlirFunction, destroys: Destroys) -> tuple[p.Place, ...]:
    """The places of the locals of `function` that a `destroy` ended on some path to a
    `return`, with no new value after it."""
    moves = _Moves(function, destroys, _no_drop,
                   places_of(address_defs(function).values()))
    states = moves.flow()
    return tuple(dict.fromkeys(
        place for block in function.blocks
        if isinstance(block.terminator, tm.Return) and block.id in states
        for marks in moves.through(block, states[block.id]).values()
        for mark in marks if mark != _HELD
        and (place := moves.events[mark].place) is not None))


@dataclass(slots=True)
class _Moves:
    function: SlirFunction
    destroys: Destroys
    runs_drop: RunsDrop
    addresses: Addresses
    events: list[_Event] = field(default_factory=list)
    keys: dict[tuple[object, ...], int] = field(default_factory=dict)
    faults: list[MoveFault] = field(default_factory=list)
    seen: set[tuple[object, ...]] = field(default_factory=set)
    report: bool = False
    parts: dict[LocalId, list[p.Place]] = field(default_factory=dict)
    taken_in: dict[LocalId, int] = field(default_factory=dict)
    step: int = 0
    now: int = 0

    def flow(self) -> dict[BlockId, _State]:
        """The state at the top of each block that a path reaches."""
        blocks = {block.id: block for block in self.function.blocks}
        states: dict[BlockId, _State] = {self.function.entry: {}}
        work = [self.function.entry]
        while work:
            block = blocks[work.pop()]
            out = self.through(block, states[block.id])
            term = block.terminator
            reach = ((term.moves_reach,) if isinstance(term, tm.Trap)
                     and term.moves_reach is not None else ())
            for target in (*successors(term), *reach):
                old = states.get(target)
                new = out if old is None else {
                    index: old.get(index, frozenset({_HELD})) | out.get(index, frozenset({_HELD}))
                    for index in old.keys() | out.keys()}
                if new != old:
                    states[target] = new
                    work.append(target)
        return states

    def run(self) -> list[MoveFault]:
        states = self.flow()
        self.report = True
        for block in self.function.blocks:
            if block.id in states:
                self.through(block, states[block.id])
        return [fault for fault in self.faults if not any(
            other.local == fault.local and other.moved_at == fault.moved_at
            and other.use != fault.use and _inside(other.use, fault.use)
            for other in self.faults)]

    def through(self, block: SlirBlock, state: _State) -> _State:
        held = dict(state)
        self.parts.clear()
        self.taken_in.clear()
        for node in (*block.statements, block.terminator):
            self.step += 1
            self.now = id(node)
            row_of(MOVES, node, "moves")(self, held, node)
        return held

    # -- the transfer --------------------------------------------------------------------

    def assign(self, held: _State, stmt: st.Assign) -> None:
        for part in r.operands_of(stmt.rvalue):
            self.operand(held, part, stmt.span)
        self.write(held, stmt.place, stmt.span, address=makes_an_address(stmt))

    def call(self, held: _State, stmt: st.Call) -> None:
        parts = list(st.call_operands(stmt.callee, stmt.args))
        if parts and isinstance(parts[0], p.Move) and parts[0].method is not None:
            parts.append(parts.pop(0))
        for part in parts:
            self.operand(held, part, stmt.span)
        self.write(held, stmt.dest, stmt.span, address=makes_an_address(stmt))
        self.destroy(held, stmt)

    def drop(self, held: _State, stmt: st.Drop | st.DropIfSet) -> None:
        self.run_drop(held, stmt)
        if isinstance(stmt.place, p.Local):
            self.end(held, stmt.place.id, keep=True)
        else:
            self.read(held, stmt.place, stmt.span, dropped=True)

    def run_drop(self, held: _State, stmt: st.Drop | st.DropIfSet) -> None:
        """The drop of a value that holds a destroyed part, and that runs a `drop()` of the
        value or of a part that holds the destroyed one: the `drop()` can read it."""
        root = p.root_of(stmt.place)
        if not isinstance(root, p.Local) or not self.report:
            return
        for mark in sorted(held.get(root.id.index, frozenset()) - {_HELD}):
            event = self.events[mark]
            if event.place is None:
                continue
            holders = p.with_bases(event.place)[1:]
            dropped = (holders[:holders.index(stmt.place) + 1] if stmt.place in holders else ())
            holder = next((each for each in dropped if self.runs_drop(each)), None)
            if holder is not None:
                self.fault(event, root.id, event.span, "drop", holder)

    def storage(self, held: _State, stmt: st.StorageLive | st.StorageDead) -> None:
        self.end(held, stmt.local)

    def switch(self, held: _State, term: tm.SwitchInt) -> None:
        self.operand(held, term.operand, term.span)

    def trap(self, held: _State, term: tm.Trap) -> None:
        for arg in term.args:
            self.operand(held, arg, term.span)

    def operand(self, held: _State, part: p.Operand | p.Place, span: Span) -> None:
        if isinstance(part, p.Const):
            return
        if isinstance(part, p.Move):
            self.move(held, part, span)
        elif isinstance(part, p.Copy):
            self.read(held, part.place, part.span or span, "" if part.span else "statement")
        else:
            self.read(held, part, span, "statement")

    def indexes(self, held: _State, place: p.Place, span: Span) -> None:
        """The local of each index of `place`, read before the place."""
        for local in p.locals_read(place)[1:]:
            self.used(held, p.Local(local), span)

    def read(self, held: _State, place: p.Place, span: Span, how: str = "",
             dropped: bool = False) -> None:
        self.indexes(held, place, span)
        root = p.root_of(place)
        if not isinstance(root, p.Local):
            return
        local = root.id
        if self.taken_in.get(local) == self.step and self.another_part(held, local, place):
            return
        self.used(held, place, span,
                  how or ("element" if p.in_an_element(place) else "read"), dropped)

    def move(self, held: _State, operand: p.Move, span: Span) -> None:
        place = operand.place
        self.indexes(held, place, span)
        root = p.root_of(place)
        if not isinstance(root, p.Local):
            return
        local = root.id
        if self.another_part(held, local, place):
            self.parts[local].append(place)
            return
        at = operand.span or span
        self.used(held, place, at, "taken" if operand.method is None else "receiver")
        marks = held.get(local.index, frozenset({_HELD}))
        if _HELD in marks:
            marks = (marks - {_HELD}) | {self.event(
                _Event(er.ERR.CE2435.code if operand.method is not None else er.ERR.CE2405.code,
                       at, operand.method, operand.statement, self.now))}
        held[local.index] = marks
        if place != p.Local(local):
            self.parts[local] = [place]
            self.taken_in[local] = self.step

    def another_part(self, held: _State, local: LocalId, place: p.Place) -> bool:
        """Whether `place` is a part of `local` that one take moves or reads after another
        part of it, earlier in this block: the parts are disjoint."""
        taken = self.parts.get(local)
        return (taken is not None and _HELD not in held.get(local.index, frozenset({_HELD}))
                and not any(overlaps(one, place) for one in taken))

    def write(self, held: _State, place: p.Place, span: Span, address: bool = False) -> None:
        """A new value in `place`, or the address of a local that takes one (`address`). A
        write through a reference that names one place is a write of that place."""
        targets = [] if address else through(place, self.addresses)
        if any(len(self.addresses.get(root.id, ())) > 1 for each in (place, *targets)
               if isinstance(root := p.root_of(each), p.Local)):
            targets = []
        for each in (place, *targets):
            self.renew(held, each)
        if not isinstance(place, p.Local):
            self.read(held, place, span, "store")

    def renew(self, held: _State, place: p.Place) -> None:
        """`place` holds a new value: each `destroy` of it, or of a part of it, ends."""
        if isinstance(place, p.Local):
            self.end(held, place.id)
            return
        root = p.root_of(place)
        if isinstance(root, p.Local) and root.id.index in held:
            held[root.id.index] = frozenset(
                mark for mark in held[root.id.index]
                if mark == _HELD or (ended := self.events[mark].place) is None
                or place not in p.with_bases(ended))

    def end(self, held: _State, local: LocalId, keep: bool = False) -> None:
        """The take of `local` ends; without `keep` the local holds a new value, or none."""
        self.parts.pop(local, None)
        self.taken_in.pop(local, None)
        if not keep:
            held.pop(local.index, None)

    def destroy(self, held: _State, call: st.Call) -> None:
        """Each place that the call destroys: a later use of it is CE2406. A place that
        `check_destroys` refuses gives no second error."""
        site = call_of(call)
        if site is None:
            return
        for place in destroyed_by(site, self.destroys):
            if lasts(place, self.addresses) is None:
                for each in (place, *through(place, self.addresses)):
                    self.ended(held, each, (site, place))

    def ended(self, held: _State, place: p.Place,
              call: tuple[CallSite, p.Place]) -> None:
        root = p.root_of(place)
        if not isinstance(root, p.Local):
            return
        mark = self.event(_Event(er.ERR.CE2406.code, call[0].span, None, None, self.now,
                                 place, call))
        held[root.id.index] = frozenset({mark}) | (
            frozenset() if place == root else held.get(root.id.index, frozenset({_HELD})))

    def event(self, event: _Event) -> int:
        span = event.span
        key = (event.code, span.line, span.col, span.end_line, span.end_col, event.method,
               event.place)
        known = self.keys.get(key)
        if known is None:
            known = self.keys[key] = len(self.events)
            self.events.append(event)
        return known

    def used(self, held: _State, place: p.Place, span: Span, how: str = "read",
             dropped: bool = False) -> None:
        """A use of `place` at `span`: a fault for the first event of a path that reaches
        it. A drop (`dropped`) meets no `destroy`."""
        root = p.root_of(place)
        if not isinstance(root, p.Local) or not self.report:
            return
        event = min(self.reached(held, root.id, place, dropped), default=None,
                    key=lambda each: (each.span.line, each.span.col))
        if event is not None:
            self.fault(event, root.id, span, how)

    def reached(self, held: _State, local: LocalId, place: p.Place,
                dropped: bool) -> Iterator[_Event]:
        """The events of `local` that a use of `place` meets: each move, and each `destroy` of
        a place that overlaps it, unless `place` is `dropped`."""
        for mark in held.get(local.index, ()):
            if mark == _HELD:
                continue
            event = self.events[mark]
            if event.place is None or not dropped and overlaps(event.place, place):
                yield event

    def fault(self, event: _Event, local: LocalId, span: Span, how: str,
              holder: Optional[p.Place] = None) -> None:
        key = (local, span.line, span.col, span.end_line, span.end_col)
        if key in self.seen:
            return
        self.seen.add(key)
        self.faults.append(MoveFault(event.code, span, event.span, local, event.method,
                                     event.statement, how, event.at != self.now,
                                     event.place, holder, event.call))


#: The row of each class in the dataflow of the moves (`_Moves.through`).
MOVES: Mapping[type, Callable[..., None]] = {
    st.Assign: _Moves.assign, st.Call: _Moves.call, st.Drop: _Moves.drop,
    st.DropIfSet: _Moves.drop, st.StorageLive: _Moves.storage, st.StorageDead: _Moves.storage,
    st.BeginBorrow: none, tm.SwitchInt: _Moves.switch, tm.Trap: _Moves.trap,
    tm.Goto: none, tm.Choice: none, tm.Return: none, tm.Unreachable: none,
}
