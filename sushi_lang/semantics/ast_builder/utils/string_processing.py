"""String processing utilities for handling escape sequences and interpolation."""
from __future__ import annotations
import re
from typing import Callable, List, Optional, Tuple, Union, TYPE_CHECKING
from lark import Token

from sushi_lang.internals.errors import ERR
from sushi_lang.semantics.chars import SURROGATES

if TYPE_CHECKING:
    from sushi_lang.internals.report import Span
    from sushi_lang.internals.diagnostics import SushiError
    from sushi_lang.semantics.ast import Expr, InterpolatedString, StringLit
    from sushi_lang.semantics.ast_builder.builder import ASTBuilder


def strip_string_token(tok: Token) -> str:
    """Strip surrounding quotes from a STRING token (no interpolation)."""
    raw = str(tok.value)
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        raw = raw[1:-1]
    return raw


# A refused escape: its index in the raw text, its spelling, the code, the reason and the help.
RefuseEscape = Callable[[int, str, str, str, str], None]

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")

_LEGAL_ESCAPES_HELP = ("the escapes are \\n \\t \\r \\0 \\\\ \\\" \\' \\{ \\} \\xNN \\uNNNN; "
                       "write \\\\ for a backslash")


def _hex_value(text: str, digits: int) -> Optional[int]:
    """The value of `text` when it is exactly `digits` hex digits, else None."""
    if digits == 0 or len(text) != digits or not set(text) <= _HEX_DIGITS:
        return None
    return int(text, 16)


def process_string_escapes(raw_string: str, refuse: Optional[RefuseEscape] = None) -> str:
    r"""Process escape sequences in a string literal.

    A `\x` escape above `\x7f` and a `\u` escape of a surrogate go to `refuse` (CE6016).
    The text keeps the character the help asks for, and U+FFFD for a surrogate. An escape
    that is not in the table, and a `\x` or `\u` without its hex digits, go to `refuse`
    (CE6017); the text keeps the escape as written. The escape of a short `\x` or `\u` is
    the backslash, the letter and the hex digits that follow, and no more.
    """
    simple_escapes = {
        'n': '\n',
        't': '\t',
        'r': '\r',
        '\\': '\\',
        '"': '"',
        "'": "'",
        '0': '\0',
        '{': '{',
        '}': '}',
    }

    result = []
    i = 0
    while i < len(raw_string):
        if raw_string[i] == '\\' and i + 1 < len(raw_string):
            next_char = raw_string[i + 1]

            hex_digits = {'x': 2, 'u': 4}.get(next_char, 0)
            value = _hex_value(raw_string[i + 2:i + 2 + hex_digits], hex_digits)

            if next_char in simple_escapes:
                result.append(simple_escapes[next_char])
                i += 2
            elif value is not None and next_char == 'x':
                if value > 0x7f and refuse is not None:
                    refuse(i, raw_string[i:i + 4], ERR.CE6016.code,
                           "a '\\x' escape goes up to '\\x7f'",
                           f"write '\\u{value:04x}' for the character "
                           f"U+{value:04X}, or use a u8[] for the byte {value}")
                result.append(chr(value))
                i += 4
            elif value is not None:
                if value in SURROGATES:
                    if refuse is not None:
                        refuse(i, raw_string[i:i + 6], ERR.CE6016.code,
                               f"U+{value:04X} is a surrogate, and UTF-8 cannot encode it",
                               "write the character itself, or use a u8[] for bytes")
                    value = 0xFFFD
                result.append(chr(value))
                i += 6
            else:
                end, limit = i + 2, min(i + 2 + hex_digits, len(raw_string))
                while end < limit and raw_string[end] in _HEX_DIGITS:
                    end += 1
                escape = raw_string[i:end]
                if refuse is not None:
                    reason = (f"'\\{next_char}' needs {hex_digits} hex digits" if hex_digits
                              else "it is not in the escape table")
                    refuse(i, escape, ERR.CE6017.code, reason, _LEGAL_ESCAPES_HELP)
                result.append(escape)
                i = end
        else:
            result.append(raw_string[i])
            i += 1

    return ''.join(result)


