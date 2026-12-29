"""The kind of a binding, and the ONE table of what each kind is.

A binding has one `BindingKind`, which the pass sets where it declares the binding. Each
question that the pass asks of a kind is a column of `KindRow`, and code outside this
file reads a kind only through `row_of`. A new kind is one row; a new question is one
column, with a value in each row (gate `tests/unit/test_borrow_kind_table_is_total.py`).

Two columns name a diagnostic row: `write_through` and `rebind_through` give the
`ReadOnlyReceiver` whose code refuses a write through the name and a rebind of it, and
`consume_notes` gives the `ConsumeNote` rows that can name the borrow at a CE2411. The
codes stay separate because each one has its own escape.
"""

from __future__ import annotations
import enum
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Optional

from sushi_lang.internals import errors as er
from sushi_lang.internals.errors.registry import ErrorMessage
from sushi_lang.internals.report import Span
from sushi_lang.semantics.typesys import ReferenceType

if TYPE_CHECKING:
    from .state import BorrowState


class BindingKind(enum.Enum):
    """What a name is, from where the pass declares it."""
    OWNED = enum.auto()             # a local, a `nom` parameter, a `nom` binder
    MATCH_BINDER = enum.auto()      # a bare binder of a pattern, a counted-range binder
    LENT_BINDER = enum.auto()       # a bare binder into a lent iterator that the match holds
    LOOP_ITEM = enum.auto()         # a bare item in storage that the iterator of a walk owns
    LET_VIEW = enum.auto()          # a `let` of a view, a binder of a borrowed destructure
    LENT_ITERATOR = enum.auto()     # a `let` or a `nom` binder that takes a lent iterator
    LENT_PARAM = enum.auto()        # a `nom Iterator@(T)` parameter
    LET_REFERENCE = enum.auto()     # a `let peek` or a `let poke`
    BORROW_PARAM = enum.auto()      # a parameter that is not `nom`, the binder of an `expand`
    REFERENCE_BINDER = enum.auto()  # a `peek` or `poke` binder of a pattern
    METHOD_RECEIVER = enum.auto()   # `self` of a method, when it is not `nom`
    CAPTURE = enum.auto()           # a capture, in the body of the lambda


class IteratorBorrows(enum.Enum):
    """What the iterator that a name holds or views borrows, when it can be lent
    (`iterators._owners_behind`)."""
    OWNERS = enum.auto()            # the owners of the name
    OWNERS_AND_VIEWS = enum.auto()  # the owners of the name, and what each view behind it borrows
    ITSELF = enum.auto()            # the name, unless the body can keep a clone of it
    NOTHING = enum.auto()           # nothing: a capture of a lent iterator is refused
    VIEWS = enum.auto()             # what each view behind the name borrows


@dataclass(frozen=True)
class ReadOnlyReceiver:
    """One kind of receiver that a write cannot reach through, as DATA."""
    code: ErrorMessage                                 # the registry entry (er.ERR.CExxxx)
    note_span: Callable[[BorrowState], Optional[Span]]  # where the kind was introduced
    note: str
    help: str


