"""Per-variable borrow state, keyed by the `LocalId` of the local (docs/design/ir.md 7.2),
or by the symbol of the global of a `var`.

A hidden local has no source name, so every fact is keyed by the id, and an owner or a
binding that a fact names is a `LocalId` too. `name` is the source name, for a
diagnostic.

The kind of the binding is ONE field, `kind` (`kinds.py`): each question that the pass
asks of a kind is a column of its row, read through `kinds.row_of`. `borrows_from` is a SET
of owners, and `places` the places under them that the binding reads. It is not the kind: a
binding out of a temporary records no owner name.

The state holds facts of one place in the source, and no order of events: whether a change
of an owner reaches a live view, and whether a use comes after a move, are the checks on
SLIR (`slir/borrowck/`). Every
span here is the SECOND location of a relational diagnostic.

The borrows of the statement (`statement_borrows`, `ended_pokes`) clear per statement; each
one holds its field place (`places_overlap`), so a borrow of one field is no borrow of a
sibling.

`owns_no_heap` is option B, on the BINDING rather than the type because
`BuiltinType.STRING` is an enum member with nowhere to put a flag -- do not "fix" it with
a string subtype. Re-derived on every rebind, never inherited.
"""

from __future__ import annotations
import itertools
from typing import TYPE_CHECKING, Iterable, NamedTuple, Optional
from dataclasses import dataclass, field

from sushi_lang.semantics.typesys import Type
from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.monomorphize.unroll import WrittenLet
from sushi_lang.semantics.generics.unify import without_captures

from .kinds import BindingKind


@dataclass(frozen=True)
class TemporaryOwner:
    """A temporary that a view reads out of. It has no state and no name: it is freed at the
    end of its statement, so no source of a function and no owner of a `let` is one."""
    shir_id: ShirId
    value: ShirExpr = field(compare=False, repr=False)


if TYPE_CHECKING:
    from typing import TypeAlias

    from sushi_lang.semantics.shir.exprs import ShirExpr
    from sushi_lang.semantics.shir.ids import LocalId, ShirId

    #: The key of a state: a local, or the symbol of the global of a `var`. A temporary
    #: owns what a view reads too, and it has no state.
    Owner: TypeAlias = LocalId | str | TemporaryOwner


