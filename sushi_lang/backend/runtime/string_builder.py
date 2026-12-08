"""A growable byte buffer that builds one string in linear time.

The derived string form (`Display`) writes a value piece by piece: a name, a field, a
separator. Concatenating the pieces copies the whole prefix at every step, so a long
array would print in quadratic time. The buffer appends instead, and doubles its
capacity when a piece does not fit.

The buffer is `{i8* data, i64 len, i64 cap}` in a stack slot. `emit_push` appends bytes
through one `linkonce_odr` function per module, and `emit_finish` hands the bytes over
as an owned string. A caller that knows a bound of the size gives it to `emit_new` as the
capacity: then the buffer is allocated once, and `emit_put` appends with no growth.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import Flag, owned_or_empty, string_size_i64

from sushi_lang.backend.expressions.memory import (
    at_least_capacity, emit_memcpy_bytes, emit_realloc_call, saturate_wrapped_need,
)
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.memory.heap import emit_malloc

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


_PUSH_SYMBOL = "__sushi_sb_push"
_MIN_CAPACITY = 16


def buffer_type(codegen: 'LLVMCodegen') -> ir.LiteralStructType:
    return ir.LiteralStructType([ir.PointerType(codegen.types.i8), codegen.types.i64,
                                 codegen.types.i64])


def emit_new(codegen: 'LLVMCodegen', capacity: Optional[ir.Value] = None) -> ir.Value:
    """A buffer in a stack slot of the current function; answers its address. With
    `capacity` (an i64), the buffer holds that many bytes before the first push; a
    capacity of 0 allocates nothing."""
    ty = buffer_type(codegen)
    builder = codegen.builder
    slot = entry_alloca(builder, ty, name="string_buffer")
    builder.store(ir.Constant(ty, [ir.Constant(ty.elements[0], None),
                                   ir.Constant(codegen.types.i64, 0),
                                   ir.Constant(codegen.types.i64, 0)]), slot)
    if capacity is None or _is_constant(capacity, 0):
        return slot
    data_slot, _, cap_slot = _slots(builder, slot)
    if _is_constant(capacity):
        builder.store(emit_malloc(codegen, builder, capacity), data_slot)
        builder.store(capacity, cap_slot)
        return slot
    with builder.if_then(builder.icmp_unsigned("!=", capacity, ir.Constant(capacity.type, 0),
                                               name="has_capacity")):
        builder.store(emit_malloc(codegen, builder, capacity), data_slot)
        builder.store(capacity, cap_slot)
    return slot


def emit_push(codegen: 'LLVMCodegen', buffer: ir.Value, data: ir.Value,
              length: ir.Value) -> None:
    """Append `length` bytes at `data` to the buffer."""
    codegen.builder.call(_push_func(codegen), [buffer, data, length])


def emit_put(codegen: 'LLVMCodegen', buffer: ir.Value, data: ir.Value,
             length: ir.Value) -> None:
    """Append `length` bytes at `data` to a buffer whose capacity holds them: no growth."""
    builder = codegen.builder
    data_slot, len_slot, _ = _slots(builder, buffer)
    old_len = builder.load(len_slot, name="put_len")
    end = builder.gep(builder.load(data_slot, name="put_data"), [old_len], name="put_end")
    with builder.if_then(builder.icmp_signed(">", length, ir.Constant(length.type, 0),
                                             name="put_has_bytes")):
        emit_memcpy_bytes(codegen, end, data, length)
    builder.store(builder.add(old_len, length, name="put_new_len"), len_slot)


def emit_push_string(codegen: 'LLVMCodegen', buffer: ir.Value, fat: ir.Value) -> None:
    """Append the bytes of a string value."""
    builder = codegen.builder
    emit_push(codegen, buffer, builder.extract_value(fat, 0, name="piece_data"),
              string_size_i64(builder, fat, name="piece_len"))


def emit_push_text(codegen: 'LLVMCodegen', buffer: ir.Value, text: str) -> None:
    """Append a piece of text the compiler knows."""
    if text:
        emit_push_string(codegen, buffer, codegen.runtime.strings.emit_string_literal(text))


def emit_finish(codegen: 'LLVMCodegen', buffer: ir.Value, ascii: Flag = 0) -> ir.Value:
    """The bytes as an owned string with the ASCII bit `ascii`. The buffer must not be read
    after this."""
    builder = codegen.builder
    data_slot, len_slot, _ = _slots(builder, buffer)
    data = builder.load(data_slot, name="built_data")
    length = builder.load(len_slot, name="built_len")
    return owned_or_empty(codegen, data, length, ascii)


def _slots(builder: ir.IRBuilder, buffer: ir.Value) -> tuple[ir.Value, ir.Value, ir.Value]:
    """The addresses of the data, the length and the capacity of the buffer."""
    i32 = ir.IntType(32)
    zero = ir.Constant(i32, 0)

    def field(index: int, name: str) -> ir.Value:
        return builder.gep(buffer, [zero, ir.Constant(i32, index)], name=name)

    return field(0, "data_slot"), field(1, "len_slot"), field(2, "cap_slot")


def _is_constant(value: ir.Value, number: Optional[int] = None) -> bool:
    if not isinstance(value, ir.Constant):
        return False
    return number is None or value.constant == number


def _push_func(codegen: 'LLVMCodegen') -> ir.Function:
    """`void __sushi_sb_push(buffer*, i8* data, i64 len)`, emitted once per module."""
    cached = codegen._contract_funcs.get(_PUSH_SYMBOL)
    if cached is not None:
        return cached

    i64 = codegen.types.i64
    i8_ptr = ir.PointerType(codegen.types.i8)
    fn = ir.Function(codegen.module, ir.FunctionType(
        ir.VoidType(), [ir.PointerType(buffer_type(codegen)), i8_ptr, i64]),
        name=_PUSH_SYMBOL)
    fn.linkage = "linkonce_odr"
    codegen._contract_funcs[_PUSH_SYMBOL] = fn

    saved_builder, saved_func = codegen.builder, codegen.func
    builder = codegen.builder = ir.IRBuilder(fn.append_basic_block(name="entry"))
    codegen.func = fn
    try:
        buffer, data, length = fn.args
        data_slot, len_slot, cap_slot = _slots(builder, buffer)
        old_len = builder.load(len_slot, name="old_len")
        cap = builder.load(cap_slot, name="cap")
        needed = saturate_wrapped_need(builder, builder.add(old_len, length, name="needed"),
                                       name="needed_fit")

        with builder.if_then(builder.icmp_signed(">", needed, cap, name="must_grow")):
            grown = at_least_capacity(builder, cap, needed)
            new_cap = builder.select(
                builder.icmp_signed("<", grown, ir.Constant(i64, _MIN_CAPACITY)),
                ir.Constant(i64, _MIN_CAPACITY), grown, name="new_cap")
            new_data = emit_realloc_call(codegen, builder.load(data_slot), new_cap)
            builder.store(new_data, data_slot)
            builder.store(new_cap, cap_slot)

        with builder.if_then(builder.icmp_signed(">", length, ir.Constant(i64, 0), name="has_bytes")):
            end = builder.gep(builder.load(data_slot, name="data"), [old_len], name="end")
            emit_memcpy_bytes(codegen, end, data, length)
        builder.store(needed, len_slot)
        builder.ret_void()
    finally:
        codegen.builder, codegen.func = saved_builder, saved_func
    return fn
