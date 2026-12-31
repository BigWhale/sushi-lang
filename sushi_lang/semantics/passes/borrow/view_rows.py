"""The `Loan` rows of the views of a body: each view is kept where the pass meets it first, and
`write_loans` writes the rows at the end (docs/design/ir.md 7.9)."""

from __future__ import annotations
from typing import NamedTuple, Optional, TYPE_CHECKING

from sushi_lang.semantics.ownership import Ownership
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.ownership import Loan

from .iterator_calls import went_on
from .kinds import row_of
from .loans import loan_closure
from .state import HeldPlace

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId
    from sushi_lang.semantics.shir.ownership import OwnershipResults

    from . import BorrowChecker
    from .state import BorrowState, Owner


class View(NamedTuple):
    """A view of the body, kept until `write_loans`: its loans, through each view that it
    reads out of (`loan_closure`), and the extra owners of a reference."""
    loans: tuple[Loan, ...]
    extra_owners: tuple['Owner', ...]


def note_view(checker: 'BorrowChecker', node: s.Assign, state: 'BorrowState') -> None:
    """Keep the view that the `let` `node` makes (a `REJECT` row at its value), or the lent
    iterator that it holds. The first walk of the `let` gives the loans."""
    if (checker.table().ownership_of(node.value.shir_id) is not Ownership.REJECT
            and not row_of(state).owns_value_and_borrows):
        return
    keep_view(checker, state)


def keep_view(checker: 'BorrowChecker', state: 'BorrowState') -> None:
    """Keep the view that a binder makes: a binder of a destructure of a borrowed value, a bare
    binder of an owning payload, or a reference. In a loop, the first walk of the binder gives
    its loans (docs/design/ir.md 7.9)."""
    if state.local is None:
        return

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
    checker.views.setdefault(state.local, View(loans, state.extra_owners))


def write_loans(views: dict['LocalId', View], table: 'OwnershipResults') -> None:
    """The `Loan` rows of each view of the body, in `table`."""
    for view, kept in views.items():
        table.record_loans(view, kept.loans, kept.extra_owners)
