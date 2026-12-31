"""The diagnostics of the check of a view (docs/design/ir.md 8.6): CE2412, with the texts of
the borrow pass (`passes/borrow/diagnostics.py`).

One change is ONE diagnostic, at the change, with the notes of each view that it reaches:
where the view borrows, and each read after the change (#1443, #1640). The wording of the
change comes from `Touch.origin`, the source form that the lowering wrote. This module is
the one reader of `origin` (gate `tests/unit/test_slir_change_origin_is_read_by_the_report.py`).
"""
from __future__ import annotations

import re

from typing import AbstractSet, Callable, Optional, Sequence, TypeAlias

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import DiagnosticBuilder, Reporter, Span
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.destroys import (
    DestroyFault, Destroyer, Destroyers, Lasting, no_destroyer)
from sushi_lang.semantics.slir.borrowck.moves import MoveFault
from sushi_lang.semantics.slir.borrowck.touches import Touch
from sushi_lang.semantics.slir.borrowck.views import Fault
from sushi_lang.semantics.slir.function import SlirFunction, Walk, address_locals
from sushi_lang.semantics.slir.constants import Int
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.slir.place_types import type_of_place
from sushi_lang.semantics.generics.opaque import bound_hint, bound_place, bound_word, note_opaque
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.generics.types import TypeParameter
from sushi_lang.semantics.source_text import source_text
from sushi_lang.semantics.typesys import (
    BorrowMode, DynamicArrayType, StructType, Type, deref_type, holds_declared_resource)

#: A note of a fault that only a copy of a template has: its text, and the span and the file
#: of the call that asked for the copy (`Monomorphizer.asked_by`).
Asked: TypeAlias = tuple[str, Optional[Span], Optional[str]]
#: The place and the file of the `drop()` that the program declares for a type.
DropSite: TypeAlias = Callable[[Type], Optional[tuple[Optional[Span], Optional[str]]]]


def report(reporter: Reporter, function: SlirFunction, faults: Sequence[Fault],
           told: Optional[set[tuple[object, ...]]] = None,
           drops: AbstractSet[str] = frozenset(),
           reads: Sequence[MoveFault] = ()) -> None:
    """One error for each change of `faults`, in their order: a statement that changes two
    owners (a call that changes two `var`s) makes two changes. A change that `told` holds
    was told for another copy of the same source (a template and its instances carry the
    spans of the template): it is not told again. `reads` are the reads in place that the
    check of a move found for a move of `faults`: each is a note of the error of its move."""
    groups: dict[tuple[object, ...], list[Fault]] = {}
    lines = _lines(reporter)
    for fault in faults:
        if fault.code != er.ERR.CE2412.code:
            _emit_second_reference(reporter, function, fault, told)
            continue
        span = fault.change.span
        owner = _name_of_place(function, fault.change.place, lines, span)
        groups.setdefault((reporter.filename, span.line, span.col, span.end_line,
                           span.end_col, owner), []).append(fault)
    for key, group in groups.items():
        if told is not None:
            if key in told:
                continue
            told.add(key)
        first = group[0]
        root = p.root_of(first.change.place)
        _emit(reporter, function, group, drops, [
            read for read in reads if isinstance(root, p.Local) and read.local == root.id
            and read.moved_at == first.change.span])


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
    lines = _lines(reporter)
    diag = er.emit_with(reporter, message, span,
                        name=_name_of_place(function, fault.change.place, lines, span))
    if fault.view is not None:
        diag.note_at(f"'{_name_of(function, fault.view, lines, fault.loan_span)}' binds it here",
                     fault.loan_span)
    diag.emit()