def places_overlap(one: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """Do two field places under one owner overlap? A field path that is not a prefix of
    the other is a sibling. The one place rule of the pass (`Place.fields`); SLIR has
    the same rule (`slir.verify_flow.overlaps`)."""
    shorter = min(len(one), len(other))
    return one[:shorter] == other[:shorter]


#: The step of a place at an element: two indexes can name one slot.
ANY_SLOT = "[]"


class Place(NamedTuple):
    """A place under its owner: each field, each element (`ANY_SLOT`) and each slot of a
    pattern, from the owner out. It is not `exact` when a step has no name (a call): it is
    then any part of what the steps name."""
    steps: tuple[str, ...] = ()
    exact: bool = False

    @property
    def fields(self) -> tuple[str, ...]:
        """The names of the fields from the owner out, to the first element step: the place
        of a change (`OwnerChange.reaches`)."""
        return tuple(itertools.takewhile(lambda step: step != ANY_SLOT, self.steps))

    def then(self, part: Place) -> Place:
        """The place `part` under this place."""
        return Place(self.steps + part.steps, part.exact) if self.exact else self


class HeldPlace(NamedTuple):
    """A place that a binding reads out of."""
    owner: Owner
    place: Place


class HeldBorrow(NamedTuple):
    """One borrow of an owner for the statement: its field place (empty for the whole
    owner), its mode and its span. `call` is the call that takes it, for a marked argument of
    the call and for its receiver. The borrow of a read-only receiver (`by_receiver`) ends
    when the call returns (`borrows.end_receiver_borrow`), and so does the `poke` of a marked
    argument (`ends_with_the_call`), which the statement keeps as a change
    (`BorrowState.ended_pokes`). The `poke` of a receiver (`read_after_it`) is a change
    that ended when its call returned: a read of the owner by another call of the statement is
    no second borrow, and a later `poke` still is (CE2403)."""
    path: tuple[str, ...]
    is_poke: bool
    span: Optional[Span]
    call: Optional[ShirId] = None
    by_receiver: bool = False
    ends_with_the_call: bool = False
    read_after_it: bool = False


@dataclass
class BorrowState:
    """Tracks the borrow state of a single variable."""
    name: str
    local: Optional[Owner] = None       # the key of the state
    var_type: Optional[Type] = None
    statement_borrows: list[HeldBorrow] = field(default_factory=list)
    # The `poke` borrows of the statement whose call returned, and each write of a receiver by
    # a built-in method.
    ended_pokes: list[HeldBorrow] = field(default_factory=list)
    is_argv_view: bool = False          # main's `string[] args`; moving it frees argv
    kind: BindingKind = BindingKind.OWNED
    is_method_param: bool = False       # CE2422 names the callable: a method or a function
    owns_no_heap: bool = False
    # A consuming use took the value on some path to here, and no rebind since gave a new
    # one. A path fact of the walk (`flow.py`), joined by union.
    taken: bool = False
    bound_at_span: Optional[Span] = None      # where the binding was introduced
    declared_at_span: Optional[Span] = None   # where the variable was introduced
    borrows_from: tuple[Owner, ...] = ()      # the root owners a `let`-borrow reads out of
    places: tuple[HeldPlace, ...] = ()        # the places under them that it reads out of
    extra_owners: tuple[Owner, ...] = ()      # of a reference: the owners of the owner of its place
    # The temporaries that this binding reads out of, itself or through an owner.
    temporaries: tuple[TemporaryOwner, ...] = ()
    # A `let` of a view that has no loan: it reads only storage that the program keeps for its
    # whole run (`loans.record_let`). `names_a_constant`: a reference to a whole constant.
    reads_static: bool = False
    names_a_constant: bool = False
    lent_value: Optional[ShirExpr] = None        # the value a lent iterator `let` was bound to
    # The parameters that a lent iterator reads only through a clone (`loans.clone_copies`).
    copies: frozenset[Owner] = frozenset()
    # Storage in the frame of the function (`frame_storage.py`): the storage that a reference
    # points at, and the storage that the value of the name holds an address of.
    frame_place: Optional[Owner] = None
    frame_view: Optional[Owner] = None
    # The `let` as written in an `expand` body, when this is one of its copies (#1022).
    written: Optional[WrittenLet] = None

    def lend_for_write(self) -> None:
        """A `poke` borrow can store any value in the variable, so a literal it was bound
        to no longer answers for it (`owns_no_heap`, #1594), and a function value that it
        holds can have an environment (#1684)."""
        self.owns_no_heap = False
        if self.var_type is not None:
            self.var_type = without_captures(self.var_type)

    @property
    def is_borrowed(self) -> bool:
        """Returns True if variable has any active borrows."""
        return bool(self.statement_borrows)

    def poke_written_after(self, use: Optional[Span],
                           path: tuple[str, ...]) -> Optional[Span]:
        """The span of the first `poke` of the statement that the source writes after `use` and
        that overlaps the field place `path`, or None: an ended one, or the `poke` of a
        receiver, which the statement still holds."""
        if use is None:
            return None
        return next((held.span for held in (*self.ended_pokes, *self.statement_borrows)
                     if held.is_poke and held.span is not None and places_overlap(held.path, path)
                     and (held.span.line, held.span.col) >= (use.end_line, use.end_col)), None)

    @property
    def first_borrow_span(self) -> Optional[Span]:
        """The span of the first borrow of the statement, or None."""
        return self.statement_borrows[0].span if self.statement_borrows else None


def fresh_temporary(borrow_state: dict[Owner, BorrowState],
                    owners: Iterable[Owner]) -> Optional[ShirExpr]:
    """The first temporary of `owners` that this statement makes, or None. A temporary that a
    binding holds (the binder of a `match`, the item of a `foreach`) lives as long as the
    binding does."""
    return next((owner.value for owner in owners if isinstance(owner, TemporaryOwner)
                 and not any(owner in state.temporaries for state in borrow_state.values())),
                None)


def owners_of(loans: Iterable[HeldPlace]) -> tuple[Owner, ...]:
    """The owners of `loans`, each one time, in their order."""
    return tuple(dict.fromkeys(held.owner for held in loans))


def record_loans(borrow_state: dict[Owner, BorrowState], binding: BorrowState,
                 loans: tuple[HeldPlace, ...]) -> None:
    """Record each owner that `binding` reads out of (`loans.loans_of`).

    The one writer of `borrows_from`, of `places` and of `temporaries`. A temporary and the
    temporaries of an owner go to `temporaries`: SLIR makes no region from them. Any other
    owner with no state is not recorded.
    """
    if binding.local is None:
        return
    for owner in owners_of(loans):
        owner_state = borrow_state.get(owner)
        found = ((owner,) if isinstance(owner, TemporaryOwner)
                 else () if owner_state is None else owner_state.temporaries)
        binding.temporaries = tuple(dict.fromkeys((*binding.temporaries, *found)))
        if owner_state is None:
            continue
        binding.places += tuple(held for held in loans if held.owner == owner)
        if owner not in binding.borrows_from:
            binding.borrows_from = (*binding.borrows_from, owner)
