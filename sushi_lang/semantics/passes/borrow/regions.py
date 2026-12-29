"""The borrow region of a view (docs/design/ir.md 7.9, 8.6): the one writer of the region row.

A `let` that borrows (a `REJECT` row at its value) makes a view. `record_loans` gives the
owner set of the view at the `let`. When the walk of the body ends with no error,
`write_regions` writes one row for each view: the owner set, and the statements of the LAST
uses of the view. A last use is a statement that uses the view, after which no path uses it
again. The region ends there, and not at the end of the scope of the view, because a change
of an owner after the last use is legal.

The statements are read backwards from the end of the block of the view. A use in a loop
that does not hold the `let` is a use of the whole loop: the next round can use the view
again. A path that leaves such a loop for good has its leaving ends in the loop
(`shir/value_ends.py`). The iterable of a loop is evaluated one time, so a view that no
round reads (`read_in_rounds`: a bound of a range, an argument of a call that answers a new
container) has its leaving end there, before the first round. A use in an arm of an `if` or a `match` gives the last uses of that
arm, and an arm with no use ends the region at its top (SLIR lowering). An arm that always
leaves the scope of the view has its own leaving ends, also when a later statement uses the
view (ir.md 7.9). A view that no statement uses ends its region at its `let`. A bare binder of
an owning payload makes a view too: its uses are read in its arm, and a binder that no
statement uses has no last use.
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Iterable, NamedTuple, Optional

from sushi_lang.semantics.ownership import Ownership
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.nodes import ShirBlock
from sushi_lang.semantics.shir.paths import terminates
from sushi_lang.semantics.shir.ownership import Loan, Region
from sushi_lang.semantics.shir.value_ends import (
    block_ends, held_parts, read_in_rounds, read_once, round_ends)
from sushi_lang.semantics.shir.walk import walk

from .kinds import row_of

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId, ShirId
    from sushi_lang.semantics.shir.ownership import OwnershipResults
    from sushi_lang.semantics.shir.typeck import TypeckResults

    from . import BorrowChecker
    from .state import BorrowState, HeldPlace, Owner


class View(NamedTuple):
    """A view of the body, kept until `write_regions`: its owners, the extra owners of a
    reference (`Region.extra_owners`), the statement `index` of `block` that declares it (-1:
    a binder of the arm `block`), and its loans under those owners."""
    owners: tuple[Owner, ...]
    extra_owners: tuple[Owner, ...]
    block: ShirBlock
    index: int
    loans: tuple[Loan, ...] = ()


def note_view(checker: 'BorrowChecker', node: s.Assign, state: 'BorrowState') -> None:
    """Keep the view that the `let` `node` makes (a `REJECT` row at its value), or the lent
    iterator that it holds, with its owners and its statement. A discovery round of a loop
    writes no row, and keeps nothing."""
    if ((checker.table().ownership_of(node.value.shir_id) is not Ownership.REJECT
            and not row_of(state).owns_value_and_borrows)
            or state.local is None or not checker.statement_at):
        return
    _keep(checker, state, *checker.statement_at[-1])


def note_part_view(checker: 'BorrowChecker', state: 'BorrowState') -> None:
    """Keep the view that a binder of a destructure of a borrowed value makes: its last
    uses are read after the destructure, the statement that the walk is in."""
    if state.local is None or not checker.statement_at:
        return
    _keep(checker, state, *checker.statement_at[-1])


def note_binder(checker: 'BorrowChecker', state: 'BorrowState', body: ShirBlock) -> None:
    """Keep the view that a bare binder of an owning payload makes, with its owners and the
    statements of its arm `body`."""
    if state.local is not None:
        _keep(checker, state, body, -1)


def _keep(checker: 'BorrowChecker', state: 'BorrowState', block: ShirBlock, index: int) -> None:
    from .iterators import went_on
    from .loans import loan_closure

    def counts(view: 'BorrowState', owner: 'Owner') -> bool:
        return owner not in view.copies and not went_on(checker, owner)

    def behind(owner: 'Owner') -> Optional[tuple[tuple[HeldPlace, ...], bool]]:
        view = checker.borrow_state.get(owner)
        if view is None or not view.places:
            return None
        return (tuple(held for held in view.places if counts(view, held.owner)),
                row_of(view).owns_value_and_borrows)

    owners = tuple(owner for owner in state.borrows_from if counts(state, owner))
    loans = tuple(Loan(held.owner, held.place.steps, held.place.exact)
                  for held in loan_closure(
                      (held for held in state.places if held.owner in owners), behind)
                  if counts(state, held.owner))
    checker.views.setdefault(state.local, View(owners, state.extra_owners, block, index, loans))


def write_regions(views: dict[LocalId, View], table: OwnershipResults,
                  calls: Optional[TypeckResults]) -> None:
    """One region row for each view of the body, in `table`. `calls` says which call of
    the body never returns: an arm that ends in one leaves, as an arm with a `return`."""
    for view, kept in views.items():
        until = set(last_uses(kept.block, kept.index, view))
        leaving = _leaving_ends(kept.block.statements[kept.index + 1:], view, kept.owners, table,
                                calls, later=False) - until
        table.record_region(view, Region(kept.owners, tuple(sorted(until | leaving)), leaving,
                                         kept.extra_owners))
        table.record_loans(view, kept.loans)


def last_uses(block: ShirBlock, index: int, view: LocalId) -> tuple[ShirId, ...]:
    """The statements of the last uses of `view`, which the statement `index` of `block`
    declares, or which a binder of the arm `block` declares (`index` -1): a binder that no
    statement uses has none."""
    anchors, _ = _scan(block.statements[index + 1:], view)
    if anchors or index < 0:
        return tuple(sorted(anchors))
    return (block.statements[index].shir_id,)


def _scan(statements: Iterable[s.ShirStmt], view: LocalId) -> tuple[set[ShirId], bool]:
    """The last uses of `view` in `statements`, and whether one of them uses it."""
    anchors: set[ShirId] = set()
    used = False
    for stmt in reversed(list(statements)):
        if not _uses(stmt, view):
            continue
        if not used:
            anchors |= _last_in(stmt, view)
        used = True
    return anchors, used


def _last_in(stmt: s.ShirStmt, view: LocalId) -> set[ShirId]:
    """The last uses in a statement that no later statement follows with a use: the last
    uses of each arm of a branch, else the statement itself."""
    found: set[ShirId] = set()
    for arm in _arms(stmt):
        found |= _scan(arm.statements, view)[0]
    return found or {stmt.shir_id}


def _arms(stmt: s.ShirStmt) -> list[ShirBlock]:
    if isinstance(stmt, s.If):
        return [stmt.then] + ([stmt.otherwise] if stmt.otherwise is not None else [])
    if isinstance(stmt, s.Match):
        return [arm.body for arm in stmt.arms]
    return []


def _leaving_ends(statements: Iterable[s.ShirStmt], view: LocalId, owners: tuple[Owner, ...],
                  table: OwnershipResults, calls: Optional[TypeckResults], *,
                  later: bool) -> frozenset[ShirId]:
    """The leaving ends of `view`, a view of `owners`, in `statements` (ir.md 7.9). `later`
    says whether a statement after them uses the view. A `break` and a `continue` of this walk
    leave a loop that holds the view."""
    def reads(node: object) -> bool:
        return _uses(node, view)

    def each_round(loop: s.Loop) -> bool:
        return _read_each_round(loop, view, owners, table, calls)

    found: set[ShirId] = set()
    for stmt in reversed(list(statements)):
        for arm in _arms(stmt):
            if terminates(arm, leaves_round=True, calls=calls):
                found |= block_ends(arm, reads, calls, each_round)
            else:
                found |= _leaving_ends(arm.statements, view, owners, table, calls, later=later)
        used_here = reads(stmt)
        if isinstance(stmt, s.Loop) and (used_here or later):
            once = read_once(stmt, later, reads, each_round)
            found |= (round_ends(stmt, later, reads, calls, each_round) if once is None
                      else {once})
        later = later or used_here
    return frozenset(found)


def _uses(node: object, view: LocalId) -> bool:
    return any(isinstance(value, e.LocalRef) and value.local == view
               for _path, value in walk(node, ""))


def _read_each_round(loop: s.Loop, view: LocalId, owners: tuple[Owner, ...],
                     table: OwnershipResults, calls: Optional[TypeckResults]) -> bool:
    """Whether each round of `loop` can read `view`, a view of `owners`, in its source: a
    value that a round reads (`read_in_rounds`) is the view, or holds it."""
    if calls is None or not isinstance(loop.source, s.Items):
        return _uses(loop.source, view)
    read = list(read_in_rounds(loop, calls, table, owners))
    while read:
        value = read.pop()
        if isinstance(value, e.LocalRef) and value.local == view:
            return True
        read.extend(held_parts(value, calls, table, owners))
    return False
