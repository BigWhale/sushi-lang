"""The six SLIR terminators (docs/design/ir.md 8.8).

A call is not a terminator (ruling R3). Every terminator carries a span (G9).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.slir.ids import BlockId
from sushi_lang.semantics.slir.places import Operand


@dataclass(frozen=True, slots=True)
class Goto:
    target: BlockId
    span: Span


@dataclass(frozen=True, slots=True)
class SwitchInt:
    """`otherwise` is None when no other value can reach the switch (the tag of a `Result`)."""
    operand: Operand
    targets: tuple[tuple[int, BlockId], ...]
    otherwise: Optional[BlockId]
    span: Span


@dataclass(frozen=True, slots=True)
class Choice:
    """A jump to one of `targets`, with no condition: the analysis follows each target.
    Only a check-only function holds it (the head of an `expand` that runs zero or more
    times); the emitter never gets one."""
    targets: tuple[BlockId, ...]
    span: Span


@dataclass(frozen=True, slots=True)
class Return:
    span: Span


@dataclass(frozen=True, slots=True)
class Trap:
    """A run-time trap: the registered RExxxx code and the values that its text prints.
    `moves_reach` is the block where the check of a move sees the moves of the trap block:
    a `nom` in the message of an `assert` is a move on the statement, whether the message runs
    or not. No code goes there."""
    code: str
    args: tuple[Operand, ...]
    span: Span
    moves_reach: Optional[BlockId] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class Unreachable:
    span: Span


SlirTerminator: TypeAlias = Goto | SwitchInt | Choice | Return | Trap | Unreachable
