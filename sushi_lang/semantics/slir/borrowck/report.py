"""The diagnostics of the check of a view (docs/design/ir.md 8.6): CE2412, with the texts of
the borrow pass (`passes/borrow/diagnostics.py`).

One change is ONE diagnostic, at the change, with the notes of each view that it reaches:
where the view borrows, and each read after the change (#1443, #1640). The wording of the
change comes from `Touch.origin`, the source form that the lowering wrote. This module is
the one reader of `origin` (gate `tests/unit/test_slir_change_origin_is_read_by_the_report.py`).
"""
from __future__ import annotations

from typing import Optional, Sequence

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Reporter
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.touches import Touch
from sushi_lang.semantics.slir.borrowck.views import Fault
from sushi_lang.semantics.slir.function import SlirFunction


def report(reporter: Reporter, function: SlirFunction, faults: Sequence[Fault],
           told: Optional[set[tuple[object, ...]]] = None) -> None:
    """One CE2412 for each change of `faults`, in their order: a statement that changes two
    owners (a call that changes two `var`s) makes two changes. A change that `told` holds
    was told for another copy of the same source (a template and its instances carry the
    spans of the template): it is not told again."""
    groups: dict[tuple[object, ...], list[Fault]] = {}
    for fault in faults:
        if fault.code != er.ERR.CE2412.code:
            _emit_second_reference(reporter, function, fault, told)
            continue
        span = fault.change.span
        owner = _name_of_place(function, fault.change.place)
        groups.setdefault((reporter.filename, span.line, span.col, span.end_line,
                           span.end_col, owner), []).append(fault)
    for key, group in groups.items():
        if told is not None:
            if key in told:
                continue
            told.add(key)
        _emit(reporter, function, group)


def _emit_second_reference(reporter: Reporter, function: SlirFunction, fault: Fault,
                           told: Optional[set[tuple[object, ...]]]) -> None:
    """CE2403 or CE2407: a reference beside a live reference of the same storage, with a
    note at the place where the live one binds it."""
    span = fault.change.span
    key = (reporter.filename, span.line, span.col, fault.code)
    if told is not None:
        if key in told:
            return
        told.add(key)
    message = er.ERR.CE2403 if fault.code == er.ERR.CE2403.code else er.ERR.CE2407
    diag = er.emit_with(reporter, message, span,
                        name=_name_of_place(function, fault.change.place))
    if fault.view is not None:
        diag.note_at(f"'{_name_of(function, fault.view)}' binds it here", fault.loan_span)
    diag.emit()


def _emit(reporter: Reporter, function: SlirFunction, faults: list[Fault]) -> None:
    first = faults[0]
    owner = _name_of_place(function, first.change.place)
    name = _view_name(reporter, function, first)
    diag = er.emit_with(reporter, er.ERR.CE2412, first.change.span, owner=owner, name=name)
    for fault in faults:
        view = _view_name(reporter, function, fault)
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
    if origin is st.ChangeOrigin.VAR_BY_DROP:
        return "drop the value whose `Drop` body changes it"
    if origin in (st.ChangeOrigin.MOVE, st.ChangeOrigin.DESTROY) or change.is_move:
        return "move"
    return "assign"


def _view_name(reporter: Reporter, function: SlirFunction, fault: Fault) -> str:
    """The source name of the view. A temporary view (an operand that a later part of the
    statement can change) has the name of its reader, as the borrow pass spells it: the
    text of the call that reads it, `f(...)`."""
    named = None if fault.view is None else function.locals[fault.view.index].name
    if named is not None:
        return named
    source = reporter.body_source()
    lines = source.splitlines() if source is not None else []
    for span in (*fault.reads, fault.loan_span):
        if not 0 < span.line <= len(lines):
            continue
        line = lines[span.line - 1]
        text = line[span.col - 1:span.end_col - 1 if span.end_line == span.line else None]
        text = text.strip()
        if text.startswith('"'):
            return "the interpolation"
        if "(" in text:
            return f"{text[:text.index('(')].strip()}(...)"
        if text:
            return text
    return "the call" if fault.view is None else f"_{fault.view.index}"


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