SELF_RECEIVER = ReadOnlyReceiver(
    code=er.ERR.CE2421,
    note_span=lambda state: state.declared_at_span,
    note="'{name}' is the receiver of a method on this type, a read-only borrow",
    help="the write ({what}) would land on the method's private copy of the "
         "receiver; declare the receiver mutable -- `(poke self, ...)` -- and "
         "the write reaches the caller, or return the new value and let "
         "the caller store it",
)
# A reference carries its full `ReferenceType` as `var_type`, so the question is answered
# here and nowhere else: the typecheck pass unwraps a reference at each mention.
PEEK_REFERENCE = ReadOnlyReceiver(
    code=er.ERR.CE2408,
    note_span=lambda state: state.declared_at_span,
    note="'{name}' is declared here as a read-only borrow",
    help="the write ({what}) would change the borrowed value through a read-only "
         "reference; declare it `poke` if the write must reach the owner{copy}",
)
BY_VALUE_PARAM = ReadOnlyReceiver(
    code=er.ERR.CE2422,
    note_span=lambda state: state.declared_at_span,
    note="'{name}' is declared here, as a by-value parameter of a {callable}",
    help="the write ({what}) would land on the {callable}'s private copy of the "
         "argument; declare the parameter `poke` if the {callable} must write "
         "through it{copy}",
)
# A binder is a private copy, so the write is only lost. The MODES come first in the help,
# because they are the escape that this binding has. `{escape}` and not `.clone()`: a type
# that owns a resource has no clone (CE2431).
PATTERN_BINDING = ReadOnlyReceiver(
    code=er.ERR.CE2414,
    note_span=lambda state: state.bound_at_span,
    note="'{name}' is bound here, as a read-only view",
    help="'{name}' is a view of the owner's value and not storage of its own, so "
         "the write ({what}) cannot stand; bind the payload `poke` to write "
         "through to the owner, or `nom` to take it where the match owns its "
         "scrutinee -- otherwise {escape}",
)
# A `let`-borrow shares the data of its owner, so a reallocating `.push()` frees the buffer
# of the owner two times (#344). CE2412 asks "may I change the OWNER while the binding
# lives?"; this asks "may I write THROUGH the binding?".
LET_BORROW = ReadOnlyReceiver(
    code=er.ERR.CE2426,
    note_span=lambda state: state.bound_at_span,
    note="'{name}' is bound here, borrowing storage its owner keeps",
    help="the write ({what}) reaches storage another value owns and still frees, so "
         "it is lost from the owner's view, a reallocating write frees the owner's "
         "buffer, and a rebind frees a value the owner still holds; write to the "
         "owner directly -- otherwise {escape}",
)

#: Each receiver of a write that is refused by the state of the name. CE2429 is not one: it
#: is refused by the shape of the receiver, before the state.
READONLY_RECEIVERS: tuple[ReadOnlyReceiver, ...] = (
    SELF_RECEIVER, PEEK_REFERENCE, BY_VALUE_PARAM, PATTERN_BINDING, LET_BORROW)


def _peek(state: BorrowState) -> Optional[ReadOnlyReceiver]:
    """A `peek` reference refuses a write through it and a rebind of it, in each kind."""
    ty = state.var_type
    return PEEK_REFERENCE if isinstance(ty, ReferenceType) and ty.is_peek() else None


def _view(receiver: ReadOnlyReceiver) -> Callable[[BorrowState], ReadOnlyReceiver]:
    """A name that is a view of the storage of another value: each write and each rebind is
    refused, because the store frees a value that the owner still holds."""
    return lambda state: _peek(state) or receiver


def _param(state: BorrowState) -> Optional[ReadOnlyReceiver]:
    """A by-value borrow writes a private copy. A `poke` reference writes the owner."""
    if isinstance(state.var_type, ReferenceType):
        return _peek(state)
    return BY_VALUE_PARAM


def _self(state: BorrowState) -> Optional[ReadOnlyReceiver]:
    """A `poke self` receiver is writable; a `peek self` receiver names its mode."""
    if isinstance(state.var_type, ReferenceType):
        return _peek(state)
    return SELF_RECEIVER


def _writable(_state: BorrowState) -> None:
    """The name owns its value: a write through it moves only its own cursor (#1259)."""
    return None


@dataclass(frozen=True)
class ConsumeNote:
    """One sentence that names a borrow at a CE2411, as DATA. A note whose span is missing
    falls through to the next one."""
    matches: Callable[[BorrowState], bool]
    note_span: Callable[[BorrowState], Optional[Span]]
    note: str