def _emit(reporter: Reporter, function: SlirFunction, faults: list[Fault],
          drops: AbstractSet[str], reads: Sequence[MoveFault] = ()) -> None:
    """One error with the notes of each fault of one change, and of each read in place
    (`reads`) that a move of the check of a move reaches. A view that a `let` names has a note
    where it borrows and a note at each read after the change. A view that no `let` names is
    a read of a place by a later reader of the statement (#1408): it has one note at the
    place, with its reader, as the borrow pass spelled it. The first operand in the source
    order gives the code (#1640): CE2412 for a view, CE2401 for a move of a place that is
    read, taken or written where it is."""
    first = faults[0]
    lines = _lines(reporter)
    owner = _name_of_place(function, first.change.place, lines, first.change.span)
    faults, walks = _split_walks(function, faults)
    if walks:
        _emit_walk(reporter, function, walks, faults, owner, drops)
        return
    items: list[Fault | MoveFault] = sorted(
        [*faults, *reads], key=lambda item: _position(
            item.loan_span if isinstance(item, Fault) else item.use))
    head = items[0]
    event = "move" if first.change.is_move else "change"
    if isinstance(head, MoveFault):
        in_place = head.how != "element"
    else:
        in_place = first.change.is_move and not (
            _is_named(function, head) or _answers(lines, head)) and (
            _writes(function, head) or _text(lines, head.loan_span) == owner)
    if in_place:
        moved = owner if isinstance(head, Fault) and _writes(function, head) else (
            _text(lines, head.loan_span) if isinstance(head, Fault) else owner)
        diag = er.emit_with(reporter, er.ERR.CE2401, first.change.span, name=moved)
    else:
        name = (_view_name(lines, function, head) if isinstance(head, Fault)
                else _reader_at(lines, head.use) or _text(lines, head.use))
        diag = er.emit_with(reporter, er.ERR.CE2412, first.change.span, owner=owner, name=name)
    during = f"by the call that changes '{owner}'"
    readers: list[Optional[str]] = []
    for item in items:
        if isinstance(item, MoveFault):
            reader = _reader_at(lines, item.use)
            readers.append(reader)
            use = "taken" if item.how in ("taken", "receiver") else "read"
            when = ("when the interpolation joins its holes" if reader is None
                    else f"by `{reader}`")
            event = "change" if item.how == "element" else "move"
            diag.note_at(f"'{_text(lines, item.use) or owner}' is {use} here, {when}, after "
                         f"the {event}", item.use)
            continue
        if _is_named(function, item) or _answers(lines, item):
            _note_view(diag, function, lines, item, owner)
            continue
        use = "written" if _writes(function, item) else (
            "taken" if _taken(function, item) else "read")
        place = _text(lines, item.loan_span)
        if item.change.span in item.reads:
            diag.note_at(f"'{place}' is {use} here, {during}", item.loan_span)
            continue
        reader = _reader(lines, item)
        readers.append(reader)
        when = ("when the interpolation joins its holes" if reader is None
                else f"by `{reader}`")
        diag.note_at(f"'{place}' is {use} here, {when}, after the "
                     f"{event if place == owner or use == 'written' else 'change'}",
                     item.loan_span)
    if in_place:
        after = ("the interpolation" if readers and all(reader is None for reader in readers)
                 else "the statement")
        diag.help(f"move '{moved}' on its own line after {after}")
        diag.emit()
        return
    if isinstance(head, MoveFault):
        diag.help("put the change on its own line before the statement, or keep the old "
                  "value in a `let` first")
        diag.emit()
        return
    resource = head.view is not None and holds_declared_resource(
        function.locals[head.view.index].ty, drops)
    if head.change.origin is st.ChangeOrigin.STORED_AGAIN:
        diag.note(f"each round of the loop stores the answer of this call again, in the storage "
                  f"that '{name}' reads")
        diag.help(f"'{name}' owns a resource and cannot be cloned, so read it only in the round "
                  f"that made it" if resource
                  else "bind an independent value with `.clone()`")
    elif head.change.span in head.reads:
        diag.help(f"'{name}' owns a resource and cannot be cloned, so no call can read it "
                  f"while it changes '{owner}'" if resource
                  else f"pass an independent value: `{name}.clone()`")
    elif _is_named(function, head) or _answers(lines, head):
        diag.help(f"{_wording(function, head.change)} after the last use of '{name}'"
                  + (f": '{name}' owns a resource and cannot be cloned" if resource
                     else ", or bind an independent value with `.clone()`"))
    else:
        diag.help("put the change on its own line before the statement, or keep the old "
                  "value in a `let` first")
    diag.emit()


