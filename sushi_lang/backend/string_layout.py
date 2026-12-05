"""The string value `{i8* data, i64 size, i8 flags}`: its type, its size field, its flags and
its construction (ADR 0001, docs/design/string-representation.md).

The size field is an i64, and the surface `size()` answers it (`string_size_i64`). Every
string function reads the size at that width and counts in i64 (#1376): a loop counter, an
offset, a compare, a `malloc` or `mem*` count and a `write` count. `with_string_size` and
`string_value` sign-extend a narrower size. No other code reads or writes field 1.

The flags field holds two bits. `OWNED_BIT`: the value owns a heap buffer that RAII frees.
`ASCII_BIT`: every byte is below 0x80, so a character index is a byte offset. A clear
ASCII bit means "not known", and is always safe. `owned_of`, `ascii_of` and `with_flags`
are the only reads and writes of field 2 after the construction.
"""
from __future__ import annotations

from typing import Union

from llvmlite import ir

from sushi_lang.backend.stored_width import STORED_TYPE, as_stored_i64

DATA_FIELD = 0
SIZE_FIELD = 1
FLAGS_FIELD = 2

OWNED_BIT = 1
ASCII_BIT = 2

SIZE_TYPE = STORED_TYPE
_FLAGS_TYPE = ir.IntType(8)
_I1 = ir.IntType(1)

Flag = Union[int, ir.Value]

# The ABI layout: data at 0, size at 8, flags at 16, padding to the alignment 8. A string
# in an enum payload is `[3 x i64]`.
SIZE_OFFSET = 8
FLAGS_OFFSET = 16
STRING_BYTES = 24


def string_type() -> ir.LiteralStructType:
    """`{i8* data, i64 size, i8 flags}`; the owned bit is set for a heap buffer that RAII
    frees, and clear for a literal or a borrow."""
    return ir.LiteralStructType([ir.PointerType(ir.IntType(8)), SIZE_TYPE, _FLAGS_TYPE])


def string_size_i64(builder: ir.IRBuilder, value: ir.Value, name: str = "") -> ir.Value:
    """The size of a string value at its stored width, the i64."""
    return builder.extract_value(value, SIZE_FIELD, name=name)


def string_size_at(builder: ir.IRBuilder, address: ir.Value, name: str = "") -> ir.Value:
    """The size of the string at `address` at its stored width, the i64."""
    i32 = ir.IntType(32)
    slot = builder.gep(address, [ir.Constant(i32, 0), ir.Constant(i32, SIZE_FIELD)])
    return builder.load(slot, name=name)


def with_string_size(builder: ir.IRBuilder, value: ir.Value, size: ir.Value,
                     name: str = "") -> ir.Value:
    """`value` with the size `size`; an i32 size is sign-extended."""
    return builder.insert_value(value, as_stored_i64(builder, size), SIZE_FIELD, name=name)


def _flag_bits(builder: ir.IRBuilder, flag: Flag, bit: int) -> ir.Value:
    """`bit` when `flag` is set, else 0, as an i8. A flag is an `int` or an `i1` value."""
    if isinstance(flag, int):
        return ir.Constant(_FLAGS_TYPE, bit if flag else 0)
    if flag.type != _I1:
        raise TypeError(f"a string flag is an int or an i1, not {flag.type}")
    return builder.select(flag, ir.Constant(_FLAGS_TYPE, bit), ir.Constant(_FLAGS_TYPE, 0))


def _flags(builder: ir.IRBuilder, owned: Flag, ascii: Flag) -> ir.Value:
    if isinstance(owned, int) and isinstance(ascii, int):
        return ir.Constant(_FLAGS_TYPE, (OWNED_BIT if owned else 0) | (ASCII_BIT if ascii else 0))
    return builder.or_(_flag_bits(builder, owned, OWNED_BIT),
                       _flag_bits(builder, ascii, ASCII_BIT), name="string_flags")


def string_value(builder: ir.IRBuilder, data: ir.Value, size: ir.Value,
                 owned: Flag, ascii: Flag = False, name: str = "") -> ir.Value:
    """A string value over `data` with `size` bytes. Each flag is an `int` or an `i1`."""
    value = builder.insert_value(ir.Constant(string_type(), ir.Undefined), data, DATA_FIELD)
    value = with_string_size(builder, value, size)
    return builder.insert_value(value, _flags(builder, owned, ascii), FLAGS_FIELD, name=name)


def string_constant(data: ir.Constant, size: int, owned: int = 0,
                    ascii: bool = False) -> ir.Constant:
    """A string constant over the constant pointer `data`. Every field is concrete: on
    ARM64 `size` and the flags share one by-value argument register, so an undef field
    poisons the other."""
    flags = (OWNED_BIT if owned else 0) | (ASCII_BIT if ascii else 0)
    return ir.Constant.literal_struct([
        data, ir.Constant(SIZE_TYPE, size), ir.Constant(_FLAGS_TYPE, flags)])


def _flag_of(builder: ir.IRBuilder, fat: ir.Value, bit: int, name: str) -> ir.Value:
    flags = builder.extract_value(fat, FLAGS_FIELD, name=f"{name}_flags")
    masked = builder.and_(flags, ir.Constant(_FLAGS_TYPE, bit))
    return builder.icmp_unsigned("!=", masked, ir.Constant(_FLAGS_TYPE, 0), name=name)


def owned_of(builder: ir.IRBuilder, fat: ir.Value) -> ir.Value:
    """The owned bit of the string value `fat`, as an i1."""
    return _flag_of(builder, fat, OWNED_BIT, "string_owned")


def ascii_of(builder: ir.IRBuilder, fat: ir.Value) -> ir.Value:
    """The ASCII bit of the string value `fat`, as an i1."""
    return _flag_of(builder, fat, ASCII_BIT, "string_ascii")


def with_flags(builder: ir.IRBuilder, fat: ir.Value, owned: Flag, ascii: Flag,
               name: str = "") -> ir.Value:
    """`fat` with the two flags `owned` and `ascii`; each is an `int` or an `i1`."""
    return builder.insert_value(fat, _flags(builder, owned, ascii), FLAGS_FIELD, name=name)