CAPTURED = ConsumeNote(
    matches=lambda state: state.declared_at_span is not None,
    note_span=lambda state: state.declared_at_span,
    note="the closure owns this value and still frees it",
)
BOUND = ConsumeNote(
    matches=lambda state: state.bound_at_span is not None,
    note_span=lambda state: state.bound_at_span,
    note="'{name}' borrows here, and the owner keeps the value",
)
DECLARED_REFERENCE = ConsumeNote(
    matches=lambda state: (isinstance(state.var_type, ReferenceType)
                           and state.declared_at_span is not None),
    note_span=lambda state: state.declared_at_span,
    note="'{name}' is declared here as a `{mode}` borrow of the caller's value",
)
# No span is necessary: the sentence still says something without a location.
RECEIVER = ConsumeNote(
    matches=lambda _state: True,
    note_span=lambda state: state.declared_at_span,
    note="'self' is the receiver of a method on this type, which borrows the caller's value",
)
PARAMETER = ConsumeNote(
    matches=lambda state: state.declared_at_span is not None,
    note_span=lambda state: state.declared_at_span,
    note="'{name}' is declared here, and a method parameter borrows the caller's value",
)


@dataclass(frozen=True)
class KindRow:
    """The answers of one kind. Each column is a fact of the place that declares the name."""
    # Does a view out of the name freeze the owners of the name too? A view out of any other
    # name freezes the name only.
    lends_its_owners: bool
    # The receiver whose code refuses a write THROUGH the name, and a REBIND of the name
    # (#590). None: legal. A name with storage of its own can be rebound.
    write_through: Callable[[BorrowState], Optional[ReadOnlyReceiver]]
    rebind_through: Callable[[BorrowState], Optional[ReadOnlyReceiver]]
    # Does the name own its value and borrow only its owners (a lent iterator, #1259)? The
    # end of its scope drops the value.
    owns_value_and_borrows: bool
    # Can a view out of the name leave the function? An item that the iterator of the loop
    # owns cannot.
    may_leave_function: bool
    # Is the name a `let` that reads storage its owners keep? It is one with no owner name
    # too: a view of a temporary records none.
    views_owner_storage: bool
    # Is a use of the name a use of a borrow (`Provenance.BORROWED`)?
    reads_a_borrow: bool
    # Is the name declared as a borrow, in a signature or a pattern? It never owns its value.
    declared_as_a_borrow: bool
    # Is a return of a view out of the name judged by the owners of the name? Each view kind
    # is: a view of the whole of it is another name for it (R1).
    judged_by_its_owners: bool
    # The sentences that can name the borrow at a CE2411, most specific first.
    consume_notes: tuple[ConsumeNote, ...]
    # Is the name `self`, so the escape of a write or a move is `poke self`?
    through_receiver: bool
    # Is the name read through the environment of a lambda, at its first use in the body?
    read_through_environment: bool
    iterator_borrows: IteratorBorrows
    # Is the name a lent iterator that borrows itself? The caller answers for its storage.
    borrows_itself: bool


_NOTES = (BOUND, DECLARED_REFERENCE)


def _binder(iterator_borrows: IteratorBorrows = IteratorBorrows.VIEWS, *,
            may_leave_function: bool = True) -> KindRow:
    """A bare binder of a pattern or of a walk: a read-only view of a part of its owner."""
    return KindRow(
        lends_its_owners=False, write_through=_view(PATTERN_BINDING),
        rebind_through=_view(PATTERN_BINDING), owns_value_and_borrows=False,
        may_leave_function=may_leave_function, views_owner_storage=False,
        reads_a_borrow=True, declared_as_a_borrow=False, judged_by_its_owners=True,
        consume_notes=_NOTES, through_receiver=False, read_through_environment=False,
        iterator_borrows=iterator_borrows, borrows_itself=False)