def _note_view(diag: er.DiagnosticBuilder, function: SlirFunction, lines: list[str],
               fault: Fault, owner: str) -> None:
    """The notes of a view that a `let` names, or of the answer of a call: where it borrows,
    and each read after the change. The read that a walk of the view makes on each round is
    at the view in the header of the loop."""
    view = _view_name(lines, function, fault)
    diag.note_at(f"'{view}' borrows from '{owner}' here", fault.loan_span)
    in_header = {_key(span): walk.source[1] for walk in function.walks
                 if walk.source is not None and walk.source[0] == fault.view
                 for span in (walk.header, walk.rounds)}
    reads = [in_header.get(_key(read), read) for read in fault.reads]
    for read in {_key(read): read for read in reads}.values():
        diag.note_at(f"'{view}' is read here, by the call that changes '{owner}'"
                     if read == fault.change.span
                     else f"'{view}' is used here, after the change", read)


def _position(span: Span) -> tuple[int, int]:
    return (span.line, span.col)


def _taken(function: SlirFunction, fault: Fault) -> bool:
    """Whether the reader of the temporary view of `fault` takes it: a later statement moves
    the view local."""
    return fault.view is not None and any(
        isinstance(part, p.Move) and part.place == p.Local(fault.view)
        for block in function.blocks for stmt in block.statements
        for part in st.operands_of(stmt))


def report_moves(reporter: Reporter, function: SlirFunction, faults: Sequence[MoveFault],
                 told: Optional[set[tuple[object, ...]]] = None,
                 asked: Sequence[Asked] = (), drop_site: DropSite = lambda _ty: None,
                 destroyers: Destroyers = no_destroyer) -> None:
    """One error for each use after a move or a `destroy`, with the texts of the borrow pass:
    CE2405 with a note at the move, CE2435 with a note at the `nom self` method that took the
    value, CE2406 with a note at the `destroy`, or at the `drop()` that `drop_site` gives for
    a type, and the notes `asked` of a copy. For a call through a function value,
    `destroyers` gives the function that the note of CE2406 names. A fault that `told`
    holds was told for another copy of the same source."""
    moved = [fault for fault in faults if fault.code == er.ERR.CE2401.code]
    for group in {_key(fault.moved_at): [each for each in moved if each.moved_at == fault.moved_at]
                  for fault in moved}.values():
        _emit_read_after_move(reporter, function, group, told)
    for fault in faults:
        if fault.code == er.ERR.CE2401.code:
            continue
        span = fault.use
        key = (reporter.filename, span.line, span.col, span.end_line, span.end_col, fault.code)
        if told is not None:
            if key in told:
                continue
            told.add(key)
        name = _name_of(function, fault.local, _lines(reporter), fault.use)
        if fault.code == er.ERR.CE2406.code:
            _emit_destroyed(reporter, function, fault, asked, drop_site, destroyers)
        elif fault.code == er.ERR.CE2435.code:
            er.emit_with(reporter, er.ERR.CE2435, span, name=name, method=fault.method) \
                .note_at(f"'{name}' was consumed by '{fault.method}' here", fault.moved_at) \
                .emit()
        else:
            _emit_moved(reporter, function, fault, name)


def _emit_destroyed(reporter: Reporter, function: SlirFunction, fault: MoveFault,
                    asked: Sequence[Asked], drop_site: DropSite,
                    destroyers: Destroyers) -> None:
    """CE2406 with the name of the destroyed place and a note at the `destroy`. For a use by a
    `drop()`, the `destroy` is the place of the error. The target of a call through a function
    value is not known, so the notes say that the call can destroy the place, and name a
    function that does."""
    lines = _lines(reporter)
    place = p.Local(fault.local) if fault.place is None else fault.place
    name = _name_of_part(function, place, lines, fault.use)
    diag = er.emit_with(reporter, er.ERR.CE2406, fault.use, name=name)
    destroyer = None if fault.call is None else destroyers(*fault.call)
    if fault.how == "drop":
        held = None if fault.holder is None else type_of_place(function, fault.holder)
        held = None if held is None else deref_type(held)
        owner = "a value" if held is None else f"'{display_type(held)}'"
        text = f"the 'drop()' of {owner}, which holds '{name}', runs later and can read it"
        site = None if held is None else drop_site(held)
        _note_the_copy(diag, [(text, *(site or (None, None)))]) \
            .help(f"give '{name}' a new value before the end of the scope, or let the scope "
                  f"exit destroy it")
    else:
        diag.note_at(f"'{name}' was destroyed here" if destroyer is None
                     else f"the call can destroy '{name}' here", fault.moved_at)
    if destroyer is not None:
        _note_the_copy(diag, [_asked_of(destroyer)])
    _note_the_copy(diag, asked).emit()


