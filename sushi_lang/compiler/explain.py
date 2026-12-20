"""`sushic --explain CODE`: the registry entry of one diagnostic code, for a reader."""
from __future__ import annotations

import re
import shutil
import sys
import textwrap

from sushi_lang.internals.errors import REGISTRY, Category, ErrorMessage, Severity
from sushi_lang.internals.errors.runtime import printf_conversions
from sushi_lang.internals.styling import Palette, should_colour

_MAX_WIDTH = 80
_MIN_WIDTH = 40
_INDENT = "  "
_CODE_SPAN = re.compile(r"`[^`]+`")


def _message_text(message: ErrorMessage) -> str:
    """The message with named placeholders. A runtime text is a printf format, so each of
    its conversions gets a name too."""
    text = message.text
    if message.category is Category.RUNTIME:
        for conversion in printf_conversions(text):
            name = "{text}" if conversion.endswith("s") else "{number}"
            text = text.replace(conversion, name, 1)
    return text


def _wrap(text: str, width: int) -> str:
    return textwrap.fill(text, width=width, initial_indent=_INDENT,
                         subsequent_indent=_INDENT, break_long_words=False,
                         break_on_hyphens=False)


def render_explanation(message: ErrorMessage, p: Palette, width: int) -> str:
    """The report: the head line, the message, the description. The text is wrapped before
    it is painted, so colour changes no line break."""
    tint = p.red if message.severity is Severity.ERROR else p.yellow
    head = (f"{p.bold}{tint}{message.severity.value}{p.reset} "
            f"[{p.bold}{message.code}{p.reset}] {p.dim}{message.category.value}{p.reset}")
    summary = f"{p.bold}{_wrap(_message_text(message), width)}{p.reset}"
    description = _CODE_SPAN.sub(lambda span: f"{p.cyan}{span.group()}{p.reset}",
                                 _wrap(message.doc, width))
    return f"{head}\n\n{summary}\n\n{description}"


def print_explanation(code: str) -> int:
    """Print the report of a registered code to stdout."""
    columns = shutil.get_terminal_size((_MAX_WIDTH, 24)).columns
    width = max(_MIN_WIDTH, min(_MAX_WIDTH, columns))
    print(render_explanation(REGISTRY[code], Palette(should_colour(sys.stdout)), width))
    print()
    return 0