def as_string_text(body: str) -> str:
    """`body` as the text of a string literal with no hole: a double quote and a brace
    take a backslash, `\\'` is `'`, and each other escape stays as written."""
    escaped = {"\\'": "'", '"': '\\"', "{": "\\{", "}": "\\}"}
    return re.sub(r"\\.|[\"{}]", lambda m: escaped.get(m[0], m[0]), body)


def _file_position(raw_string: str, index: int, span: 'Span') -> Tuple[int, int]:
    """The file line and column of `raw_string[index]`; `span` is the whole literal.

    A string literal can go across lines, so a character after a newline counts its
    column from the start of its own line and not from the opening quote.
    """
    before = raw_string[:index]
    newlines = before.count('\n')
    if newlines == 0:
        return span.line, span.col + 1 + index
    return span.line + newlines, index - before.rfind('\n')


# Strings nest three deep, as the lexer's STRING terminal reads them: a string in a hole of
# a string in a hole of a string has no holes.
STRING_DEPTH = 3

_STRING, _HOLE, _CHAR = range(3)


def _scan(raw: str, rule: int, level: int, start: int, depth: int) -> Optional[int]:
    """Where the part of `raw` that starts at `start` ends, or None when it does not end.

    A `_STRING` part answers the index after its closing quote; a `{` in it that opens a
    closed hole skips the hole, and any other `{` is text. A `_HOLE` part answers the index
    of its closing `}`; a string, a char literal or a brace pair in it is skipped whole.
    A `_CHAR` part answers the index after its closing `'`. A string at `level == depth`
    has no holes.

    Each step goes on to the next position (a tail step) or waits for one nested part.
    The answer of each (rule, level, position) is kept, so no suffix is read twice and the
    scan is linear. The stack holds the parts that wait; there is no recursion.
    """
    end = len(raw)
    memo: dict[Tuple[int, int, int], Optional[int]] = {}
    # Each frame: the rule, the level, the position, the tail positions read so far.
    stack: List[list] = [[rule, level, start, []]]
    nested: Optional[int] = None
    resuming = False
    while True:
        frame = stack[-1]
        rule, level, at, chain = frame
        answer: Optional[int] = None
        finished = False
        if resuming:
            resuming = False
            opener = raw[at]
            if nested is not None:
                at = nested + 1 if opener == '{' else nested
            elif rule == _STRING:
                at += 1
            else:
                finished = True
        while not finished:
            key = (rule, level, at)
            if key in memo:
                answer = memo[key]
                break
            chain.append(at)
            if at >= end:
                break
            char = raw[at]
            if char == '\\':
                at += 2
                continue
            if rule == _CHAR:
                if char == "'":
                    answer = at + 1
                    break
            elif rule == _STRING:
                if char == '"':
                    answer = at + 1
                    break
                if char == '{' and level < depth:
                    frame[2] = at
                    stack.append([_HOLE, level, at + 1, []])
                    break
            elif char == '}':
                answer = at
                break
            elif char in ('"', "'", '{'):
                frame[2] = at
                if char == '"':
                    stack.append([_STRING, level + 1, at + 1, []])
                elif char == "'":
                    stack.append([_CHAR, 0, at + 1, []])
                else:
                    stack.append([_HOLE, level, at + 1, []])
                break
            at += 1
        if stack[-1] is not frame:
            continue
        for position in chain:
            memo[(rule, level, position)] = answer
        stack.pop()
        if not stack:
            return answer
        nested = answer
        resuming = True


def string_end(raw: str, i: int, depth: int = STRING_DEPTH) -> Optional[int]:
    """The index after the string literal that opens at `raw[i]`, or None."""
    return _scan(raw, _STRING, 1, i + 1, depth)


def hole_end(raw: str, i: int, depth: int = STRING_DEPTH) -> Optional[int]:
    """The index of the `}` that closes the hole whose text starts at `raw[i]`, or None.

    The hole is in a string at the outer level.
    """
    return _scan(raw, _HOLE, 1, i, depth)


