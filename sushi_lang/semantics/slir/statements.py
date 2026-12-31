"""The SLIR statements and callees (docs/design/ir.md 8.6).

Sushi does not unwind (ruling R3), so a call needs no unwind edge, and `Call` is a
statement. Every statement carries the span of the construct that caused it (G9).

A `Builtin` callee names an emitter family: a row of `METHOD_TYPE_REGISTRY` (the SHIR
`BuiltinMethod`), or a function that the language gives (the SHIR `Intrinsic`: `println`,
`print`, `interp`). The two levels share these two shapes.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Callable, Mapping, Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import BuiltinMethod, Intrinsic
from sushi_lang.semantics.slir.ids import BorrowId, LocalId
from sushi_lang.semantics.slir.places import Operand, Place
from sushi_lang.semantics.slir.rows import none, nothing, row_of
from sushi_lang.semantics.slir.rvalues import Rvalue
from sushi_lang.semantics.slir.rvalues import operands_of as rvalue_operands
from sushi_lang.semantics.typesys import BorrowMode, Type

BuiltinName: TypeAlias = BuiltinMethod | Intrinsic


@dataclass(frozen=True, slots=True)
class Direct:
    """A free function, a method, an extern or a conversion: its symbol, and its source
    name. `block` is the unit and the alias of the `unsafe external` block of a C
    function, so that a call finds its own declaration when two blocks declare one link
    name. `template` is for the destroy summary (`borrowck/summary.py`), in the SLIR of a
    template body only: the unit and the written name of the declaration that a generic
    callee has there. It is None for a method of a type parameter, whose body only a copy
    knows."""
    symbol: str
    name: str
    block: Optional[tuple[Optional[str], str]] = None
    template: Optional[tuple[Optional[str], str]] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class Builtin:
    """An emitter family; `types` holds the type of each operand of an intrinsic."""
    method: BuiltinName
    types: tuple[Type, ...]


@dataclass(frozen=True, slots=True)
class Indirect:
    """A call through the `fn_ptr` of a closure."""
    operand: Operand


SlirCallee: TypeAlias = Direct | Builtin | Indirect


class ChangeOrigin(enum.Enum):
    """The source form of a statement that can change an owner, for the text of a
    diagnostic only (docs/design/ir.md 8.6). The lowering writes it, and the check of a view
    writes the form of a change that no statement states; no rule reads it, and only the
    report of the check of a view (`borrowck/report.py`) does. It takes no part in the
    identity of a statement."""
    REBIND = "rebind"
    PLACE_WRITE = "place write"
    METHOD = "method"
    POKE_ARGUMENT = "poke argument"
    MOVE = "move"
    DESTROY = "destroy"
    SCOPE_END = "scope end"
    STATEMENT_END = "statement end"
    VAR_BY_CALL = "var by call"
    VAR_BY_DROP = "var by drop"
    STORED_AGAIN = "stored again"


@dataclass(frozen=True, slots=True)
class Assign:
    place: Place
    rvalue: Rvalue
    span: Span
    origin: Optional[ChangeOrigin] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class Call:
    dest: Place
    callee: SlirCallee
    args: tuple[tuple[Operand, Convention], ...]
    span: Span
    origin: Optional[ChangeOrigin] = field(default=None, compare=False)
    vars_changed: tuple[tuple[Place, bool], ...] = field(default=(), compare=False)
    #: A `destroy` method that the program declares, on a whole local. Only the printer reads
    #: it: the destroy summary says what the body destroys.
    destroys_receiver: bool = field(default=False, compare=False)


@dataclass(frozen=True, slots=True)
class Drop:
    """An unconditional drop (RAII)."""
    place: Place
    span: Span
    origin: Optional[ChangeOrigin] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class DropIfSet:
    """The drop of a conditionally moved local; `flag` is a `bool` local."""
    place: Place
    flag: LocalId
    span: Span
    origin: Optional[ChangeOrigin] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class BeginBorrow:
    """The begin of the region `id` of the local `view`, over `loans`: each place that the
    value of `view` reads (ir.md 8.6). `view` is a view local, an address local or a local
    that holds a lent iterator. No statement ends the region: it is open while a later read
    of `view` can come (`borrowck/liveness.py`). A `spine` region reads the length of its
    loans only (the length local of a walk): a change of a part under them, which moves no
    storage, does not reach it."""
    id: BorrowId
    loans: tuple[Place, ...]
    mode: BorrowMode
    view: LocalId
    span: Span
    spine: bool = False


@dataclass(frozen=True, slots=True)
class StorageLive:
    local: LocalId
    span: Span


@dataclass(frozen=True, slots=True)
class StorageDead:
    local: LocalId
    span: Span


SlirStatement: TypeAlias = (
    Assign | Call | Drop | DropIfSet | BeginBorrow | StorageLive | StorageDead
)


def operands_of(stmt: SlirStatement) -> tuple[Operand | Place, ...]:
    """The operands and the places that `stmt` reads as values, in order: the rvalue of an
    `Assign`, and the arguments and the indirect callee of a `Call`. Any other statement
    reads none."""
    return row_of(OPERANDS, stmt, "operands_of")(stmt)


#: The row of each statement class in `operands_of`.
OPERANDS: Mapping[type, Callable[..., tuple[Operand | Place, ...]]] = {
    Assign: lambda stmt: rvalue_operands(stmt.rvalue),
    Call: lambda stmt: call_operands(stmt.callee, stmt.args),
    Drop: nothing, DropIfSet: nothing, BeginBorrow: nothing, StorageLive: nothing,
    StorageDead: nothing,
}


def written_place(stmt: SlirStatement) -> Optional[Place]:
    """The place that `stmt` writes a value into: the place of an `Assign` or the
    destination of a `Call`. Any other statement writes none."""
    return row_of(WRITES, stmt, "written_place")(stmt)


#: The row of each statement class in `written_place`.
WRITES: Mapping[type, Callable[..., Optional[Place]]] = {
    Assign: lambda stmt: stmt.place, Call: lambda stmt: stmt.dest,
    Drop: none, DropIfSet: none, BeginBorrow: none, StorageLive: none, StorageDead: none,
}


def call_operands(callee: SlirCallee,
                  args: tuple[tuple[Operand, Convention], ...]) -> tuple[Operand, ...]:
    """The operands of a call, in order: each argument, then the indirect callee. A `Call`
    statement and a call value of lowering both read them here."""
    indirect = (callee.operand,) if isinstance(callee, Indirect) else ()
    return (*(operand for operand, _ in args), *indirect)
