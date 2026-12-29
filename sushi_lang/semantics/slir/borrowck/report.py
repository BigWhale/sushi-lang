"""The diagnostics of the check of a view (docs/design/ir.md 8.6): CE2412, with the texts of
the borrow pass (`passes/borrow/diagnostics.py`).

One change is ONE diagnostic, at the change, with the notes of each view that it reaches:
where the view borrows, and each read after the change (#1443, #1640). The wording of the
change comes from `Touch.origin`, the source form that the lowering wrote. This module is
the one reader of `origin` (gate `tests/unit/test_slir_change_origin_is_read_by_the_report.py`).
"""
from __future__ import annotations

from typing import Sequence

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Reporter
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.touches import Touch
from sushi_lang.semantics.slir.borrowck.views import Fault
from sushi_lang.semantics.slir.function import SlirFunction


def report(reporter: Reporter, function: SlirFunction, faults: Sequence[Fault]) -> None:
    """One CE2412 for each change of `faults`, in their order."""
    groups: dict[tuple[int, int, int, int], list[Fault]] = {}
    for fault in faults:
        span = fault.change.span
        groups.setdefault((span.line, span.col, span.end_line, span.end_col), []).append(fault)
    for group in groups.values():
        _emit(reporter, function, group)


def _emit(reporter: Reporter, function: SlirFunction, faults: list[Fault]) -> None:
    first = faults[0]
    owner = _name_of_place(function, first.change.place)
    name = _name_of(function, first.view)
    diag = er.emit_with(reporter, er.ERR.CE2412, first.change.span, owner=owner, name=name)
    for fault in faults:
        view = _name_of(function, fault.view)
        diag.note_at(f"'{view}' borrows from '{owner}' here", fault.loan_span)
        for read in fault.reads:
            diag.note_at(f"'{view}' is used here, after the change", read)
    diag.help(f"{_wording(function, first.change)} after the last use of '{name}', "
              f"or bind an independent value with `.clone()`")
    diag.emit()


def _wording(function: SlirFunction, change: Touch) -> str:
    """What the change was, in the words of the borrow pass."""
    origin = change.origin
    if origin is st.ChangeOrigin.METHOD:
        method = next((stmt.callee.method.name for block in function.blocks
                       for stmt in block.statements
                       if isinstance(stmt, st.Call) and stmt.span == change.span
                       and isinstance(stmt.callee, st.Builtin)), None)
        return "call the method" if method is None else f"call `.{method}()`"
    if origin is st.ChangeOrigin.POKE_ARGUMENT:
        return "take `poke`"
    if origin is st.ChangeOrigin.VAR_BY_CALL:
        return "make the call"
    if origin in (st.ChangeOrigin.MOVE, st.ChangeOrigin.DESTROY) or change.is_move:
        return "move"
    return "assign"


def _name_of(function: SlirFunction, local) -> str:
    named = function.locals[local.index].name
    return named if named is not None else f"_{local.index}"


def _name_of_place(function: SlirFunction, place: p.Place) -> str:
    root = p.root_of(place)
    if isinstance(root, p.Global):
        return root.symbol.rpartition("$")[2] or root.symbol
    if isinstance(root, p.Local):
        return _name_of(function, root.id)
    return "a captured value"