def _asked_of(destroyer: Destroyer) -> Asked:
    """The note at the declaration of `destroyer`."""
    declared = destroyer.declared
    target = "this lambda" if declared.name is None else f"'{declared.name}'"
    part = "a part of " if destroyer.part else ""
    return (f"a function value of the type '{destroyer.type}' can be {target}, which destroys "
            f"{part}its argument", declared.span, declared.filename)


def _note_the_copy(diag: DiagnosticBuilder, asked: Sequence[Asked]) -> DiagnosticBuilder:
    """`diag` with the notes `asked` of the copy of a template that has the fault."""
    for text, span, filename in asked:
        if span is None:
            diag.note(text)
        else:
            diag.note_at(text, span, filename)
    return diag


#: Why a `destroy` is CE2450, and the way out.
_LASTING = {
    Lasting.ELEMENT: (
        "it is an element of a container, and its index is not always known at compile time",
        "write a new value into '{name}' (the write destroys the old value), or take the "
        "element out{take} and destroy it in the arm `Maybe.Some(nom x) -> x.destroy()`"),
    Lasting.CAPTURE: (
        "the lambda captured it, and the next call of the lambda reads it",
        "give the value to the lambda as a `nom` or a `poke` parameter"),
    Lasting.UNIT_VAR: (
        "it is a part of a unit variable, and each function can read it later",
        "write a new value into the unit variable: the write destroys the old value"),
    Lasting.ITERATOR: (
        "the `next()` of the iterator destroys it, and the next round reads it",
        "give the part a new value in `next()`, or let the drop of the iterator destroy it")}


def report_destroys(reporter: Reporter, function: SlirFunction, faults: Sequence[DestroyFault],
                    told: Optional[set[tuple[object, ...]]] = None,
                    asked: Sequence[Asked] = ()) -> None:
    """CE2450 for each `destroy` of a place that the check cannot follow, with the notes
    `asked` of a copy. A fault that `told` holds was told for another copy of the same
    source."""
    for fault in faults:
        key = (reporter.filename, *_key(fault.span), er.ERR.CE2450.code)
        if told is not None:
            if key in told:
                continue
            told.add(key)
        name = _name_of_part(function, fault.place, _lines(reporter), fault.span)
        reason, way_out = _LASTING[fault.why]
        take = " of its container"
        if fault.why is Lasting.ELEMENT and isinstance(fault.place, p.Index) and isinstance(
                type_of_place(function, fault.place.base), DynamicArrayType):
            owner = _name_of_part(function, fault.place.base, _lines(reporter), fault.span)
            take = f" with `match {owner}.pop():`"
        diag = er.emit_with(reporter, er.ERR.CE2450, fault.span, name=name, reason=reason) \
            .help(way_out.format(name=name, take=take))
        _note_the_copy(diag, asked).emit()


def _key(span: Span) -> tuple[int, int, int, int]:
    return (span.line, span.col, span.end_line, span.end_col)


def _emit_read_after_move(reporter: Reporter, function: SlirFunction,
                          faults: list[MoveFault],
                          told: Optional[set[tuple[object, ...]]]) -> None:
    """One error at a move, with a note at each place that an earlier part of the statement
    reads where it is, after the move ran (#1408). The first in the source order gives the
    code: CE2401 for the local or a field of it, CE2412 for a part of an element, which views
    the storage of its array (#1620)."""
    faults = sorted(faults, key=lambda fault: _position(fault.use))
    first = faults[0]
    key = (reporter.filename, *_key(first.moved_at), er.ERR.CE2401.code)
    if told is not None:
        if key in told:
            return
        told.add(key)
    lines = _lines(reporter)
    name = _name_of(function, first.local, lines, first.moved_at)
    viewed = first.how == "element"
    reader = _reader_at(lines, first.use)
    diag = (er.emit_with(reporter, er.ERR.CE2412, first.moved_at, owner=name,
                         name=reader or _text(lines, first.use)) if viewed
            else er.emit_with(reporter, er.ERR.CE2401, first.moved_at, name=name))
    readers = []
    for fault in faults:
        place = _text(lines, fault.use) or name
        reader = _reader_at(lines, fault.use)
        readers.append(reader)
        when = ("when the interpolation joins its holes" if reader is None
                else f"by `{reader}`")
        use = "taken" if fault.how == "taken" else "read"
        event = "change" if fault.how == "element" else "move"
        diag.note_at(f"'{place}' is {use} here, {when}, after the {event}", fault.use)
    if viewed:
        diag.help("put the change on its own line before the statement, or keep the old "
                  "value in a `let` first")
    else:
        after = ("the interpolation" if all(reader is None for reader in readers)
                 else "the statement")
        diag.help(f"move '{name}' on its own line after {after}")
    diag.emit()


