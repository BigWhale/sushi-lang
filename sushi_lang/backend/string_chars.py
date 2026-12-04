"""The character count and the character-to-byte offset of a string value: the ONE entry
for each (docs/design/string-representation.md, "The ASCII bit").

With the ASCII bit set, the count is the size and a character index is a byte offset.
Without it, the call goes to the UTF-8 scan of the stdlib, `llvm_utf8_count` or
`llvm_utf8_byte_offset`. The builder must be at the end of its block: the entry adds blocks.
A module of the program that calls a scan defines it first (`define_char_scans`), with
`linkonce_odr` linkage, so it needs no stdlib unit; the definition of the stdlib wins at
the link.
"""
from __future__ import annotations

from typing import Callable

from llvmlite import ir

from sushi_lang.backend.string_layout import ascii_of, string_size_i64
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_extern

_I8_PTR = ir.IntType(8).as_pointer()
_I64 = ir.IntType(64)

UTF8_COUNT = "llvm_utf8_count"
UTF8_BYTE_OFFSET = "llvm_utf8_byte_offset"


def declare_utf8_count(module: ir.Module) -> ir.Function:
    """`i64 llvm_utf8_count(i8* data, i64 size)`."""
    return declare_extern(module, "llvm_utf8_count", _I64, [_I8_PTR, _I64])


def declare_utf8_byte_offset(module: ir.Module) -> ir.Function:
    """`i64 llvm_utf8_byte_offset(i8* data, i64 size, i64 char_index)`."""
    return declare_extern(module, "llvm_utf8_byte_offset", _I64, [_I8_PTR, _I64, _I64])


def define_char_scans(module: ir.Module) -> None:
    """Define the two UTF-8 scans in a module of the program, when the module has no
    definition and no declaration of them."""
    from sushi_lang.sushi_stdlib.src.collections.strings.intrinsics.utf8_byte_offset import (
        emit_utf8_byte_offset_intrinsic)
    from sushi_lang.sushi_stdlib.src.collections.strings.intrinsics.utf8_count import (
        emit_utf8_count_intrinsic)

    for name, emit in ((UTF8_COUNT, emit_utf8_count_intrinsic),
                       (UTF8_BYTE_OFFSET, emit_utf8_byte_offset_intrinsic)):
        if name not in module.globals:
            emit(module).linkage = "linkonce_odr"


def _ascii_or_scan(builder: ir.IRBuilder, fat: ir.Value, fast: ir.Value,
                   scan: Callable[[], ir.Value], name: str) -> ir.Value:
    """`fast` when the ASCII bit of `fat` is set, else the value of `scan`."""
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
    result = builder.phi(_I64, name=name)
    result.add_incoming(fast, fast_end)
    result.add_incoming(scanned, scan_end)
    return result


def emit_char_count(builder: ir.IRBuilder, fat: ir.Value) -> ir.Value:
    """The count of characters of the string value `fat`, an i64."""
    size = string_size_i64(builder, fat, name="scan_size")
    count = declare_utf8_count(builder.module)

    def scan() -> ir.Value:
        data = builder.extract_value(fat, 0, name="scan_data")
        return builder.call(count, [data, size])

    return _ascii_or_scan(builder, fat, size, scan, "char_count")


def emit_byte_offset(builder: ir.IRBuilder, fat: ir.Value, char_index: ir.Value) -> ir.Value:
    """The byte offset of the character `char_index` of the string value `fat`, an i64.
    An index equal to the count gives the size; an index out of `0..count` gives -1."""
    size = string_size_i64(builder, fat, name="scan_size")
    offset = declare_utf8_byte_offset(builder.module)
    in_range = builder.icmp_unsigned("<=", char_index, size)
    fast = builder.select(in_range, char_index, ir.Constant(_I64, -1))

    def scan() -> ir.Value:
        data = builder.extract_value(fat, 0, name="scan_data")
        return builder.call(offset, [data, size, char_index])

    return _ascii_or_scan(builder, fat, fast, scan, "byte_offset")
