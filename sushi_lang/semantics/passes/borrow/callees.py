"""The callee of a call in the borrow pass over SHIR: the one reader of the answer of the
typecheck pass. A caller that needs more than the callee (the type arguments, the unit) reads
the `ResolvedCall` itself (`var_calls.py`)."""

from __future__ import annotations
from typing import Optional, TYPE_CHECKING

from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin, Callee

if TYPE_CHECKING:
    from . import BorrowChecker


def callee_of(checker: 'BorrowChecker', node: object) -> Optional[Callee]:
    """The callee of `node`, or None for a call with no answer and for a node that is no call."""
    if not isinstance(node, e.Call):
        return None
    resolved = checker.answers().callee_of(node.shir_id)
    return resolved.callee if resolved is not None else None


def builtin_of(checker: 'BorrowChecker', node: object) -> Optional[Builtin]:
    """The built-in callee of `node`, or None."""
    callee = callee_of(checker, node)
    return callee if isinstance(callee, Builtin) else None