def _emit_moved(reporter: Reporter, function: SlirFunction, fault: MoveFault,
                name: str) -> None:
    """CE2405 with a note at the move. In a template, a value of a type parameter with no
    `Clone` moves: the help names the parameter that the fix goes on (#1070, R5)."""
    diag = er.emit_with(reporter, er.ERR.CE2405, fault.use, name=name)
    diag.note_at(f"'{name}' was moved here", fault.moved_at)
    param = _opaque_parameter(function, p.Local(fault.local))
    if param is not None:
        note_opaque(diag, param).help(
            f"a value of the type parameter '{param.written()}' moves, because a type "
            f"argument can own; add 'Clone' to {bound_place(param)} "
            f"({bound_hint(param, 'Clone')}) and hand over `{name}.clone()` before "
            f"the move")
    diag.emit()


def _emit_walk(reporter: Reporter, function: SlirFunction, walks: list[tuple[Fault, Walk]],
               others: list[Fault], owner: str, drops: AbstractSet[str]) -> None:
    """CE2412 for a change of the container that a walk of a `foreach` still walks (#956),
    with the words of the borrow pass: a note at the header of each loop, the notes of each
    other view that a `let` names, and the help to walk an independent value of a container
    iterator; in a template, the help names the type parameter that has no clone."""
    fault = walks[0][0]
    lines = _lines(reporter)
    texts = [source_text(reporter.body_source(), walk.walked) or "the iterator"
             for _, walk in walks]
    walked = texts[0]
    diag = er.emit_with(reporter, er.ERR.CE2412, fault.change.span, owner=owner, name=walked)
    for text, (_, walk) in zip(texts, walks, strict=True):
        diag.note_at(f"the loop walks '{text}' from here to the loop exit", walk.header)
    for other in others:
        if _is_named(function, other):
            _note_view(diag, function, lines, other, owner)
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


def of_a_walk(function: SlirFunction, fault: Fault) -> bool:
    """Whether the view of `fault` is the walk of a `foreach`, its item, or a view that the
    walk reads."""
    return _walk_of(function, fault) is not None or any(
        _begins_in_header(fault, walk) for walk in function.walks)


def _begins_in_header(fault: Fault, walk: Walk) -> bool:
    """Whether the view of `fault` begins between the start of the header of `walk` and its
    body: the item, a part of it, or an operand of the iterable."""
    return (_position(walk.header) <= _position(fault.loan_span)
            <= _position(walk.rounds))


def _walk_of(function: SlirFunction, fault: Fault) -> Optional[Walk]:
    """The walk whose rounds read the view of `fault` after the change."""
    return next((walk for walk in function.walks if fault.view is not None
                 and walk.view == fault.view and walk.header in fault.reads), None)


def _split_walks(function: SlirFunction, faults: list[Fault]
                 ) -> tuple[list[Fault], list[tuple[Fault, Walk]]]:
    """The faults of one change that are no part of a walk, and each walk that the change
    reaches. A view that begins in the header of such a walk is a part of the walk. A walk
    that reads a named view of `faults` is told by that view."""
    found = [(fault, walk) for fault in faults
             if (walk := _walk_of(function, fault)) is not None]
    named = {fault.view for fault in faults if _is_named(function, fault)}
    kept = sorted(((fault, walk) for fault, walk in found if walk.source is None
                   or walk.source[0] == walk.view or walk.source[0] not in named),
                  key=lambda each: _position(each[1].header))
    others = [fault for fault in faults if not any(
        fault.view == walk.view or _begins_in_header(fault, walk) for _, walk in found)]
    return others, kept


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
    addresses = address_locals(function)
    if any((local.view or local.id in addresses) and local.name == place
           for local in function.locals):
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
    """The short spelling of the reader of a temporary view (`_reader_at` its `loan_span`)."""
    return _reader_at(lines, fault.loan_span)


