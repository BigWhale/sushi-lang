"""Per-variable borrow state, keyed by the `LocalId` of the local (docs/design/ir.md 7.2),
or by the symbol of the global of a `var`.

A hidden local has no source name, so every fact is keyed by the id, and an owner or a
binding that a fact names is a `LocalId` too. `name` is the source name, for a
diagnostic.

Three borrow flags, separate because their ESCAPES differ and the escape is what the
diagnostic has to name: a `is_borrowed_binding` view is a private deep copy, so a write
is merely lost (CE2414, clone-mutate-store-back); an `is_let_borrow` shares the owner's
DATA, so a reallocating write double-frees it (CE2426, #344, write to the owner instead);
an `is_borrow_param` is a shallow copy aliasing the caller's heap (CE2421 / CE2422, #326,
redeclare `poke`). `is_method_receiver` narrows the last to `self` for the same reason.
`is_let_borrow` is NOT a non-empty `borrows_from` -- a binding out of a temporary records
no owner name and is still one. `is_lent_iterator` marks a let-borrow that holds a lent
iterator (#1259): it borrows its owners and OWNS its value, so a write through it (a
`poke`, an in-place walk) is legal, and it is destroyed at scope exit. `borrows_from` is a SET of owners: each one is frozen
while the binding lives, and CE2412 names the one that changed.

Every span here is the SECOND location of a relational diagnostic; without it the tier-3
ladder renders a use-after-move with no move. `invalidated_at` is set rather than
reported, which is what makes CE2412 a non-lexical lifetime rather than a ban.

The borrows of the statement (`statement_borrows`) clear per statement; each one holds
its field place (`places_overlap`), so a borrow of one field is no borrow of a sibling.
`binding_borrows` does not: it sits on the OWNER and lives to the end of the lexical
scope, so `check_block` releases it, not `clear_borrows`.

`owns_no_heap` is option B, on the BINDING rather than the type because
`BuiltinType.STRING` is an enum member with nowhere to put a flag -- do not "fix" it with
a string subtype. Re-derived on every rebind, never inherited.
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Callable, Iterable, NamedTuple, Optional
from dataclasses import dataclass, field

from sushi_lang.semantics.typesys import ReferenceType, Type
from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.monomorphize.unroll import WrittenLet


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

    from .calls import ChangedRead

    #: The key of a state: a local, or the symbol of the global of a `var`. A temporary
    #: owns what a view reads too, and it has no state.
    Owner: TypeAlias = LocalId | str | TemporaryOwner


def places_overlap(one: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """Do two field places under one owner overlap? A field path that is not a prefix of
    the other is a sibling. The one place rule of the pass (`reads.field_path`); SLIR has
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

    def then(self, part: Place) -> Place:
        """The place `part` under this place."""
        return Place(self.steps + part.steps, part.exact) if self.exact else self

    def seen_from(self, base: Place) -> Optional[Place]:
        """A change of this place, as a place under a binding that reads `base`: the steps
        after `base`, or the whole when the change holds `base` or when `base` is not exact.
        None when the two are siblings."""
        if not places_overlap(self.steps, base.steps):
            return None
        if not base.exact or len(self.steps) < len(base.steps):
            return Place()
        return Place(self.steps[len(base.steps):], self.exact)

    def can_move_storage_of(self, walked: Place, moves_storage: bool) -> bool:
        """Can a change here move or free the storage of the container `walked`? A change of
        an element does not, and a change of the container itself does when it moves
        storage."""
        if not places_overlap(self.steps, walked.steps):
            return False
        if not walked.exact or len(self.steps) < len(walked.steps):
            return True
        return len(self.steps) == len(walked.steps) and (moves_storage or not self.exact)


class HeldPlace(NamedTuple):
    """A place that a binding reads out of."""
    owner: Owner
    place: Place


class HeldBorrow(NamedTuple):
    """One borrow of an owner for the statement: its field place (empty for the whole
    owner), its mode and its span. `call` is the call that takes it, for a marked argument of
    the call and for its receiver. The borrow of a read-only receiver (`by_receiver`) ends
    when the call returns (`borrows.end_receiver_borrow`)."""
    path: tuple[str, ...]
    is_poke: bool
    span: Optional[Span]
    call: Optional[ShirId] = None
    by_receiver: bool = False


