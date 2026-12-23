"""Where the paths of a loop or a block read a value for the last time (docs/design/ir.md
7.9, 8.6).

A value is live at a point when a path from the point reads it. A loop that reads a value
goes back to its header, so the value is live on each path to the next round. A `break`, a
`return` or a call that never returns leaves the loop, and from there only the statements
after the loop can read the value (after a `return`, none). ONE question for two readers:
the region row of a view (`passes/borrow/regions.py`), and the region of a temporary view
that a loop statement holds (`slir/lower_control.py`).

`round_ends` gives the nodes where the value stops being live in the rounds of a loop, and
`block_ends` those of a block that always leaves the scope of the value:

- the block of an arm, or of the body of a loop: at its top;
- an `If` with no `else`: on the edge that skips its block;
- any other statement: after it, because it is the last read. For a loop, that is on each
  path that leaves it;
- the source of a walk or of a counted loop: after its evaluation, before the first round,
  when only the part that runs one time reads the value (`read_once`).

The value is live before such a node on every path, so the paths that meet agree.

`read_in_rounds` says which values of the source each round reads, and `held_parts` which
parts of a value stay in it. The clone of a lent iterator holds a view only when it reads an
owner of the view (`clone_owners_of`). A new value that owns its storage holds no part: each
part that goes into it is a consuming use, and `borrow` refuses the consuming use of a view
(CE2411).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Optional, TypeAlias

from sushi_lang.semantics.borrowed_return import call_sources
from sushi_lang.semantics.generics.iterators import SPLIT, TWO_SOURCE_ADAPTERS
from sushi_lang.semantics.method_effects import answers_view, can_answer_the_payload
from sushi_lang.semantics.ownership import Ownership
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.shir.ids import ShirId
from sushi_lang.semantics.shir.loop_kind import CountedRange, Cursor, HashMapCursor
from sushi_lang.semantics.shir.nodes import ShirBlock
from sushi_lang.semantics.shir.paths import terminates

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ownership import Owner, OwnershipResults
    from sushi_lang.semantics.shir.typeck import TypeckResults

#: Whether a node, or the source of a loop, reads the value.
Reads: TypeAlias = Callable[[object], bool]


#: Whether each round of a loop reads the value in its source.
EachRound: TypeAlias = Callable[[s.Loop], bool]


def held_parts(value: e.ShirExpr, typeck: TypeckResults,
               ownership: OwnershipResults,
               owners: Optional[tuple[Owner, ...]] = None) -> tuple[e.ShirExpr, ...]:
    """The parts of `value` that it still reads after its evaluation: the base of a place, the
    sources of the answer of a call with a `peek` return, the receiver of a call that answers
    a view, and each input of a lent iterator. Empty for any other value, which is new, and for
    the clone of a lent iterator that reads the storage of no owner in `owners`, the owners of
    the view that the caller asks about (None: of no owner at all)."""
    if isinstance(value, (e.Field, e.Index, e.Slice)):
        return (value.base,)
    if isinstance(value, (e.Borrow, e.Take)):
        return (value.place,)
    if isinstance(value, e.Try):
        return (value.inner,)
    if not isinstance(value, e.Call):
        return ()
    if typeck.sources_of(value.shir_id) is not None:
        return tuple(source for _position, source in call_sources(typeck, value))
    resolved = typeck.callee_of(value.shir_id)
    if resolved is None or not isinstance(resolved.callee, Builtin):
        return ()
    callee = resolved.callee
    cloned = ownership.clone_owners_of(value.shir_id)
    if cloned is not None and not (cloned if owners is None else set(cloned) & set(owners)):
        return ()
    if ownership.lent_of(value.shir_id):
        second = (callee.method.name in TWO_SOURCE_ADAPTERS or callee.method.name == SPLIT
                  or can_answer_the_payload(callee.method))
        return (callee.recv, *((arg.value for arg in value.args) if second else ()))
    if (answers_view(callee.method)
            or ownership.ownership_of(callee.recv.shir_id) is Ownership.REJECT):
        return (callee.recv,)
    return ()


def read_in_rounds(loop: s.Loop, typeck: TypeckResults,
                   ownership: OwnershipResults,
                   owners: Optional[tuple[Owner, ...]] = None) -> tuple[e.ShirExpr, ...]:
    """The values in the source of `loop` that each round reads: the condition of a `while`,
    the container of a direct walk, the place of a walk in place, and what an iterator of the
    loop holds (`held_parts`, for a view of `owners`). The bounds of a range are copies, and
    so is a place that the loop takes."""
    source = loop.source
    if not isinstance(source, s.Items):
        return (source.cond,)
    kind = typeck.loop_kind_of(loop.shir_id)
    iterable = source.iterable
    if isinstance(kind, CountedRange):
        return ()
    if isinstance(kind, (Cursor, HashMapCursor)):
        resolved = typeck.callee_of(iterable.shir_id)
        return ((resolved.callee.recv,) if resolved is not None
                and isinstance(resolved.callee, Builtin) else (iterable,))
    if ownership.in_place_of(loop.shir_id):
        return (iterable,)
    if isinstance(iterable, (e.LocalRef, e.Field, e.Index)):
        return ()
    return held_parts(iterable, typeck, ownership, owners)


def read_once(loop: s.Loop, later: bool, reads: Reads,
              each_round: EachRound) -> Optional[ShirId]:
    """The iterable of `loop`, when its one evaluation is the last read of the value: no round
    reads the value (`each_round` of the loop, `reads` of the body), and no statement after
    the loop does (`later`). None for any other loop."""
    source = loop.source
    if (later or not isinstance(source, s.Items) or not reads(source)
            or each_round(loop) or reads(loop.body)):
        return None
    return source.iterable.shir_id


def round_ends(loop: s.Loop, later: bool, reads: Reads, calls: Optional[TypeckResults],
               each_round: Optional[EachRound] = None) -> frozenset[ShirId]:
    """The ends inside `loop` of a value that is live at its header. `later` says whether a
    statement after the loop can read the value. `calls` says which call never returns.
    `each_round` says whether each round of a loop reads the value in its source; with None,
    a value that the source reads is read in each round."""
    walk = _Walk(reads, calls, each_round or (lambda each: reads(each.source)))
    walk.rounds(loop, later)
    return frozenset(walk.ends)


def block_ends(block: ShirBlock, reads: Reads, calls: Optional[TypeckResults],
               each_round: Optional[EachRound] = None) -> frozenset[ShirId]:
    """The ends in `block` of a value that is live before it and dead on each path out of
    it: a `break` and a `continue` of the block leave a loop that holds the value."""
    walk = _Walk(reads, calls, each_round or (lambda each: reads(each.source)))
    walk.body(block, False, _Exits(False, False))
    return frozenset(walk.ends)


@dataclass(frozen=True, slots=True)
class _Exits:
    """Whether the value is live where a `break` and a `continue` go."""
    at_break: bool
    at_continue: bool


@dataclass(slots=True)
class _Walk:
    """The walk against the order of the statements. Each method answers whether the value
    is live before its node, from whether it is live after it (`later`)."""
    reads: Reads
    calls: Optional[TypeckResults]
    each_round: EachRound
    ends: set[ShirId] = field(default_factory=set)

    def rounds(self, loop: s.Loop, later: bool) -> None:
        self.body(loop.body, True, _Exits(later, True))

    def body(self, block: ShirBlock, later: bool, exits: _Exits) -> None:
        """A block that the value is live before."""
        if not self._block(block, later, exits):
            self.ends.add(block.shir_id)

    def _block(self, block: ShirBlock, later: bool, exits: _Exits) -> bool:
        for statement in reversed(block.statements):
            later = self._statement(statement, later, exits)
        return later

    def _statement(self, stmt: s.ShirStmt, later: bool, exits: _Exits) -> bool:
        if isinstance(stmt, s.Break):
            return exits.at_break
        if isinstance(stmt, s.Continue):
            return exits.at_continue
        if isinstance(stmt, s.If):
            arms = [stmt.then] + ([stmt.otherwise] if stmt.otherwise is not None else [])
            return self._branch(stmt, self.reads(stmt.cond), arms, later, exits)
        if isinstance(stmt, s.Match):
            return self._branch(stmt, self.reads(stmt.scrutinee),
                                [arm.body for arm in stmt.arms], later, exits)
        if isinstance(stmt, s.ExprStmt) and terminates(stmt, calls=self.calls):
            later = False
        if isinstance(stmt, s.Return):
            later = False
        reads = self.reads(stmt)
        if reads and not later:
            self.ends.add(stmt.shir_id)
        if isinstance(stmt, s.Loop) and (reads or later):
            once = read_once(stmt, later, self.reads, self.each_round)
            if once is None:
                self.rounds(stmt, later)
            else:
                self.ends.add(once)
        return reads or later

    def _branch(self, stmt: s.If | s.Match, read: bool, arms: list[ShirBlock], later: bool,
                exits: _Exits) -> bool:
        """An `if` or a `match`, which reads the value in its condition or not (`read`)."""
        live = {arm.shir_id: self._block(arm, later, exits) for arm in arms}
        skips = isinstance(stmt, s.If) and stmt.otherwise is None
        in_an_arm = any(live.values()) or (skips and later)
        if not (read or in_an_arm):
            return False
        self.ends.update(arm for arm, is_live in live.items() if not is_live)
        if not in_an_arm or (skips and not later):
            self.ends.add(stmt.shir_id)
        return True