def parse_interpolated_string(
        raw_string: str, span: 'Span') -> Tuple[List[str], List['Span'], List[int]]:
    """Parse a string with {expression} interpolations.

    Answers the parts (text and hole by turns), the span of each hole, and the index in
    `raw_string` where each text part starts.
    """
    from sushi_lang.internals.diagnostics import SyntaxDiagnostic
    from sushi_lang.internals.report import Span

    parts = []
    expr_spans = []
    text_starts = [0]
    current_part: List[str] = []
    i = 0

    while i < len(raw_string):
        char = raw_string[i]

        if char == '\\':
            current_part.append(raw_string[i:i + 2])
            i += 2

        elif char == '{':
            parts.append(''.join(current_part))
            current_part = []

            expr_start = i + 1
            close = hole_end(raw_string, expr_start)
            if close is None:
                raise SyntaxDiagnostic("CE2026", span=span)
            i = close + 1

            expr_content = raw_string[expr_start:close]
            if not expr_content.strip():
                raise SyntaxDiagnostic("CE2038", span=span)

            parts.append(expr_content)
            # The hole is parsed with its blank space stripped, so its span starts
            # where the stripped text starts.
            text_start = expr_start + len(expr_content) - len(expr_content.lstrip())
            text_end = expr_start + len(expr_content.rstrip())
            line, col = _file_position(raw_string, text_start, span)
            end_line, end_col = _file_position(raw_string, text_end, span)
            expr_spans.append(Span(line=line, col=col, end_line=end_line, end_col=end_col))
            text_starts.append(i)

        else:
            current_part.append(char)
            i += 1

    parts.append(''.join(current_part))

    return parts, expr_spans, text_starts


def _moved_span(span: 'Span', base_span: 'Span') -> 'Span':
    """`span`, which counts from the start of a hole, moved to where the hole starts.

    Only the first line of the hole starts at the column of the hole; each later line
    starts at the start of its line in the file.
    """
    from sushi_lang.internals.report import Span

    line_offset = base_span.line - 1
    col_offset = base_span.col - 1
    return Span(
        line=span.line + line_offset,
        col=span.col + (col_offset if span.line == 1 else 0),
        end_line=span.end_line + line_offset,
        end_col=span.end_col + (col_offset if span.end_line == 1 else 0)
    )


def _move_diagnostic(diag: 'SushiError', base_span: 'Span') -> None:
    """Move every span of a diagnostic found in a hole to where the hole starts."""
    if diag.span is not None:
        diag.span = _moved_span(diag.span, base_span)
    diag.notes = [(message, None if at is None else _moved_span(at, base_span), filename)
                  for message, at, filename in diag.notes]


def apply_location_offset(node: object, base_span: 'Span') -> None:
    """Move every span under `node` by where the interpolation hole starts.

    The nodes come from a second parse of the hole's text alone, so every span they
    carry counts from the hole and not from the file. Every field of every node is
    read through `node_fields`, so a span field added later moves with no change here.
    A span in a list or a tuple field moves, and so does a span on a record a node
    holds (a lambda's `Param`). A typesys `Type` holds no span and is not read.
    """
    from dataclasses import fields, is_dataclass

    from sushi_lang.semantics.ast import Node
    from sushi_lang.internals.report import Span
    from sushi_lang.semantics.ast_walk import node_fields, walk_nodes
    from sushi_lang.semantics.typesys import Type

    # One node or record reached twice would be moved twice. The walk carries no guard
    # of its own, because it is a tree for every other reader; this one keeps its own.
    moved: set[int] = set()

    def moved_value(value: object) -> object:
        if isinstance(value, Span):
            return _moved_span(value, base_span)
        if isinstance(value, (list, tuple)):
            items = [moved_value(item) for item in value]
            if all(new is old for new, old in zip(items, value, strict=True)):
                return value
            return items if isinstance(value, list) else tuple(items)
        if (is_dataclass(value) and not isinstance(value, (type, Node, Type))
                and id(value) not in moved):
            moved.add(id(value))
            move_fields(value, ((f.name, getattr(value, f.name)) for f in fields(value)))
        return value

    def move_fields(owner: object, named_values) -> None:
        for name, value in list(named_values):
            new = moved_value(value)
            if new is not value:
                setattr(owner, name, new)

    def move_the_spans_of(current: Node) -> bool:
        if id(current) in moved:
            return False
        moved.add(id(current))
        move_fields(current, node_fields(current))
        return True

    walk_nodes(node, move_the_spans_of)