class OwnerChange(NamedTuple):
    """One change of an owner while a call or a join reads its operands: the owner, the
    span of the change, what the change was (`calls.check_interp`), whether it moved
    the owner, and the field path under the owner that it writes (`reads.field_path`;
    empty for the whole owner). `call` is the call that borrows the owner to change it, as in
    `HeldBorrow`."""
    owner: Owner
    span: Optional[Span]
    what: str
    is_move: bool = False
    path: tuple[str, ...] = ()
    through: Optional[OwnerChange] = None   # the write of a reference into the owner
    call: Optional[ShirId] = None

    @property
    def fault(self) -> int:
        """The identity of the write: the changes that one write makes are one fault."""
        return id(self.through or self)

    def reaches(self, owner: Owner, path: tuple[str, ...]) -> bool:
        """Does the change write the storage at `path` under `owner`? A field path that is
        not a prefix of the other is a sibling, and a write of one is no change of the
        other."""
        return self.owner == owner and places_overlap(path, self.path)


@dataclass
class ChangeReport:
    """What the log of an expression holds for one change (`calls.logged_changes`): each read
    that the change reaches (`calls.ChangedRead`), and each later use of an owner that the
    change moved, as the function that reports it. One change is one fault, so a use after
    the move has an error only when the change reaches no read."""
    reads: list[ChangedRead] = field(default_factory=list)
    uses_after_move: list[Callable[[], None]] = field(default_factory=list)


class ChangeCause(NamedTuple):
    """What ended a binding: the owner that changed and what the change was. `rebound_at` is
    the rebind whose value made the change (`statements._keep_the_change_of_the_value`)."""
    owner: Owner
    what: str
    rebound_at: Optional[Span] = None


@dataclass
class BorrowState:
    """Tracks the borrow state of a single variable."""
    name: str
    local: Optional[Owner] = None       # the key of the state
    var_type: Optional[Type] = None
    statement_borrows: list[HeldBorrow] = field(default_factory=list)
    is_moved: bool = False              # moved on some path
    is_moved_on_every_path: bool = False
    # A by-value parameter that owns holds the value of the caller until a rebind: it is
    # moved for the exits, on some path and on every path (docs/design/ir.md 7.9).
    holds_caller_value: bool = False
    holds_caller_value_on_every_path: bool = False
    is_destroyed: bool = False          # released by an explicit `.destroy()`
    is_argv_view: bool = False          # main's `string[] args`; moving it frees argv
    is_borrowed_binding: bool = False
    is_let_borrow: bool = False
    is_let_reference: bool = False      # a `let peek` or a `let poke`
    is_borrow_param: bool = False
    is_capture: bool = False            # a capture, in the body of the lambda
    is_method_receiver: bool = False
    is_method_param: bool = False       # CE2422 names the callable: a method or a function
    owns_no_heap: bool = False
    bound_at_span: Optional[Span] = None      # where the binding was introduced
    declared_at_span: Optional[Span] = None   # where the variable was introduced
    moved_at_span: Optional[Span] = None      # where ownership was transferred away
    consumed_by_method: Optional[str] = None  # the `nom self` method that took it (R27)
    move_reported_by: Optional[Owner] = None  # the walk that reports it
    borrows_from: tuple[Owner, ...] = ()      # the root owners a `let`-borrow reads out of
    places: tuple[HeldPlace, ...] = ()        # the places under them that it reads out of
    # Of a `poke` reference: the bindings that a write through it does not reach.
    spares: frozenset[Owner] = frozenset()
    extra_owners: tuple[Owner, ...] = ()      # of a reference: the owners of the owner of its place
    # The temporaries that this binding reads out of, itself or through an owner.
    temporaries: tuple[TemporaryOwner, ...] = ()
    is_lent_iterator: bool = False            # a `let`-borrow that owns its iterator value
    lent_value: Optional[ShirExpr] = None        # the value a lent iterator `let` was bound to
    # The parameters that a lent iterator reads only through a clone (`iterators.copied_owners`).
    copies: frozenset[Owner] = frozenset()
    views_lent: bool = False    # a binder into a lent iterator that the match holds
    dies_with_the_loop: bool = False    # an item in storage that the iterator of a walk owns
    # Storage in the frame of the function (`frame_storage.py`): the storage that a reference
    # points at, and the storage that the value of the name holds an address of.
    frame_place: Optional[Owner] = None
    frame_view: Optional[Owner] = None
    views_storage_of: Optional[ShirExpr] = None  # a direct walk: the container it walks
    # A bare foreach item: the owner of its container and the field place under it.
    held_place: Optional[tuple[Owner, tuple[str, ...]]] = None
    covered_by: Optional[Owner] = None        # the walk whose freeze covers this one
    invalidated_at: Optional[Span] = None     # where that owner changed or was released
    invalidated_by: tuple = ()                # the `ChangeCause`, empty with no change
    change_is_reported: bool = False          # a fact of the body, and not of one path
    # The first change that names an owner, since the start of the last rebind.
    named_change: Optional[OwnerChange] = None
    # A tuple per entry, not a set: `Span` is an unfrozen dataclass and so unhashable.
    binding_borrows: list = field(default_factory=list)
    # The `let` as written in an `expand` body, when this is one of its copies (#1022).
    written: Optional[WrittenLet] = None

    def lend_for_write(self) -> None:
        """A `poke` borrow can store any value in the variable, so a literal it was bound
        to no longer answers for it (`owns_no_heap`, #1594)."""
        self.owns_no_heap = False

    @property
    def is_borrowed(self) -> bool:
        """Returns True if variable has any active borrows."""
        return bool(self.statement_borrows)

    @property
    def first_borrow_span(self) -> Optional[Span]:
        """The span of the first borrow of the statement, or None."""
        return self.statement_borrows[0].span if self.statement_borrows else None

    @property
    def lends_its_owners(self) -> bool:
        """Does a view out of this binding freeze the owners of the binding too? A view out
        of any other binding freezes the binding only, and a change that ends the binding
        goes on to the view (`writes._end_the_views_of`)."""
        return self.is_let_borrow and not self.is_lent_iterator


