"""Type Definitions"""

import llvmlite.ir as ir
from typing import Iterable, Tuple

from sushi_lang.backend.string_layout import string_type


def get_basic_types() -> Tuple[ir.IntType, ir.PointerType, ir.IntType, ir.IntType]:
    """Get commonly used basic LLVM types."""
    i8 = ir.IntType(8)
    i8_ptr = i8.as_pointer()
    i32 = ir.IntType(32)
    i64 = ir.IntType(64)
    return i8, i8_ptr, i32, i64


def get_string_type() -> ir.LiteralStructType:
    """The string value; `backend/string_layout.py` is its one definition."""
    return string_type()


def get_string_types() -> Tuple[ir.IntType, ir.PointerType, ir.IntType, ir.IntType, ir.LiteralStructType]:
    """Get all types commonly needed for string operations."""
    i8, i8_ptr, i32, i64 = get_basic_types()
    string_type = get_string_type()
    return i8, i8_ptr, i32, i64, string_type


def get_dynamic_array_type(element_type: ir.Type) -> ir.LiteralStructType:
    """The `T[]` descriptor `{i64 len, i64 cap, T* data}` for a given element type."""
    i64 = ir.IntType(64)
    return ir.LiteralStructType([i64, i64, element_type.as_pointer()])


def get_byte_array_type() -> ir.LiteralStructType:
    """Get the dynamic array type for byte arrays (u8[])."""
    i8 = ir.IntType(8)
    return get_dynamic_array_type(i8)


def get_datagram_type() -> ir.LiteralStructType:
    """The Datagram struct VALUE type: { u8[] data, string peer_ip, i32 peer_port }.

    Must stay in lockstep with the predefined struct in
    semantics/passes/collect/structs.py: the field ORDER is the layout.
    """
    i32 = ir.IntType(32)
    return ir.LiteralStructType([get_byte_array_type(), get_string_type(), i32])


def _payload_word_count(byte_size: int) -> int:
    """i64 words needed for `byte_size` payload bytes, minimum 1 (#300 phase 2)."""
    return max((byte_size + 7) // 8, 1)


def get_unit_enum_type() -> ir.LiteralStructType:
    """Get the LLVM type for a unit enum (enum with no associated data)."""
    i32 = ir.IntType(32)
    i64 = ir.IntType(64)
    return ir.LiteralStructType([i32, ir.ArrayType(i64, 1)])


def get_result_type(ok_type: ir.Type, err_type: ir.Type = None) -> ir.LiteralStructType:
    """Get the Result<T, E> enum type."""
    from sushi_lang.backend.expressions.memory import calculate_llvm_type_size

    i32 = ir.IntType(32)

    ok_size = calculate_llvm_type_size(ok_type)

    if err_type is not None:
        err_size = calculate_llvm_type_size(err_type)
        size_bytes = max(ok_size, err_size, 1)
    else:
        size_bytes = max(ok_size, 1)

    data_array = ir.ArrayType(ir.IntType(64), _payload_word_count(size_bytes))
    return ir.LiteralStructType([i32, data_array])


def get_maybe_type(some_type: ir.Type) -> ir.LiteralStructType:
    """Get the Maybe<T> enum type."""
    from sushi_lang.backend.expressions.memory import calculate_llvm_type_size

    i32 = ir.IntType(32)

    size_bytes = calculate_llvm_type_size(some_type)

    data_array = ir.ArrayType(ir.IntType(64), _payload_word_count(max(size_bytes, 1)))
    return ir.LiteralStructType([i32, data_array])


def get_tuple_type(element_types: Iterable[ir.Type]) -> ir.LiteralStructType:
    """The VALUE type of a tuple whose elements have these LLVM types, in order.

    The backend gives a tuple the identified struct `%"$Tuple<...>"` with this body, so
    the two have one size and one field order. A generator and a call site both build a
    tuple type here, and a tuple crosses inside a `Result` or a `Maybe` payload, sized by
    `calculate_llvm_type_size` like any other payload.
    """
    return ir.LiteralStructType(list(element_types))
