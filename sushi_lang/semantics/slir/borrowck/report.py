"""The diagnostics of the check of a view (docs/design/ir.md 8.6): CE2412, with the texts of
the borrow pass (`passes/borrow/diagnostics.py`).

One change is ONE diagnostic, at the change, with the notes of each view that it reaches:
where the view borrows, and each read after the change (#1443, #1640). The wording of the
change comes from `Touch.origin`, the source form that the lowering wrote. This module is
the one reader of `origin` (gate `tests/unit/test_slir_change_origin_is_read_by_the_report.py`).
"""
from __future__ import annotations

import re

from typing import AbstractSet, Optional, Sequence

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Reporter, Span
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.touches import Touch
from sushi_lang.semantics.slir.borrowck.views import Fault
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.generics.opaque import bound_hint, bound_word
from sushi_lang.semantics.generics.types import TypeParameter
from sushi_lang.semantics.typesys import BorrowMode, holds_declared_resource


def report(reporter: Reporter, function: SlirFunction, faults: Sequence[Fault],
           told: Optional[set[tuple[object, ...]]] = None,
           drops: AbstractSet[str] = frozenset()) -> None:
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
        _emit(reporter, function, group, drops)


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


def _emit(reporter: Reporter, function: SlirFunction, faults: list[Fault],
          drops: AbstractSet[str]) -> None:
    """One CE2412 with the notes of each fault. A view that a `let` names has a note where it
    borrows and a note at each read after the change. A view that no `let` names is a read
    of a place by a later reader of the statement (#1408): it has one note at the place,
    with its reader, as the borrow pass spelled it."""
    first = faults[0]
    owner = _name_of_place(function, first.change.place)
    lines = _lines(reporter)
    name = _view_name(lines, function, first)
    walked = _walked(lines, first)
    if walked is not None:
        _emit_walk(reporter, function, first, owner, walked, drops)
        return
    diag = er.emit_with(reporter, er.ERR.CE2412, first.change.span, owner=owner, name=name)
    during = f"by the call that changes '{owner}'"
    for fault in faults:
        if _is_named(function, fault) or _answers(lines, fault):
            view = _view_name(lines, function, fault)
            diag.note_at(f"'{view}' borrows from '{owner}' here", fault.loan_span)
            for read in fault.reads:
                diag.note_at(f"'{view}' is read here, {during}" if read == fault.change.span
                             else f"'{view}' is used here, after the change", read)
            continue
        use = "written" if _writes(function, fault) else "read"
        place = _text(lines, fault.loan_span)
        if fault.change.span in fault.reads:
            diag.note_at(f"'{place}' is {use} here, {during}", fault.loan_span)
            continue
        reader = _reader(lines, fault)
        when = ("when the interpolation joins its holes" if reader is None
                else f"by `{reader}`")
        diag.note_at(f"'{place}' is {use} here, {when}, after the change", fault.loan_span)
    resource = first.view is not None and holds_declared_resource(
        function.locals[first.view.index].ty, drops)
    if first.change.span in first.reads:
        diag.help(f"'{name}' owns a resource and cannot be cloned, so no call can read it "
                  f"while it changes '{owner}'" if resource
                  else f"pass an independent value: `{name}.clone()`")
    elif _is_named(function, first) or _answers(lines, first):
        diag.help(f"{_wording(function, first.change)} after the last use of '{name}'"
                  + (f": '{name}' owns a resource and cannot be cloned" if resource
                     else ", or bind an independent value with `.clone()`"))
    else:
        diag.help("put the change on its own line before the statement, or keep the old "
                  "value in a `let` first")
    diag.emit()


def _emit_walk(reporter: Reporter, function: SlirFunction, fault: Fault, owner: str,
               walked: str, drops: AbstractSet[str]) -> None:
    """CE2412 for a change of the container that a walk of a `foreach` still walks (#956),
    with the words of the borrow pass: a note at the loop header, and the help to walk an
    independent value of a container iterator; in a template, the help names the type
    parameter that has no clone."""
    diag = er.emit_with(reporter, er.ERR.CE2412, fault.change.span, owner=owner, name=walked)
    diag.note_at(f"the loop walks '{walked}' from here to the loop exit", fault.loan_span)
    what = _wording(function, fault.change)
    container = re.match(r"^(.+)\.(iter|keys|values|entries)\(\)$", walked)
    param = _opaque_parameter(function, fault.change.place) if function.check_only else None
    if container is None:
        diag.help(f"{what} after the loop")
    elif param is None and _holds_a_resource(function, fault.change.place, drops):
        diag.help(f"{what} after the loop: '{container.group(1)}' owns a resource and cannot "
                  f"be cloned")
    elif param is not None:
        diag.help(f"{what} after the loop: '{container.group(1)}' holds the type parameter "
                  f"'{param.written()}', which has a clone only with 'Clone' in its "
                  f"{bound_word(param)}s ({bound_hint(param, 'Clone')})")
    else:
        diag.help(f"{what} after the loop, or walk an independent value: "
                  f"`{container.group(1)}.clone().{container.group(2)}()`")
    diag.emit()


