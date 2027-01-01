"""The SLIR rvalues and the kinds of an aggregate (docs/design/ir.md 8.7).

A `Binary` never carries `and` or `or`: a short circuit is control flow (ir.md 8.9). A
closure and an iterator have one layout, and the kind of the aggregate keeps them apart,
because the backend reads the semantic type and never the layout.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional, TypeAlias

from sushi_lang.internals import errors as er
from sushi_lang.semantics.operators import BinOp, UnOp
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir.places import Operand, Place
from sushi_lang.semantics.typesys import (
    ArrayType, BorrowMode, BuiltinType, FunctionType, IteratorType, StructType, Type)


@dataclass(frozen=True, slots=True)
class AggStruct:
    ty: Type


@dataclass(frozen=True, slots=True)
class AggTuple:
    ty: Type


@dataclass(frozen=True, slots=True)
class AggVariant:
    ty: Type
    variant: str


@dataclass(frozen=True, slots=True)
class RunOne:
    """One slot: one part, its value."""


@dataclass(frozen=True, slots=True)
class RunRepeat:
    """Two parts: the value, then the count of its slots."""


@dataclass(frozen=True, slots=True)
class RunSequence:
    """Two parts: the first value, then the count; slot k holds `first + step * k`."""
    step: int


ArrayRun: TypeAlias = RunOne | RunRepeat | RunSequence


def run_width(run: ArrayRun) -> int:
    """The count of the parts of `run`."""
    return 1 if isinstance(run, RunOne) else 2


@dataclass(frozen=True, slots=True)
class AggArray:
    """A `T[N]` or a `T[]` of the runs `runs`; the parts are the parts of each run, in
    order (docs/design/ir.md 8.7)."""
    ty: Type
    runs: tuple[ArrayRun, ...]


@dataclass(frozen=True, slots=True)
class AggClosure:
    """`env` is the type of the environment of a lambda, and None for a named function."""
    ty: Type
    env: Optional[StructType] = None


@dataclass(frozen=True, slots=True)
class IterElements:
    """The cursor over `T[]`, `T[N]` or `List@(T)`: one part, the container, as a read of its
    place when `lent`, else as its move."""
    container: Type
    lent: bool


@dataclass(frozen=True, slots=True)
class IterMapView:
    """The cursor over one view of a `HashMap`, with the part of `IterElements`."""
    container: Type
    view: str
    lent: bool


#: How the state of `split` holds its delimiter: a view of a place that the iterator
#: borrows, the move of a temporary, or its own copy of a place (an owned iterator).
Delimiter: TypeAlias = Literal["view", "taken", "copied"]


@dataclass(frozen=True, slots=True)
class IterText:
    """The cursor over the text of a string, for the producer `method` (`chars`, `split`,
    `lines`, `split_whitespace`): one part, the text, as a read when `lent`, else as its
    move. `split` has a second part, the delimiter, held as `delimiter` says."""
    method: str
    lent: bool
    delimiter: Optional[Delimiter] = None


@dataclass(frozen=True, slots=True)
class IterRange:
    """Two parts: the first value and the count; item k is `first + step * k`."""
    step: int


@dataclass(frozen=True, slots=True)
class IterNew:
    """`Iterator.new(nom x)`: one part, the move of `x`, and the `next()` that the state
    calls, by the convention of its `self`."""
    value: Type
    next_symbol: str
    receiver: Convention


@dataclass(frozen=True, slots=True)
class IterMap:
    """Two parts: the move of the inner iterator of type `source`, then the move of the
    function value of type `function`."""
    source: IteratorType
    function: FunctionType


@dataclass(frozen=True, slots=True)
class IterFilter:
    """The parts of `IterMap`; the function is the predicate."""
    source: IteratorType
    function: FunctionType


@dataclass(frozen=True, slots=True)
class IterEnumerate:
    """One part: the move of the inner iterator."""
    source: IteratorType


@dataclass(frozen=True, slots=True)
class IterZip:
    """Two parts: the move of the inner iterator, then the move of the right iterator of
    type `other`."""
    source: IteratorType
    other: IteratorType


@dataclass(frozen=True, slots=True)
class IterCloneEach:
    """One part: the move of the inner iterator."""
    source: IteratorType


@dataclass(frozen=True, slots=True)
class IterTake:
    """Two parts: the move of the inner iterator, then the count as an `i64`."""
    source: IteratorType


@dataclass(frozen=True, slots=True)
class IterSkip:
    """The parts of `IterTake`; the count is the number of items to skip."""
    source: IteratorType


@dataclass(frozen=True, slots=True)
class IterStepBy:
    """The parts of `IterTake`; the count is the step."""
    source: IteratorType


@dataclass(frozen=True, slots=True)
class IterChain:
    """Two parts: the move of the inner iterator, then the move of the second iterator, of
    the type `source` too."""
    source: IteratorType


@dataclass(frozen=True, slots=True)
class IterTakeWhile:
    """The parts of `IterMap`; the function is the predicate."""
    source: IteratorType
    function: FunctionType


@dataclass(frozen=True, slots=True)
class IterFlatMap:
    """The parts of `IterMap`; the function answers each inner iterator."""
    source: IteratorType
    function: FunctionType


IterAdapter: TypeAlias = (IterMap | IterFilter | IterEnumerate | IterZip | IterCloneEach
                          | IterTake | IterSkip | IterStepBy | IterChain | IterTakeWhile
                          | IterFlatMap)

IterSource: TypeAlias = (IterElements | IterMapView | IterText | IterRange | IterNew
                         | IterAdapter)


@dataclass(frozen=True, slots=True)
class AggIterator:
    """`source` is one row of the closed table of producers and adapters (ir.md 8.7), and
    `heap` is the heap decision of `borrow`: the kind carries it, and the emitter decides
    nothing."""
    ty: Type
    source: IterSource
    heap: bool


AggKind: TypeAlias = AggStruct | AggTuple | AggVariant | AggArray | AggClosure | AggIterator


@dataclass(frozen=True, slots=True)
class Use:
    """The value of `operand`. Into a local that holds an address (`SlirLocal.by_address`) it is
    the address of the place, and with `copied` the address of a copy in the storage of the
    local: the place ends before the reader of the local."""
    operand: Operand
    copied: bool = False


@dataclass(frozen=True, slots=True)
class Binary:
    op: BinOp
    left: Operand
    right: Operand
    user: bool = False
    #: The place of each unit `var` that the body of a user operator can change, with
    #: whether the change frees there (the `var` row of the borrow pass).
    vars_changed: tuple[tuple[Place, bool], ...] = field(default=(), compare=False)


@dataclass(frozen=True, slots=True)
class Unary:
    op: UnOp
    operand: Operand
    user: bool = False


@dataclass(frozen=True, slots=True)
class Cast:
    operand: Operand
    target: Type


@dataclass(frozen=True, slots=True)
class Aggregate:
    kind: AggKind
    parts: tuple[Operand, ...]


@dataclass(frozen=True, slots=True)
class Discriminant:
    """The tag of the enum in `place`, as an `i32`."""
    place: Place


@dataclass(frozen=True, slots=True)
class Clone:
    """The one deep copy."""
    operand: Operand


@dataclass(frozen=True, slots=True)
class Len:
    """The length of `place` as an `i64`. `chars` counts the characters of a string, not
    its bytes."""
    place: Place
    chars: bool = False


@dataclass(frozen=True, slots=True)
class Slice:
    """A borrowed view of `place`, from `start` to `end`: a `T[]` of an array, a `string` of
    a string, whose bounds are byte offsets (a `CharRange` gives them)."""
    place: Place
    start: Operand
    end: Operand


@dataclass(frozen=True, slots=True)
class CharRange:
    """The characters `start..end` of the string in `place`, as the `CHAR_RANGE` value: the
    byte offset of `start`, the byte offset of `end`, and 1 when `0 <= start <= end <= count`
    holds, else 0. The two offsets are valid only under that check. With no `end` (the open
    slice `s[a..]`) the end is the count: its byte offset is the size, and the check is
    `0 <= start <= count`."""
    place: Place
    start: Operand
    end: Optional[Operand]


@dataclass(frozen=True, slots=True)
class CharDecode:
    """The `char` whose UTF-8 bytes start at the byte offset `start` of the string in
    `place`. `end` is the byte offset of the next character: the decode reads no byte at
    or past it. A `CharRange` gives the two offsets."""
    place: Place
    start: Operand
    end: Operand


#: The type of the value of a `CharRange`, and the index of each of its three `i64` values.
CHAR_RANGE = ArrayType(BuiltinType.I64, 3)
CHAR_RANGE_START, CHAR_RANGE_END, CHAR_RANGE_OK = 0, 1, 2


@dataclass(frozen=True, slots=True)
class Ref:
    place: Place
    mode: BorrowMode


Rvalue: TypeAlias = (
    Use | Binary | Unary | Cast | Aggregate | Discriminant | Clone | Len | Slice | CharRange
    | CharDecode | Ref
)


def operands_of(value: Rvalue) -> tuple[Operand | Place, ...]:
    """The operands and the places that `value` reads, in order. An rvalue class that this
    function does not know is an internal error."""
    if isinstance(value, (Use, Unary, Cast, Clone)):
        return (value.operand,)
    if isinstance(value, Binary):
        return (value.left, value.right)
    if isinstance(value, Aggregate):
        return value.parts
    if isinstance(value, (Discriminant, Len, Ref)):
        return (value.place,)
    if isinstance(value, (Slice, CharDecode)):
        return (value.place, value.start, value.end)
    if isinstance(value, CharRange):
        return (value.place, value.start) + (() if value.end is None else (value.end,))
    er.raise_internal_error("CE0000", detail=f"no operands for the SLIR rvalue "
                                             f"{type(value).__name__}")