def _reader_at(lines: list[str], span: Span) -> Optional[str]:
    """The short spelling of the reader of the place at `span`, as the borrow pass spelled
    it, from the source around the place: `x.find(...)` for a receiver, `xs[...]` for the
    array of an index, `[s; ...]` for the value of a repeat, `f(...)` for an argument. None
    for a hole of an interpolation."""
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


def _name_of(function: SlirFunction, local: LocalId, lines: list[str], span: Span) -> str:
    """The source name of `local`. A temporary has no name: the source text of `span`, the
    place in the source where the diagnostic points, spells it. A diagnostic never names
    an internal local (gate `tests/unit/test_slir_report_names_no_temporary.py`)."""
    named = function.locals[local.index].name
    return named if named is not None else _text(lines, span) or "a temporary value"


def _name_of_place(function: SlirFunction, place: p.Place, lines: list[str],
                   span: Span) -> str:
    root = p.root_of(place)
    if isinstance(root, p.Global):
        return root.symbol.rpartition("$")[2] or root.symbol
    if isinstance(root, p.Local):
        return _name_of(function, root.id, lines, span)
    if isinstance(root, p.Capture) and 0 <= root.index < len(function.capture_names):
        return function.capture_names[root.index]
    return "a captured value"


def _name_of_part(function: SlirFunction, place: p.Place, lines: list[str],
                  span: Span) -> str:
    """The source spelling of `place`: the name of its root, then each step (`w.o`, `t.0`,
    `xs[0]`, `z.get()` for the value in an `Own`). A payload has no spelling, so the name
    ends at its enum, and a part of a value of a type parameter has none either. A temporary
    that takes a place (the iterator of a `foreach`) has the name of that place."""
    place = _taken_from(function, place)
    steps = p.with_bases(place)[::-1]
    start = next(at for at, each in enumerate(steps) if each == p.root_of(place))
    name = _name_of_place(function, place, lines, span)
    if re.search(r"\s", name) and len(steps) > start + 1:
        name = ""  # A temporary that the span of its statement spells: the part names itself.
    for step in steps[start + 1:]:
        if isinstance(step, p.Downcast):
            break
        if isinstance(step, p.Index):
            name += f"[{_name_of_index(function, step.index)}]"
        elif isinstance(step, p.Deref):
            name = f"{name}.get()"
        elif isinstance(step, p.Field):
            held = type_of_place(function, step.base)
            held = None if held is None else deref_type(held)
            if isinstance(held, StructType) and held.generic_base == "Own":
                continue
            fields = held.fields if isinstance(held, StructType) else ()
            if step.index >= len(fields):
                break
            name += f".{fields[step.index][0]}"
    return name.lstrip(".") or "a temporary value"


def _taken_from(function: SlirFunction, place: p.Place) -> p.Place:
    """`place`, or the same part of the place whose value the unnamed root of `place` took."""
    root = p.root_of(place)
    if not isinstance(root, p.Local) or function.locals[root.id.index].name is not None:
        return place
    source = next((stmt.rvalue.operand.place for block in function.blocks
                   for stmt in block.statements
                   if isinstance(stmt, st.Assign) and stmt.place == root
                   and isinstance(stmt.rvalue, r.Use) and isinstance(stmt.rvalue.operand, p.Move)),
                  None)
    return place if source is None else p.rebased(place, root, source)


def _name_of_index(function: SlirFunction, index: p.Operand) -> str:
    if isinstance(index, p.Const) and isinstance(index.constant, Int):
        return str(index.constant.value)
    local = index.place if isinstance(index, (p.Copy, p.Move)) else None
    named = function.locals[local.id.index].name if isinstance(local, p.Local) else None
    return named or ".."
