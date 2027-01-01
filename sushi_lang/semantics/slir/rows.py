"""The rows of a walk over SLIR: a table with one row for each class of a statement and of a
terminator, of a callee, or of an rvalue (gate
`tests/unit/test_slir_borrowck_walks_are_total.py`). A walk has no default: a class that does
nothing in a walk has the row `nothing` or `none`.
`statements.py` asks its table here, so this module imports the node classes for the type
checker only."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Mapping, TypeVar

from sushi_lang.internals import errors as er

if TYPE_CHECKING:
    from sushi_lang.semantics.slir import rvalues as r
    from sushi_lang.semantics.slir import statements as st
    from sushi_lang.semantics.slir import terminators as tm

_Answer = TypeVar("_Answer")


def row_of(table: Mapping[type, Callable[..., _Answer]],
           node: st.SlirStatement | tm.SlirTerminator | st.SlirCallee | r.IterSource
           | r.Rvalue,
           walk: str) -> Callable[..., _Answer]:
    """The row of `node` in the table of the walk `walk`."""
    row = table.get(type(node))
    if row is None:
        er.raise_internal_error("CE0000", span=getattr(node, "span", None),
                                detail=f"the walk '{walk}' of the SLIR checks has no row for "
                                       f"the class {type(node).__name__}")
    return row


def nothing(*_: object) -> tuple[()]:
    """The row of a class that does nothing in a walk that answers a sequence."""
    return ()


def none(*_: object) -> None:
    """The row of a class that does nothing in a walk that answers one value, or that has no
    answer."""