def parse_interpolation_expr(expr_text: str, ast_builder: 'ASTBuilder', fallback_span: 'Span') -> 'Expr':
    """Parse an interpolation expression string into an AST expression node."""
    from lark.exceptions import LarkError

    from sushi_lang.internals.diagnostics import SushiError, SyntaxDiagnostic
    from sushi_lang.internals.parse_errors import lark_to_diagnostic

    from sushi_lang.internals.parser import parse_hole

    # The parse of the hole's text alone gives spans that count from the hole, so each
    # diagnostic found in it moves, as each node does.
    found = len(ast_builder.deferred)
    try:
        tree = parse_hole(expr_text)
        expr_ast = ast_builder._expr(tree)
        for diag in ast_builder.deferred[found:]:
            _move_diagnostic(diag, fallback_span)
        apply_location_offset(expr_ast, fallback_span)
        return expr_ast
    except SushiError as e:
        _move_diagnostic(e, fallback_span)
        raise
    except LarkError as e:
        # The interpolation parser's spans are relative to the expression text, not
        # to the file, so the diagnostic points at the interpolation as a whole and
        # carries the parser's own complaint as a note.
        inner = lark_to_diagnostic(e)
        diag = SyntaxDiagnostic("CE6010", span=fallback_span, expr=expr_text)
        for message, _span, _filename in inner.notes:
            diag.note(message)
        raise diag from e


def escape_refuser(unquoted_value: str, span: 'Span', ast_builder: 'ASTBuilder',
                   literal_kind: str) -> Callable[[int], RefuseEscape]:
    """The `refuse` callback of `process_string_escapes` for the text of one quoted literal.

    `unquoted_value` is the text between the quotes, `span` is the whole literal, and
    `literal_kind` ("string" or "char") is the kind the message names. The callback for a part of the text that starts at `start` reports each refused escape at
    its own place in the file.
    """
    from sushi_lang.internals.diagnostics import SyntaxDiagnostic
    from sushi_lang.internals.report import Span

    def refuse_from(start: int) -> RefuseEscape:
        def refuse(index: int, escape: str, code: str, reason: str, help_text: str) -> None:
            line, col = _file_position(unquoted_value, start + index, span)
            end_line, end_col = _file_position(unquoted_value, start + index + len(escape), span)
            diag = SyntaxDiagnostic(code, span=Span(line, col, end_line, end_col),
                                    escape=escape, reason=reason,
                                    literal_kind=literal_kind)
            diag.help(help_text)
            ast_builder.recover(diag, None)
        return refuse
    return refuse_from


def parse_string_token(tok: Token, ast_builder: 'ASTBuilder') -> Union['StringLit', 'InterpolatedString']:
    """Parse a STRING token into either StringLit or InterpolatedString."""
    from sushi_lang.semantics.ast import StringLit, InterpolatedString
    from sushi_lang.internals.report import span_of

    raw_value = str(tok.value)
    unquoted_value = raw_value[1:-1]  # Strip opening and closing quotes
    span = span_of(tok)
    assert span is not None, "a string token from the lexer carries its position"
    refuse_from = escape_refuser(unquoted_value, span, ast_builder, "string")

    parts, expr_spans, text_starts = parse_interpolated_string(unquoted_value, span)
    if len(parts) == 1:
        return StringLit(value=process_string_escapes(parts[0], refuse_from(0)), loc=span)

    ast_parts: List[Union[str, Expr]] = []
    expr_index = 0

    for i, part in enumerate(parts):
        if i % 2 == 0:
            processed_string = process_string_escapes(part, refuse_from(text_starts[i // 2]))
            ast_parts.append(processed_string)
        else:
            expr_span = expr_spans[expr_index]
            expr_index += 1
            ast_parts.append(parse_interpolation_expr(part.strip(), ast_builder, expr_span))

    return InterpolatedString(parts=ast_parts, loc=span)
