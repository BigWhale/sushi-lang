"""The character count, the character-to-byte offset, the byte range of the characters
`start..end` of a string value and the `char` at a byte range: the ONE entry for each
(docs/design/string-representation.md, "The ASCII bit"). The UTF-8 bytes of one `char` are
`emit_char_utf8`.

With the ASCII bit set, the count is the size and a character index is a byte offset.
Without it, the call goes to the UTF-8 scan of the stdlib, `llvm_utf8_count`,
`llvm_utf8_byte_offset` or `llvm_utf8_char_range`. The builder must be at the end of its
block: the entry adds blocks. A unit of the program that calls a scan outside a string
method links `<collections/strings>` (`CHAR_SCANS`, `semantics/stdlib_registry.py`).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Optional

from llvmlite import ir

from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.string_layout import ascii_of, string_size_i64
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_extern

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen

_I8_PTR = ir.IntType(8).as_pointer()
_I64 = ir.IntType(64)

UTF8_COUNT = "llvm_utf8_count"
UTF8_BYTE_OFFSET = "llvm_utf8_byte_offset"
UTF8_CHAR_RANGE = "llvm_utf8_char_range"


def declare_utf8_count(module: ir.Module) -> ir.Function:
    """`i64 llvm_utf8_count(i8* data, i64 size)`."""
    return declare_extern(module, "llvm_utf8_count", _I64, [_I8_PTR, _I64])


def declare_utf8_byte_offset(module: ir.Module) -> ir.Function:
    """`i64 llvm_utf8_byte_offset(i8* data, i64 size, i64 char_index)`."""
    return declare_extern(module, "llvm_utf8_byte_offset", _I64, [_I8_PTR, _I64, _I64])


def declare_utf8_char_range(module: ir.Module) -> ir.Function:
    """`{i64, i64} llvm_utf8_char_range(i8* data, i64 size, i64 start, i64 end)`."""
    return declare_extern(module, "llvm_utf8_char_range", ir.LiteralStructType([_I64, _I64]),
                          [_I8_PTR, _I64, _I64, _I64])


def _ascii_or_scan(builder: ir.IRBuilder, fat: ir.Value, fast: tuple[ir.Value, ...],
                   scan: Callable[[], tuple[ir.Value, ...]], name: str) -> tuple[ir.Value, ...]:
    """The values `fast` when the ASCII bit of `fat` is set, else the values of `scan`."""
    is_ascii = ascii_of(builder, fat)
    fast_end = builder.block
    scan_block = builder.append_basic_block(f"{name}_scan")
    done = builder.append_basic_block(f"{name}_done")
    builder.cbranch(is_ascii, done, scan_block)
    builder.position_at_end(scan_block)
    scanned = scan()
    scan_end = builder.block
    builder.branch(done)
    builder.position_at_end(done)
    results = []
    for fast_value, scan_value in zip(fast, scanned, strict=True):
        result = builder.phi(fast_value.type, name=name)
        result.add_incoming(fast_value, fast_end)
        result.add_incoming(scan_value, scan_end)
        results.append(result)
    return tuple(results)


def emit_char_count(builder: ir.IRBuilder, fat: ir.Value) -> ir.Value:
    """The count of characters of the string value `fat`, an i64."""
    size = string_size_i64(builder, fat, name="scan_size")
    count = declare_utf8_count(builder.module)

    def scan() -> tuple[ir.Value, ...]:
        data = builder.extract_value(fat, 0, name="scan_data")
        return (builder.call(count, [data, size]),)

    return _ascii_or_scan(builder, fat, (size,), scan, "char_count")[0]


def emit_byte_offset(builder: ir.IRBuilder, fat: ir.Value, char_index: ir.Value) -> ir.Value:
    """The byte offset of the character `char_index` of the string value `fat`, an i64.
    An index equal to the count gives the size; an index out of `0..count` gives -1."""
    size = string_size_i64(builder, fat, name="scan_size")
    offset = declare_utf8_byte_offset(builder.module)
    in_range = builder.icmp_unsigned("<=", char_index, size)
    fast = builder.select(in_range, char_index, ir.Constant(_I64, -1))

    def scan() -> tuple[ir.Value, ...]:
        data = builder.extract_value(fat, 0, name="scan_data")
        return (builder.call(offset, [data, size, char_index]),)

    return _ascii_or_scan(builder, fat, (fast,), scan, "byte_offset")[0]


def emit_char_range(builder: ir.IRBuilder, fat: ir.Value, start: ir.Value,
                    end: Optional[ir.Value]) -> tuple[ir.Value, ir.Value, ir.Value]:
    """`(start_byte, end_byte, ok)` of the characters `start..end` of the string value
    `fat`: two i64 byte offsets and an i1. `ok` is `0 <= start <= end <= count`; the offsets
    are valid only when it holds. With the ASCII bit the offsets are the indexes, else ONE
    forward scan finds both. With no `end` the end is the count: its offset is the size,
    only the offset `first` of the start is found (`emit_byte_offset`), and `ok` is the
    test `first >= 0`."""
    size = string_size_i64(builder, fat, name="scan_size")
    if end is None:
        first = emit_byte_offset(builder, fat, start)
        return first, size, builder.icmp_signed(">=", first, ir.Constant(_I64, 0))
    scan_range = declare_utf8_char_range(builder.module)
    fast_ok = builder.and_(builder.icmp_unsigned("<=", start, end),
                           builder.icmp_unsigned("<=", end, size))

    def scan() -> tuple[ir.Value, ...]:
        data = builder.extract_value(fat, 0, name="scan_data")
        found = builder.call(scan_range, [data, size, start, end], name="char_range")
        last = builder.extract_value(found, 1)
        return (builder.extract_value(found, 0), last,
                builder.icmp_signed(">=", last, ir.Constant(_I64, 0)))

    first, last, ok = _ascii_or_scan(builder, fat, (start, end, fast_ok), scan, "char_range")
    return first, last, ok


def emit_char_decode(builder: ir.IRBuilder, fat: ir.Value, start_byte: ir.Value,
                     end_byte: ir.Value) -> ir.Value:
    """The `char` (an i32) whose UTF-8 bytes are `start_byte..end_byte` of the string value
    `fat`; a `CharRange` gives the two offsets. With the ASCII bit it is the one byte,
    zero-extended. Else the count of bytes is `end_byte - start_byte`, and each byte after
    the lead adds six bits. The decode reads no byte at or past `end_byte`."""
    i32 = ir.IntType(32)
    data = builder.extract_value(fat, 0, name="decode_data")

    def byte(offset: ir.Value) -> ir.Value:
        place = builder.gep(data, [offset], name="decode_at")
        return builder.zext(builder.load(place, name="decode_byte"), i32)

    def const(value: int) -> ir.Constant:
        return ir.Constant(i32, value)

    lead = byte(start_byte)

    def decode() -> tuple[ir.Value, ...]:
        count = builder.sub(end_byte, start_byte, name="decode_count")
        last = builder.sub(end_byte, ir.Constant(_I64, 1), name="decode_last")
        mask = const(0x07)
        for width, bits in ((3, 0x0F), (2, 0x1F), (1, 0x7F)):
            alone = builder.icmp_unsigned("==", count, ir.Constant(_I64, width))
            mask = builder.select(alone, const(bits), mask, name="lead_mask")
        code_point = builder.and_(lead, mask)
        for step in (1, 2, 3):
            at = builder.add(start_byte, ir.Constant(_I64, step), name="decode_next")
            inside = builder.icmp_signed("<", at, end_byte)
            bits = builder.and_(byte(builder.select(inside, at, last)), const(0x3F))
            wider = builder.or_(builder.shl(code_point, const(6)), bits)
            code_point = builder.select(inside, wider, code_point, name="code_point")
        return (code_point,)

    return _ascii_or_scan(builder, fat, (lead,), decode, "char_decode")[0]


# The twin of `StringBuilder.push_char` (src_sushi/collections/string_builder.sushi); the fixture
# tests/strings/char_utf8_sweep holds the two equal.
def _utf8_widths(builder: ir.IRBuilder, code_point: ir.Value) -> tuple[ir.Value, ...]:
    """Whether the `char` `code_point` takes two, three and four UTF-8 bytes, as i1s."""
    return tuple(builder.icmp_unsigned(">=", code_point, ir.Constant(code_point.type, bound),
                                       name="utf8_wider") for bound in (0x80, 0x800, 0x10000))


def emit_char_utf8_count(builder: ir.IRBuilder, code_point: ir.Value) -> ir.Value:
    """The count of UTF-8 bytes of the `char` `code_point` (an i32): 1 to 4, an i64."""
    count = ir.Constant(_I64, 1)
    for wider in _utf8_widths(builder, code_point):
        count = builder.add(count, builder.zext(wider, _I64), name="utf8_count")
    return count


def emit_char_utf8(codegen: "LLVMCodegen", code_point: ir.Value) -> tuple[ir.Value, ir.Value]:
    """The UTF-8 bytes of the `char` `code_point` (an i32), in a stack slot of four bytes:
    the address of the first byte, and the count of bytes (1 to 4), an i64. The selects
    give each byte with no branch, and each byte goes into its slot as `byte as u8`."""
    from sushi_lang.backend.expressions.casts import cast_int_to_int
    builder = codegen.builder
    i32, i8 = ir.IntType(32), ir.IntType(8)

    def const(value: int) -> ir.Constant:
        return ir.Constant(i32, value)

    def lead(mark: int, shift: int) -> ir.Value:
        return builder.or_(const(mark), builder.lshr(code_point, const(shift)))

    def continuation(shift: int) -> ir.Value:
        bits = builder.and_(builder.lshr(code_point, const(shift)), const(0x3F))
        return builder.or_(const(0x80), bits)

    two, three, four = _utf8_widths(builder, code_point)
    count = emit_char_utf8_count(builder, code_point)
    first = builder.select(four, lead(0xF0, 18), builder.select(
        three, lead(0xE0, 12), builder.select(two, lead(0xC0, 6), code_point)))
    second = builder.select(four, continuation(12), builder.select(
        three, continuation(6), continuation(0)))
    third = builder.select(four, continuation(6), continuation(0))
    slot = entry_alloca(builder, ir.ArrayType(i8, 4), name="utf8_bytes")
    zero = ir.Constant(i32, 0)
    for index, byte in enumerate((first, second, third, continuation(0))):
        place = builder.gep(slot, [zero, const(index)], name="utf8_byte")
        builder.store(cast_int_to_int(codegen, byte, i8), place)
    return builder.gep(slot, [zero, zero], name="utf8_data"), count
