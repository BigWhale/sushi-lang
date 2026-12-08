"""The `char` type: which code points are Unicode scalar values, and how a diagnostic
spells one (docs/design/string-representation.md, the char section)."""
from __future__ import annotations

from typing import Optional

from sushi_lang.semantics.typesys import BuiltinType, Type

#: The largest Unicode scalar value.
MAX_SCALAR = 0x10FFFF

#: The surrogates: code points that are no scalar value, and that UTF-8 cannot encode.
SURROGATES = range(0xD800, 0xE000)


def is_scalar(value: int) -> bool:
    """Whether `value` is a Unicode scalar value: a code point that is no surrogate."""
    return 0 <= value <= MAX_SCALAR and value not in SURROGATES


def is_char_cast(source: Optional[Type], target: Optional[Type]) -> bool:
    """`c as u32`: the one cast of a `char`, to its code point, with no loss. The way back
    can fail, so it is `char.from_u32`, which answers a Maybe."""
    return source == BuiltinType.CHAR and target == BuiltinType.U32


_ESCAPES = {0: "\\0", 9: "\\t", 10: "\\n", 13: "\\r", 39: "\\'", 92: "\\\\"}


def spell_char(value: int) -> str:
    """The char literal that writes `value`, quotes included: an escape for a control
    character and for a character that does not print, else the character itself. A
    character above U+FFFF that does not print has no escape: it is `U+10FFFF`, with no
    quotes."""
    if value in _ESCAPES:
        return f"'{_ESCAPES[value]}'"
    character = chr(value)
    if character.isprintable():
        return f"'{character}'"
    if value < 0x80:
        return f"'\\x{value:02x}'"
    if value <= 0xFFFF:
        return f"'\\u{value:04x}'"
    return f"U+{value:04X}"
