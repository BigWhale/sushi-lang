"""Common Utilities for String Operations"""

from typing import Callable

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import (
    Flag, ascii_of, string_constant, string_size_i64, string_value,
)


# ==============================================================================
# Type Definitions
# ==============================================================================
# NOTE: get_string_types() is now imported from type_definitions.py
# This eliminates one of the 117+ duplicate type definitions across the codebase


# ==============================================================================
# External Function Declarations
# ==============================================================================
# NOTE: These have been moved to stdlib.src.libc_declarations
# Import them from there instead:
#   from sushi_lang.sushi_stdlib.src.libc_declarations import declare_malloc, declare_memcpy
#
# For backward compatibility during transition, re-export from libc_declarations:
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_malloc, declare_memcpy
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc


def allocate_and_copy_bytes(
    builder: ir.IRBuilder,
    malloc: ir.Function,
    memcpy: ir.Function,
    src_ptr: ir.Value,
    byte_count: ir.Value,
    i64: ir.IntType
) -> ir.Value:
    """Allocate `byte_count` bytes, an i64, and copy them from `src_ptr`."""
    new_data = emit_checked_malloc(builder, malloc, byte_count, name="new_data")

    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [new_data, src_ptr, byte_count, is_volatile])

    return new_data


def allocate_substring(
    builder: ir.IRBuilder,
    malloc: ir.Function,
    memcpy: ir.Function,
    src_data: ir.Value,
    start_offset: ir.Value,
    byte_length: ir.Value,
    i64: ir.IntType,
    ascii: Flag,
) -> ir.Value:
    """An owned string of the `byte_length` bytes at `start_offset`; both are i64. `ascii` is
    the ASCII bit of the answer. No bytes give the empty string of `empty_string`."""
    def copy(b: ir.IRBuilder) -> ir.Value:
        src_ptr = b.gep(src_data, [start_offset], name="src_ptr")
        new_data = allocate_and_copy_bytes(b, malloc, memcpy, src_ptr, byte_length, i64)
        return build_string_struct(b, new_data, byte_length, owned=1, ascii=ascii)

    return string_or_empty(builder, byte_length, copy)


def string_view(builder: ir.IRBuilder, string: ir.Value, offset: ir.Value, size: ir.Value,
                name: str = "view") -> ir.Value:
    """A view of the `size` bytes at `offset` of `string`, both i64: no copy, the owned bit
    clear, and the ASCII bit of `string`."""
    data = builder.gep(builder.extract_value(string, 0), [offset], name=f"{name}_data")
    return string_value(builder, data, size, owned=0, ascii=ascii_of(builder, string), name=name)


_EMPTY_DATA = "__sushi_empty_string"


def empty_string(module: ir.Module) -> ir.Constant:
    """The empty string: size 0 over the one static zero byte of `module`, not owned and
    ASCII. RAII frees no buffer of it, and `string_append` copies it before it grows."""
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


def build_string_struct(
    builder: ir.IRBuilder,
    data_ptr: ir.Value,
    size: ir.Value,
    owned: int,
    ascii: Flag,
    name: str = "result",
) -> ir.Value:
    """Build a string value over `data_ptr` with `size` bytes."""
    return string_value(builder, data_ptr, size, owned, ascii, name=name)


def clone_string_to_owned(
    builder: ir.IRBuilder,
    module: ir.Module,
    string_val: ir.Value,
) -> ir.Value:
    """Copy a string fat pointer's bytes into a fresh heap buffer, returning an owned string
    with the ASCII bit of `string_val`."""
    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    src_data = builder.extract_value(string_val, 0, name="clone_src_data")
    size = string_size_i64(builder, string_val, name="clone_size")
    new_data = emit_checked_malloc(builder, malloc, size, name="clone_data")
    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [new_data, src_data, size, is_volatile])
    return build_string_struct(builder, new_data, size, owned=1,
                               ascii=ascii_of(builder, string_val))