def _declared_borrow(write_through: Callable[[BorrowState], Optional[ReadOnlyReceiver]],
                     iterator_borrows: IteratorBorrows,
                     consume_notes: tuple[ConsumeNote, ...] = (*_NOTES, PARAMETER), *,
                     through_receiver: bool = False,
                     read_through_environment: bool = False,
                     judged_by_its_owners: bool = False) -> KindRow:
    """A name declared as a borrow of a value that another name owns."""
    return KindRow(
        lends_its_owners=False, write_through=write_through, rebind_through=_peek,
        owns_value_and_borrows=False, may_leave_function=True, views_owner_storage=False,
        reads_a_borrow=True, declared_as_a_borrow=True,
        judged_by_its_owners=judged_by_its_owners,
        consume_notes=consume_notes, through_receiver=through_receiver,
        read_through_environment=read_through_environment,
        iterator_borrows=iterator_borrows, borrows_itself=False)


_LENT_ITERATOR = KindRow(
    lends_its_owners=False, write_through=_writable, rebind_through=_view(LET_BORROW),
    owns_value_and_borrows=True, may_leave_function=True, views_owner_storage=True,
    reads_a_borrow=True, declared_as_a_borrow=False, judged_by_its_owners=False,
    consume_notes=_NOTES, through_receiver=False, read_through_environment=False,
    iterator_borrows=IteratorBorrows.OWNERS, borrows_itself=False)


KINDS: dict[BindingKind, KindRow] = {
    BindingKind.OWNED: KindRow(
        lends_its_owners=False, write_through=_peek, rebind_through=_peek,
        owns_value_and_borrows=False, may_leave_function=True, views_owner_storage=False,
        reads_a_borrow=False, declared_as_a_borrow=False, judged_by_its_owners=False,
        consume_notes=_NOTES, through_receiver=False, read_through_environment=False,
        iterator_borrows=IteratorBorrows.VIEWS, borrows_itself=False),
    BindingKind.MATCH_BINDER: _binder(),
    BindingKind.LENT_BINDER: _binder(IteratorBorrows.OWNERS_AND_VIEWS),
    BindingKind.LOOP_ITEM: _binder(may_leave_function=False),
    BindingKind.LET_VIEW: KindRow(
        lends_its_owners=True, write_through=_view(LET_BORROW),
        rebind_through=_view(LET_BORROW), owns_value_and_borrows=False,
        may_leave_function=True, views_owner_storage=True, reads_a_borrow=True,
        declared_as_a_borrow=False, judged_by_its_owners=True, consume_notes=_NOTES,
        through_receiver=False, read_through_environment=False,
        iterator_borrows=IteratorBorrows.VIEWS, borrows_itself=False),
    BindingKind.LENT_ITERATOR: _LENT_ITERATOR,
    BindingKind.LENT_PARAM: replace(_LENT_ITERATOR, borrows_itself=True),
    BindingKind.LET_REFERENCE: KindRow(
        lends_its_owners=False, write_through=_peek, rebind_through=_peek,
        owns_value_and_borrows=False, may_leave_function=True, views_owner_storage=False,
        reads_a_borrow=False, declared_as_a_borrow=False, judged_by_its_owners=True,
        consume_notes=_NOTES, through_receiver=False, read_through_environment=False,
        iterator_borrows=IteratorBorrows.VIEWS, borrows_itself=False),
    BindingKind.BORROW_PARAM: _declared_borrow(_param, IteratorBorrows.ITSELF),
    BindingKind.REFERENCE_BINDER: _declared_borrow(_param, IteratorBorrows.VIEWS,
                                                   judged_by_its_owners=True),
    BindingKind.METHOD_RECEIVER: _declared_borrow(
        _self, IteratorBorrows.ITSELF, (*_NOTES, RECEIVER, PARAMETER), through_receiver=True),
    BindingKind.CAPTURE: _declared_borrow(
        _param, IteratorBorrows.NOTHING, (CAPTURED, *_NOTES, PARAMETER),
        read_through_environment=True),
}


def row_of(state: BorrowState) -> KindRow:
    """The answers of the kind of `state`: the one way to read a kind."""
    return KINDS[state.kind]
