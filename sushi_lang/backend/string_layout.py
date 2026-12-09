"""The string value `{i8* data, i64 size, i8 flags}`: its type, its size field, its flags and
its construction (ADR 0001, docs/design/string-representation.md).

The size field is an i64, and the surface `size()` answers it (`string_size_i64`). Every
string function reads the size at that width and counts in i64 (#1376): a loop counter, an
offset, a compare, a `malloc` or `mem*` count and a `write` count. `with_string_size` and
`string_value` sign-extend a narrower size. No other code reads or writes field 1.

The flags field holds two bits. `OWNED_BIT`: the value owns a heap buffer that RAII frees.
`ASCII_BIT`: every byte is below 0x80, so a character index is a byte offset. A clear
ASCII bit means "not known", and is always safe. `owned_of`, `ascii_of`, `ascii_at` and
`with_flags` are the only reads and writes of field 2 after the construction.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Union

from llvmlite import ir

from sushi_lang.backend.stored_width import STORED_TYPE, as_stored_i64

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen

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


def string_view(builder: ir.IRBuilder, string: ir.Value, offset: ir.Value, size: ir.Value,
                name: str = "view") -> ir.Value:
    """A view of the `size` bytes at `offset` of the string value `string`, both i64: no
    copy, the owned bit clear, and the ASCII bit of `string`."""
    data = builder.gep(builder.extract_value(string, DATA_FIELD), [offset], name=f"{name}_data")
    return string_value(builder, data, size, owned=0, ascii=ascii_of(builder, string), name=name)


def whole_view(builder: ir.IRBuilder, string: ir.Value, name: str = "view") -> ir.Value:
    """All of the string value `string` as a view: the same bytes, the owned bit clear."""
    return with_flags(builder, string, 0, ascii_of(builder, string), name=name)


def string_constant(data: ir.Constant, size: int, owned: int = 0,
                    ascii: bool = False) -> ir.Constant:
    """A string constant over the constant pointer `data`. Every field is concrete: on
    ARM64 `size` and the flags share one by-value argument register, so an undef field
    poisons the other."""
    flags = (OWNED_BIT if owned else 0) | (ASCII_BIT if ascii else 0)
    return ir.Constant.literal_struct([
        data, ir.Constant(SIZE_TYPE, size), ir.Constant(_FLAGS_TYPE, flags)])


_EMPTY_DATA = "__sushi_empty_string"


def empty_string(module: ir.Module) -> ir.Constant:
    """The empty string: size 0 over the one static zero byte of `module`, not owned and
    ASCII. Its data pointer is never NULL, RAII frees no buffer of it, and `string_append`
    copies it before it grows."""
    data = module.globals.get(_EMPTY_DATA)
    if data is None:
        byte = ir.ArrayType(ir.IntType(8), 1)
        data = ir.GlobalVariable(module, byte, name=_EMPTY_DATA)
        data.linkage = "private"
        data.global_constant = True
        data.initializer = ir.Constant(byte, None)
    return string_constant(data.bitcast(ir.PointerType(ir.IntType(8))), 0, owned=0, ascii=True)


def string_or_empty(builder: ir.IRBuilder, size: ir.Value,
                    build: Callable[[ir.IRBuilder], ir.Value]) -> ir.Value:
    """`build(builder)`, a string of the i64 `size` bytes, or `empty_string` with no
    allocation when `size` is 0. The builder continues in a new block."""
    func = builder.function
    build_block = func.append_basic_block("build_string")
    join_block = func.append_basic_block("string_or_empty")
    empty_from = builder.block
    builder.cbranch(builder.icmp_unsigned("==", size, ir.Constant(size.type, 0), name="no_bytes"),
                    join_block, build_block)
    builder.position_at_end(build_block)
    built = build(builder)
    built_from = builder.block
    builder.branch(join_block)
    builder.position_at_end(join_block)
    result = builder.phi(built.type, name="string_or_empty")
    result.add_incoming(empty_string(builder.module), empty_from)
    result.add_incoming(built, built_from)
    return result


def owned_or_empty(codegen: "LLVMCodegen", data: ir.Value, size: ir.Value, ascii: Flag,
                   name: str = "") -> ir.Value:
    """The owned string over the heap buffer `data` of `size` bytes, or `empty_string` when
    `size` is 0: then the buffer (NULL or not) is freed. No empty answer has a NULL data
    pointer."""
    from sushi_lang.backend.memory.heap import emit_free  # heap -> constants -> this module

    builder = codegen.builder
    no_bytes = builder.icmp_unsigned("==", size, ir.Constant(size.type, 0), name="no_bytes")
    with builder.if_then(no_bytes):
        emit_free(builder, codegen, data)
    owned = string_value(builder, data, size, owned=1, ascii=ascii)
    return builder.select(no_bytes, empty_string(builder.module), owned, name=name)


def _bit_of(builder: ir.IRBuilder, flags: ir.Value, bit: int, name: str) -> ir.Value:
    masked = builder.and_(flags, ir.Constant(_FLAGS_TYPE, bit))
    return builder.icmp_unsigned("!=", masked, ir.Constant(_FLAGS_TYPE, 0), name=name)


def _flag_of(builder: ir.IRBuilder, fat: ir.Value, bit: int, name: str) -> ir.Value:
    flags = builder.extract_value(fat, FLAGS_FIELD, name=f"{name}_flags")
    return _bit_of(builder, flags, bit, name)


def owned_of(builder: ir.IRBuilder, fat: ir.Value) -> ir.Value:
    """The owned bit of the string value `fat`, as an i1."""
    return _flag_of(builder, fat, OWNED_BIT, "string_owned")


def ascii_of(builder: ir.IRBuilder, fat: ir.Value) -> ir.Value:
    """The ASCII bit of the string value `fat`, as an i1."""
    return _flag_of(builder, fat, ASCII_BIT, "string_ascii")


def ascii_at(builder: ir.IRBuilder, address: ir.Value, name: str = "string_ascii") -> ir.Value:
    """The ASCII bit of the string at `address`, as an i1. It loads only the flags."""
    i32 = ir.IntType(32)
    slot = builder.gep(address, [ir.Constant(i32, 0), ir.Constant(i32, FLAGS_FIELD)])
    return _bit_of(builder, builder.load(slot, name=f"{name}_flags"), ASCII_BIT, name)


def with_flags(builder: ir.IRBuilder, fat: ir.Value, owned: Flag, ascii: Flag,
               name: str = "") -> ir.Value:
    """`fat` with the two flags `owned` and `ascii`; each is an `int` or an `i1`."""
    return builder.insert_value(fat, _flags(builder, owned, ascii), FLAGS_FIELD, name=name)
