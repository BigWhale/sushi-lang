"""The built-in methods of `char` and the ASCII methods of `u8`, the string form of a
`char` and `char.from_u32`.

The rules are in docs/language-reference.md, the char section, and
docs/stdlib/text/ascii.md. A `char` is an i32 that holds a Unicode scalar value and a `u8`
is one byte, so each method is arithmetic on the value at the call, with no branch. The
`is_ascii_*` methods and the case maps read ASCII only.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.string_chars import emit_char_utf8, emit_char_utf8_count
from sushi_lang.backend.string_layout import string_value
from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.chars import MAX_SCALAR, SURROGATES
from sushi_lang.semantics.generics.primitives import (
    PRIMITIVE_METHOD_MAYBE, PRIMITIVE_METHOD_PARAMS, PRIMITIVE_METHOD_RETURNS)
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method

#: The Unicode White_Space property, as inclusive intervals of code points.
WHITE_SPACE = ((0x09, 0x0D), (0x20, 0x20), (0x85, 0x85), (0xA0, 0xA0), (0x1680, 0x1680),
               (0x2000, 0x200A), (0x2028, 0x2029), (0x202F, 0x202F), (0x205F, 0x205F),
               (0x3000, 0x3000))

#: The ASCII white space of `u8.is_ascii_space`: the set of C `isspace` in the C locale.
ASCII_SPACE = ((0x09, 0x0D), (0x20, 0x20))

#: The bases of `is_digit`: a digit is `0-9`, then `a-z` (or `A-Z`) from 10 to 35.
_BASES = (2, 36)


def _const(like: ir.Value, value: int) -> ir.Constant:
    return ir.Constant(like.type, value)


def _within(builder: ir.IRBuilder, value: ir.Value, low: int, high: int) -> ir.Value:
    """`low <= value <= high` as one unsigned compare, an i1."""
    offset = builder.sub(value, _const(value, low))
    return builder.icmp_unsigned("<=", offset, _const(value, high - low))


def _any_within(builder: ir.IRBuilder, value: ir.Value,
                intervals: Sequence[tuple[int, int]]) -> ir.Value:
    found = _within(builder, value, *intervals[0])
    for low, high in intervals[1:]:
        found = builder.or_(found, _within(builder, value, low, high))
    return found


def _folded_letter(builder: ir.IRBuilder, code_point: ir.Value) -> ir.Value:
    """The offset of an ASCII letter from `a`, either case: 0 to 25 for a letter. Setting
    bit 5 maps `A-Z` onto `a-z` and moves no other code point into that range."""
    return builder.sub(builder.or_(code_point, _const(code_point, 0x20)),
                       _const(code_point, ord("a")))


def _decimal(builder: ir.IRBuilder, code_point: ir.Value) -> ir.Value:
    """The offset of the code point from `0`: 0 to 9 for a decimal digit."""
    return builder.sub(code_point, _const(code_point, ord("0")))


def _below(builder: ir.IRBuilder, value: ir.Value, bound: int) -> ir.Value:
    return builder.icmp_unsigned("<", value, _const(value, bound))


def _is_ascii_alpha(builder: ir.IRBuilder, code_point: ir.Value, _args) -> ir.Value:
    return _below(builder, _folded_letter(builder, code_point), 26)


def _is_ascii_digit(builder: ir.IRBuilder, code_point: ir.Value, _args) -> ir.Value:
    return _below(builder, _decimal(builder, code_point), 10)


def _is_ascii_alnum(builder: ir.IRBuilder, code_point: ir.Value, args) -> ir.Value:
    return builder.or_(_is_ascii_digit(builder, code_point, args),
                       _is_ascii_alpha(builder, code_point, args))


def _is_ascii_hex(builder: ir.IRBuilder, code_point: ir.Value, args) -> ir.Value:
    return builder.or_(_is_ascii_digit(builder, code_point, args),
                       _below(builder, _folded_letter(builder, code_point), 6))


def _hex_value(builder: ir.IRBuilder, code_point: ir.Value, _args) -> tuple[ir.Value, ir.Value]:
    """The value of a hex digit, and an i1 that is set when the byte is one."""
    decimal = _decimal(builder, code_point)
    letter = _folded_letter(builder, code_point)
    is_decimal = _below(builder, decimal, 10)
    value = builder.select(is_decimal, decimal, builder.add(letter, _const(letter, 10)))
    return value, builder.or_(is_decimal, _below(builder, letter, 6))


def _is_digit(builder: ir.IRBuilder, code_point: ir.Value, args) -> ir.Value:
    """The digit value of the char (99 for no digit) below the base, and a base from 2 to
    36. Any other base answers false."""
    (base,) = args
    decimal = _decimal(builder, code_point)
    letter = _folded_letter(builder, code_point)
    value = builder.select(
        _below(builder, decimal, 10), decimal,
        builder.select(_below(builder, letter, 26),
                       builder.add(letter, _const(letter, 10)), _const(letter, 99)))
    in_base = builder.icmp_unsigned("<", value, base)
    return builder.and_(in_base, _within(builder, base, *_BASES))


def _shift_case(low: str, high: str, step: int) -> Callable[..., ir.Value]:
    def emit(builder: ir.IRBuilder, code_point: ir.Value, _args) -> ir.Value:
        changes = _within(builder, code_point, ord(low), ord(high))
        return builder.select(changes, builder.add(code_point, _const(code_point, step)),
                              code_point)
    return emit


_EMITTERS: dict[str, Callable[..., Any]] = {
    "is_ascii": lambda b, c, _a: _below(b, c, 0x80),
    "is_whitespace": lambda b, c, _a: _any_within(b, c, WHITE_SPACE),
    "is_digit": _is_digit,
    "utf8_len": lambda b, c, _a: emit_char_utf8_count(b, c),
    "is_ascii_digit": _is_ascii_digit,
    "is_ascii_upper": lambda b, c, _a: _within(b, c, ord("A"), ord("Z")),
    "is_ascii_lower": lambda b, c, _a: _within(b, c, ord("a"), ord("z")),
    "is_ascii_alpha": _is_ascii_alpha,
    "is_ascii_alnum": _is_ascii_alnum,
    "is_ascii_hex": _is_ascii_hex,
    "is_ascii_space": lambda b, c, _a: _any_within(b, c, ASCII_SPACE),
    "to_ascii_lower": _shift_case("A", "Z", 32),
    "to_ascii_upper": _shift_case("a", "z", -32),
    "hex_value": _hex_value,
}


def _method(prim_type: BuiltinType, name: str) -> Callable[..., ir.Value]:
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        expected = len(PRIMITIVE_METHOD_PARAMS.get(name, ()))
        if len(args) != expected:
            raise_internal_error("CE0023", method=name, expected=expected, got=len(args))
        builder = require_builder(codegen)
        answer = _EMITTERS[name](builder, receiver_value, args)
        returns = PRIMITIVE_METHOD_RETURNS[name][prim_type]
        if name in PRIMITIVE_METHOD_MAYBE:
            from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some
            value, present = answer
            some = emit_maybe_some(codegen, returns, value)
            none = emit_maybe_none(codegen, returns)
            return builder.select(present, some, none, name=name)
        if returns == BuiltinType.BOOL:
            return builder.zext(answer, codegen.types.ll_type(BuiltinType.BOOL))
        return answer
    return emitter


def emit_char_to_string(codegen: Any, code_point: ir.Value) -> ir.Value:
    """The string of one `char`: an owned copy of its UTF-8 bytes. The ASCII bit is set
    only for a char below 0x80, which is the one char of one byte."""
    from sushi_lang.backend.expressions.memory import emit_memcpy_bytes
    from sushi_lang.backend.memory.heap import emit_malloc
    builder = require_builder(codegen)
    data, count = emit_char_utf8(codegen, code_point)
    buffer = emit_malloc(codegen, builder, count)
    emit_memcpy_bytes(codegen, buffer, data, count)
    ascii = builder.icmp_unsigned("==", count, ir.Constant(count.type, 1), name="char_ascii")
    return string_value(builder, buffer, count, owned=1, ascii=ascii, name="char_text")


def emit_char_from_u32(codegen: Any, value: ir.Value) -> ir.Value:
    """`char.from_u32(v)`: `Maybe.Some` of the char when `v` is a Unicode scalar value,
    else `Maybe.None` (a surrogate, or a value above U+10FFFF)."""
    from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some
    builder = require_builder(codegen)
    below = _below(builder, value, SURROGATES.start)
    above = _within(builder, value, SURROGATES.stop, MAX_SCALAR)
    some = emit_maybe_some(codegen, BuiltinType.CHAR, value)
    none = emit_maybe_none(codegen, BuiltinType.CHAR)
    return builder.select(builder.or_(below, above), some, none, name="char_from_u32")


for _name in _EMITTERS:
    for _prim_type, _returns in PRIMITIVE_METHOD_RETURNS[_name].items():
        register_builtin_method(
            _prim_type,
            BuiltinMethod(
                name=_name,
                return_type=_returns,
                description=f"{_prim_type}: {_name}",
                llvm_emitter=_method(_prim_type, _name),
            ),
        )