def _holds_a_resource(function: SlirFunction, place: p.Place, drops: AbstractSet[str]) -> bool:
    """Whether the type of the root of `place` declares a resource, which has no clone
    (CE2431)."""
    root = p.root_of(place)
    return isinstance(root, p.Local) and holds_declared_resource(
        function.locals[root.id.index].ty, drops)


def _opaque_parameter(function: SlirFunction, place: p.Place) -> Optional[TypeParameter]:
    """The first type parameter in the type of the root of `place` that a template cannot
    clone, as the borrow pass names it in a help (#1070)."""
    root = p.root_of(place)
    if not isinstance(root, p.Local):
        return None
    found: list[object] = []
    holds_declared_resource(function.locals[root.id.index].ty, frozenset(), found=found)
    return next((each for each in found if isinstance(each, TypeParameter)), None)


def _walked(lines: list[str], fault: Fault) -> Optional[str]:
    """The text of the iterable of the `foreach` whose walk is the view of `fault`, or None
    when the view is no walk of a `foreach`."""
    if fault.view is None:
        return None
    text = _text(lines, fault.loan_span)
    found = re.match(r"^foreach\s*\(.*?\bin\s+(.+)\)\s*:?$", text)
    return None if found is None else found.group(1).strip()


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


def _view_name(lines: list[str], function: SlirFunction, fault: Fault) -> str:
    """The source name of the view. A temporary view (an operand that a later part of the
    statement can change) has the name of its reader, as the borrow pass spells it: the
    spelling of the call, the index or the repeat that reads it, `f(...)`, `xs[...]`, or the
    place in braces for a hole of an interpolation, `{p.age}`. A temporary of the answer of a
    call has the text of the call, and one of a view that a `let` names has that name."""
    if _is_named(function, fault):
        return function.locals[fault.view.index].name or ""  # type: ignore[union-attr]
    if _answers(lines, fault):
        return _text(lines, fault.loan_span)
    place = _text(lines, fault.loan_span)
    if any(local.view and local.name == place for local in function.locals):
        return place
    reader = _reader(lines, fault)
    if reader is not None:
        return reader
    if fault.view is None:
        return "the call"
    return "{" + _text(lines, fault.loan_span) + "}"


def _is_named(function: SlirFunction, fault: Fault) -> bool:
    return fault.view is not None and function.locals[fault.view.index].name is not None


def _answers(lines: list[str], fault: Fault) -> bool:
    """Whether the temporary view of `fault` holds the answer of a call (`xs.iter()`,
    `t.tail()`): the borrow pass named it by its text, as a binding."""
    return fault.view is not None and _text(lines, fault.loan_span).endswith(")")


def _writes(function: SlirFunction, fault: Fault) -> bool:
    """Whether the view of `fault` is a `poke` address of the statement: its reader writes
    the place."""
    return any(isinstance(stmt, st.BeginBorrow) and stmt.view == fault.view
               and stmt.mode is BorrowMode.POKE
               for block in function.blocks for stmt in block.statements)


def _lines(reporter: Reporter) -> list[str]:
    source = reporter.body_source()
    return source.splitlines() if source is not None else []


def _text(lines: list[str], span: Span) -> str:
    if not 0 < span.line <= len(lines):
        return ""
    line = lines[span.line - 1]
    return line[span.col - 1:span.end_col - 1 if span.end_line == span.line else None].strip()


def _reader(lines: list[str], fault: Fault) -> Optional[str]:
    """The short spelling of the reader of a temporary view, as the borrow pass spelled it,
    from the source around the place that it reads (`loan_span`): `x.find(...)` for a
    receiver, `xs[...]` for the array of an index, `[s; ...]` for the value of a repeat,
    `f(...)` for an argument. None for a hole of an interpolation."""
    span = fault.loan_span
    if not 0 < span.line <= len(lines) or span.end_line != span.line:
        return None
    line = lines[span.line - 1]
    before, place, after = line[:span.col - 1], _text(lines, span), line[span.end_col - 1:]
    if before.count('"') % 2 == 1:
        return None
    method = re.match(r"\.(\w+)\s*\(", after)
    if method is not None:
        return f"{place}.{method.group(1)}(...)"
    if after.startswith("["):
        return f"{place}[...]"
    if after.lstrip().startswith(";") and before.rstrip().endswith("["):
        return f"[{place}; ...]"
    depth = 0
    for at in range(len(before) - 1, -1, -1):
        if before[at] in ")]":
            depth += 1
        elif before[at] in "([" and depth:
            depth -= 1
        elif before[at] == "(":
            callee = re.search(r"([\w.]+)\s*$", before[:at])
            return f"{callee.group(1) if callee else ''}(...)"
    return place


def _name_of(function: SlirFunction, local) -> str:
    named = function.locals[local.index].name
    return named if named is not None else f"_{local.index}"


def _name_of_place(function: SlirFunction, place: p.Place) -> str:
    root = p.root_of(place)
    if isinstance(root, p.Global):
        return root.symbol.rpartition("$")[2] or root.symbol
    if isinstance(root, p.Local):
        return _name_of(function, root.id)
    if isinstance(root, p.Capture) and 0 <= root.index < len(function.capture_names):
        return function.capture_names[root.index]
    return "a captured value"