def is_poke_reference(state: Optional[BorrowState]) -> bool:
    """Whether `state` is a `poke` parameter or a `poke` binding: a store through it reaches
    the storage of its owner."""
    return (state is not None and isinstance(state.var_type, ReferenceType)
            and state.var_type.is_poke())


def fresh_temporary(borrow_state: dict[Owner, BorrowState],
                    owners: Iterable[Owner]) -> Optional[ShirExpr]:
    """The first temporary of `owners` that this statement makes, or None. A temporary that a
    binding holds (the binder of a `match`, the item of a `foreach`) lives as long as the
    binding does."""
    return next((owner.value for owner in owners if isinstance(owner, TemporaryOwner)
                 and not any(owner in state.temporaries for state in borrow_state.values())),
                None)


def record_owners(borrow_state: dict[Owner, BorrowState], binding: BorrowState,
                  owners: Iterable[Owner], span: Optional[Span],
                  frame: list[tuple[Owner, Owner]],
                  places: Iterable[HeldPlace] = ()) -> None:
    """Freeze each owner that `binding` reads out of, until `frame` is released.

    The one writer of `borrows_from`, of `temporaries` and of the owner's `binding_borrows`.
    A temporary and the temporaries of an owner go to `temporaries`: SLIR makes no region from
    them. Any other owner with no state is not recorded. `places` are the known places under the owners; an owner
    with none there is read as a whole.
    """
    if binding.local is None:
        return
    places = tuple(places)
    for owner in owners:
        owner_state = borrow_state.get(owner)
        found = ((owner,) if isinstance(owner, TemporaryOwner)
                 else () if owner_state is None else owner_state.temporaries)
        binding.temporaries = tuple(dict.fromkeys((*binding.temporaries, *found)))
        if owner_state is None:
            continue
        known = tuple(held for held in places if held.owner == owner)
        binding.places += known or (HeldPlace(owner, Place()),)
        if owner in binding.borrows_from:
            continue
        binding.borrows_from = (*binding.borrows_from, owner)
        owner_state.binding_borrows.append((binding.local, span))
        frame.append((owner, binding.local))
