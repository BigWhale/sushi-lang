"""The SLIR unit: one function, its locals and its blocks, and the program (docs/design/ir.md 8.2).

`SlirProgram` keeps the `SlirFunction` of each SHIR body that the SLIR lowering lowered,
keyed by the `DeclId` of the body. The dump reads it in the order of the SHIR units and bodies. The SLIR
stage (`lower.py`) is the one writer. A check-only function (the SLIR of a template body) is
kept apart: only the check reads it, and the emitter and the dump never get it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.ids import DeclId
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.places import Local, Place
from sushi_lang.semantics.slir.rvalues import Ref
from sushi_lang.semantics.slir.statements import Assign, SlirStatement
from sushi_lang.semantics.slir.terminators import SlirTerminator
from sushi_lang.semantics.typesys import Type

#: The name of this stage in an internal error.
STAGE = "slir"


@dataclass(frozen=True, slots=True)
class SlirLocal:
    """`name` is the source name of the local, for a diagnostic; None for a temporary.
    `view` marks a borrowed view: a `Copy` writes it, and it never drops or moves (ir.md
    8.2). `by_address` marks a local that holds the address of its value and not the bytes: a
    read of it reads the storage where it is. An answer with no place of its own goes into the
    storage that belongs to the local."""
    id: LocalId
    ty: Type
    name: Optional[str]
    loc: Optional[Span]
    view: bool = False
    by_address: bool = False


@dataclass(frozen=True, slots=True)
class SlirBlock:
    id: BlockId
    statements: tuple[SlirStatement, ...]
    terminator: SlirTerminator


@dataclass(frozen=True, slots=True)
class Walk:
    """The walk of a `foreach`, for the text of a diagnostic: `view` is the local that each
    round reads (the length or the cursor of a direct walk, or the iterator), `header` the
    span of its reads there, `rounds` the span of the statements that bind the item, and
    `walked` the span of the iterable. `source` is the local that the iterable reads, with
    its span. `copy` is the hidden copy of `source` that a direct walk of a view reads."""
    view: Optional[LocalId]
    header: Span
    rounds: Span
    walked: Span
    source: Optional[tuple[LocalId, Span]] = None
    copy: Optional[LocalId] = None


@dataclass(frozen=True, slots=True)
class SlirFunction:
    """`symbol` is the name in the module (monomorphic, ruling Q1), `name` the source name
    that the printer writes, and `unit` the declaring unit, whose module holds it.
    `locals[0]` is the return slot, and `params` names each parameter local with its
    convention. `environment` is the local of the environment of a function that lowering cut
    from a lambda. `lifted` holds each function that lowering cut from the lambdas of the
    body, a lambda in a lambda too, in the order of its symbol. `check_only` is true for
    the SLIR of a template body and of its lambdas: no code is made from it, and a type
    parameter in it is an owning type with an unknown drop. `capture_names` holds the source
    name of each capture of a function cut from a lambda, and `walks` each walk of a
    `foreach`, for a diagnostic. `loc` is where the source declares the function: the name,
    or the lambda."""
    symbol: str
    name: str
    unit: str
    params: tuple[tuple[LocalId, Convention], ...]
    locals: tuple[SlirLocal, ...]
    blocks: tuple[SlirBlock, ...]
    entry: BlockId
    environment: Optional[LocalId] = None
    lifted: tuple[SlirFunction, ...] = ()
    check_only: bool = False
    capture_names: tuple[str, ...] = ()
    walks: tuple[Walk, ...] = ()
    loc: Optional[Span] = None


def address_locals(function: SlirFunction) -> frozenset[LocalId]:
    """The address locals of `function` (ir.md 8.2): each local that a `Ref` writes. Its
    storage is the place of another value, so it owns nothing."""
    return frozenset(stmt.place.id for block in function.blocks for stmt in block.statements
                     if isinstance(stmt, Assign) and isinstance(stmt.rvalue, Ref)
                     and isinstance(stmt.place, Local))


def held_by_address(function: SlirFunction, place: Optional[Place]) -> bool:
    """Whether `place` is a whole local that holds the address of its value."""
    return isinstance(place, Local) and function.locals[place.id.index].by_address


@dataclass(slots=True)
class SlirProgram:
    """The `SlirFunction` of each SHIR body that `borrow` finished."""
    _outcomes: dict[DeclId, SlirFunction] = field(default_factory=dict)
    _checks: dict[DeclId, SlirFunction] = field(default_factory=dict)

    def record(self, body: DeclId, outcome: SlirFunction) -> None:
        kept = self._checks if outcome.check_only else self._outcomes
        if body in kept:
            er.raise_internal_error("CE0000", detail="SLIR lowering lowered one body two times")
        kept[body] = outcome

    def functions(self) -> tuple[SlirFunction, ...]:
        """Every function that SLIR lowering lowered for the emitter, in the order it
        lowered them. No check-only function is in it."""
        return tuple(self._outcomes.values())

    def outcome_of(self, body: DeclId) -> Optional[SlirFunction]:
        """The function of the body `body` for the emitter, or None when the body did not
        reach SLIR or is check-only."""
        return self._outcomes.get(body)
