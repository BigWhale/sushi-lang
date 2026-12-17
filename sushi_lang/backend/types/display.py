"""The derived string form of ONE value (`Display`), by its semantic type.

An interpolation hole, `print` and `println`, a field of a derived string form and an
explicit `to_str()` all ask this module, so a type prints the same in every position.
The order is the method-resolution order: a `Display` implementation wins, then the
derived function, then the primitive rule.

The form is the one a named construction writes: `Point(x: 1, y: 2)`, `Shape.Circle(5)`,
`Colour.Red`, `[1, 2, 3]`. A string HELD in a type prints in quotes, so that its bounds
are visible; a hole of its own prints it bare and never reaches here. A held `char`
prints in single quotes, and a hole of its own prints it bare. An `Own@(T)` prints its
payload.

A composite type gets one out-of-line `linkonce_odr` function that appends its form to
a buffer (`runtime/string_builder.py`), so a nested value is never copied twice and a
type that reaches itself prints by a call of the function it is in. The function writes
an integer with `backend/int_text.py` and a float with `sprintf`, into a stack slot: a
conversion helper that allocates registers its buffer with the print frame of the CALL
SITE, which is another function.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

import llvmlite.ir as ir
from sushi_lang.backend import gep_utils

from sushi_lang.backend import enum_utils
from sushi_lang.backend.expressions.memory import emit_byte_size_sum
from sushi_lang.backend.generics.container_walk import emit_container_walk
from sushi_lang.backend.generics.list.types import get_list_data_ptr
from sushi_lang.backend.int_text import emit_int_text_slot
from sushi_lang.backend.lifecycle import lifecycle_symbol
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.runtime import string_builder as sb
from sushi_lang.backend.string_chars import emit_char_utf8
from sushi_lang.backend.string_layout import Flag, ascii_of, string_size_i64
from sushi_lang.backend.types.contracts import (
    as_operand, contract_override, held_operand, takes_address)
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.contracts import DISPLAY
from sushi_lang.semantics.generics.tuples import is_tuple_type
from sushi_lang.semantics.type_predicates import is_instance_of
from sushi_lang.semantics.typesys import (
    ArrayType, BuiltinType, DynamicArrayType, EnumType, StructType, Type)

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


_INTEGER_SIGNED = {
    BuiltinType.I8: True, BuiltinType.I16: True, BuiltinType.I32: True,
    BuiltinType.I64: True, BuiltinType.U8: False, BuiltinType.U16: False,
    BuiltinType.U32: False, BuiltinType.U64: False,
}
_FLOAT_FORMATS = {BuiltinType.F32: "f32", BuiltinType.F64: "f64"}
_FLOAT_SLOT = 64


def emit_value_to_str(codegen: 'LLVMCodegen', value: ir.Value, ty: Type) -> ir.Value:
    """The string form of a value that is not a primitive, as a fresh owned string. A value
    of a type that moves by address may be its address."""
    override = contract_override(codegen, ty, DISPLAY)
    if override is not None:
        from sushi_lang.backend.types.contracts import call_override
        return call_override(codegen, override, [as_operand(codegen, value, ty)])
    buffer = sb.emit_new(codegen)
    emit_value_fmt(codegen, value, ty, buffer)
    return sb.emit_finish(codegen, buffer)


def emit_interpolation(codegen: 'LLVMCodegen',
                       parts: Sequence[tuple[ir.Value, Type]]) -> ir.Value:
    """An interpolation of parts that are evaluated already, as a fresh owned string.

    A string part goes in as its bytes, and every other part as its string form. The
    parts are only read, so the caller keeps each one.

    Each part that does not go through `Display` is formatted first (`_hole_text`), and
    the buffer is allocated once with the exact sum of their sizes. A part through
    `Display` has no known size: then each push can grow the buffer. The ASCII bit of the
    answer is the AND of the bits of the parts, and a part through `Display` gives a
    clear bit.
    """
    texts = [None if _through_display(codegen, ty) else _hole_text(codegen, value, ty)
             for value, ty in parts]
    grows = any(text is None for text in texts)
    buffer = sb.emit_new(codegen, _capacity(codegen, texts))
    push = sb.emit_push if grows else sb.emit_put
    ascii: Flag = 1
    for (value, ty), text in zip(parts, texts, strict=True):
        if text is None:
            emit_value_fmt(codegen, value, ty, buffer)
            ascii = 0
            continue
        data, size, part_ascii = text
        push(codegen, buffer, data, size)
        ascii = _and_flags(codegen.builder, ascii, part_ascii)
    return sb.emit_finish(codegen, buffer, ascii=ascii)


def _capacity(codegen: 'LLVMCodegen',
              texts: list[tuple[ir.Value, ir.Value, Flag] | None]) -> ir.Value:
    """The exact sum of the sizes of the formatted parts, an i64 that saturates."""
    sizes = [text[1] for text in texts if text is not None]
    if not sizes:
        return ir.Constant(codegen.types.i64, 0)
    total = sizes[0]
    for size in sizes[1:]:
        total = emit_byte_size_sum(codegen.builder, total, size, name="capacity")
    return total


def _through_display(codegen: 'LLVMCodegen', ty: Type) -> bool:
    """True when the hole of type `ty` goes through `Display`, not `_hole_text`."""
    if ty in (BuiltinType.STRING, BuiltinType.CHAR):
        return False
    if not isinstance(ty, BuiltinType) or contract_override(codegen, ty, DISPLAY) is not None:
        return True
    return (ty != BuiltinType.BOOL and ty not in _INTEGER_SIGNED
            and ty not in _FLOAT_FORMATS)


def _hole_text(codegen: 'LLVMCodegen', value: ir.Value,
               ty: Type) -> tuple[ir.Value, ir.Value, Flag]:
    """The bytes of a hole that does not go through `Display`: the address, the size (an i64) and the ASCII bit."""
    builder = codegen.builder
    if ty == BuiltinType.STRING:
        return (builder.extract_value(value, 0, name="hole_data"),
                string_size_i64(builder, value, name="hole_len"), ascii_of(builder, value))
    if ty == BuiltinType.CHAR:
        data, count = emit_char_utf8(codegen, value)
        return data, count, builder.icmp_unsigned("==", count, ir.Constant(count.type, 1),
                                                  name="char_ascii")
    if ty == BuiltinType.BOOL:
        word = codegen.runtime.formatting.emit_bool_to_string(value)
        return (builder.extract_value(word, 0, name="word_data"),
                string_size_i64(builder, word, name="word_len"), 1)
    data, size = _number_text(codegen, value, ty)
    return data, size, 1


def _and_flags(builder: ir.IRBuilder, left: Flag, right: Flag) -> Flag:
    if isinstance(left, int):
        return right if left else 0
    if isinstance(right, int):
        return left if right else 0
    return builder.and_(left, right, name="hole_ascii")


def emit_value_fmt(codegen: 'LLVMCodegen', value: ir.Value, ty: Type,
                   buffer: ir.Value) -> None:
    """Append the string form of a HELD value to the buffer. A value of a type that moves by
    address may be its address."""
    value = as_operand(codegen, value, ty)
    override = contract_override(codegen, ty, DISPLAY)
    if override is not None:
        from sushi_lang.backend.destructors import emit_string_destructor_from_value
        from sushi_lang.backend.types.contracts import call_override
        text = call_override(codegen, override, [value])
        sb.emit_push_string(codegen, buffer, text)
        emit_string_destructor_from_value(codegen, text)
        return
    if isinstance(ty, BuiltinType):
        _primitive_fmt(codegen, value, ty, buffer)
        return
    codegen.builder.call(_fmt_func(codegen, ty), [value, buffer])


def _primitive_fmt(codegen: 'LLVMCodegen', value: ir.Value, ty: BuiltinType,
                   buffer: ir.Value) -> None:
    if ty == BuiltinType.STRING:
        sb.emit_push_text(codegen, buffer, '"')
        sb.emit_push_string(codegen, buffer, value)
        sb.emit_push_text(codegen, buffer, '"')
        return
    if ty == BuiltinType.CHAR:
        sb.emit_push_text(codegen, buffer, "'")
        sb.emit_push(codegen, buffer, *emit_char_utf8(codegen, value))
        sb.emit_push_text(codegen, buffer, "'")
        return
    if ty == BuiltinType.BLANK:
        sb.emit_push_text(codegen, buffer, "~")
        return
    if ty == BuiltinType.BOOL:
        sb.emit_push_string(codegen, buffer,
                            codegen.runtime.formatting.emit_bool_to_string(value))
        return
    sb.emit_push(codegen, buffer, *_number_text(codegen, value, ty))


def _number_text(codegen: 'LLVMCodegen', value: ir.Value,
                 ty: BuiltinType) -> tuple[ir.Value, ir.Value]:
    """The text of a number in a stack slot: the address and the size, an i64. The text
    is ASCII. An integer goes through `emit_int_text_slot`, a float through `sprintf`."""
    builder = codegen.builder
    signed = _INTEGER_SIGNED.get(ty)
    if signed is not None:
        data, size, _ = emit_int_text_slot(codegen, value, signed, name="number_size")
        return data, size
    name = _FLOAT_FORMATS.get(ty)
    if name is None:
        raise_internal_error("CE0022", type=str(ty))
    if ty == BuiltinType.F32:
        value = builder.fpext(value, codegen.types.f64)
    slot = entry_alloca(builder, ir.ArrayType(codegen.types.i8, _FLOAT_SLOT),
                        name="number_text")
    zero = ir.Constant(codegen.types.i32, 0)
    text = builder.gep(slot, [zero, zero], name="number_text_ptr")
    written = builder.call(codegen.runtime.libc_strings.sprintf,
                           [text, codegen.runtime.formatting._get_format_string(name), value],
                           name="number_len")
    return text, builder.sext(written, codegen.types.i64, name="number_size")


def _display_name(ty: Type) -> str:
    """A type's name as the source writes it at a construction: the base, no arguments."""
    return getattr(ty, "generic_base", None) or ty.name


def _fmt_func(codegen: 'LLVMCodegen', ty: Type) -> ir.Function:
    """Get (or lazily emit) `void __sushi_fmt_<k>(T value, buffer*)` for one type, or
    `void __sushi_fmt_<k>(T* value, buffer*)` for a type that moves by address.

    Cached before the body is emitted, as `contracts._contract_func` is, so a nested
    value of the same type is a call of this function.
    """
    symbol = lifecycle_symbol("__sushi_fmt_", ty)
    cached = codegen._contract_funcs.get(symbol)
    if cached is not None:
        return cached

    llvm_type = codegen.types.ll_type(ty)
    if takes_address(codegen, ty):
        llvm_type = llvm_type.as_pointer()
    fn = ir.Function(codegen.module, ir.FunctionType(
        ir.VoidType(), [llvm_type, ir.PointerType(sb.buffer_type(codegen))]), name=symbol)
    fn.linkage = "linkonce_odr"
    codegen._contract_funcs[symbol] = fn

    saved_builder, saved_func = codegen.builder, codegen.func
    codegen.builder = ir.IRBuilder(fn.append_basic_block(name="entry"))
    codegen.func = fn
    try:
        value, buffer = fn.args
        _emit_fmt_body(codegen, value, ty, buffer)
        codegen.builder.ret_void()
    finally:
        codegen.builder, codegen.func = saved_builder, saved_func
    return fn


def _emit_fmt_body(codegen: 'LLVMCodegen', value: ir.Value, ty: Type,
                   buffer: ir.Value) -> None:
    """The form of `value`, or, for a type that moves by address, of the value at the
    address `value`."""
    builder = codegen.builder
    by_address = takes_address(codegen, ty)
    if isinstance(ty, EnumType):
        _enum_fmt(codegen, value, ty, buffer, by_address)
    elif isinstance(ty, StructType) and is_instance_of(ty, "Own"):
        zero = ir.Constant(codegen.types.i32, 0)
        slot = entry_alloca(builder, value.type, name="own_view")
        builder.store(value, slot)
        pointer = builder.load(builder.gep(slot, [zero, zero]), name="own_ptr")
        emit_value_fmt(codegen, builder.load(pointer, name="own_payload"),
                       ty.generic_args[0], buffer)
    elif isinstance(ty, StructType) and is_instance_of(ty, "List"):
        slot = entry_alloca(builder, value.type, name="list_view")
        builder.store(value, slot)
        _sequence_fmt(codegen, ty.generic_args[0],
                      builder.load(get_list_data_ptr(builder, slot), name="list_data"),
                      gep_utils.load_len(codegen, slot, "list_len", builder=builder),
                      buffer)
    elif isinstance(ty, StructType):
        # A tuple prints its elements alone: `(1, "a")`, the spelling of its literal.
        tuple_form = is_tuple_type(ty)
        sb.emit_push_text(codegen, buffer, "(" if tuple_form else f"{_display_name(ty)}(")
        for index, (name, field_type) in enumerate(ty.fields):
            prefix = ", " if index else ""
            sb.emit_push_text(codegen, buffer, prefix if tuple_form else f"{prefix}{name}: ")
            field = (held_operand(codegen, builder.gep(value, [_i32(codegen, 0),
                                                                _i32(codegen, index)]),
                                  field_type, "field")
                     if by_address else builder.extract_value(value, index))
            emit_value_fmt(codegen, field, field_type, buffer)
        sb.emit_push_text(codegen, buffer, ")")
    elif isinstance(ty, DynamicArrayType):
        _sequence_fmt(codegen, ty.base_type, builder.extract_value(value, 2),
                      gep_utils.extract_len(codegen, value, builder=builder), buffer)
    elif isinstance(ty, ArrayType):
        zero = ir.Constant(codegen.types.i32, 0)
        slot = value if by_address else entry_alloca(builder, value.type, name="array_view")
        if not by_address:
            builder.store(value, slot)
        _sequence_fmt(codegen, ty.base_type, builder.gep(slot, [zero, zero]),
                      ir.Constant(codegen.types.i64, ty.size), buffer)
    else:
        raise_internal_error("CE0022", type=str(ty))


def _sequence_fmt(codegen: 'LLVMCodegen', element_type: Type, data: ir.Value,
                  count: ir.Value, buffer: ir.Value) -> None:
    """`[a, b, c]`: the elements in order, a comma between two."""
    sb.emit_push_text(codegen, buffer, "[")

    def on_element(element_ptr: ir.Value, index: ir.Value) -> None:
        builder = codegen.builder
        not_first = builder.icmp_signed(">", index, ir.Constant(index.type, 0))
        with builder.if_then(not_first):
            sb.emit_push_text(codegen, buffer, ", ")
        emit_value_fmt(codegen, held_operand(codegen, element_ptr, element_type, "element"),
                       element_type, buffer)

    emit_container_walk(codegen, data, count, on_element, null_guard=True,
                        prefix="display_walk")
    sb.emit_push_text(codegen, buffer, "]")


def _enum_fmt(codegen: 'LLVMCodegen', value: ir.Value, ty: EnumType,
              buffer: ir.Value, by_address: bool) -> None:
    """`Enum.Variant`, and the payload by position in parentheses. With `by_address`,
    `value` is the address of the enum."""
    builder = codegen.builder
    if by_address:
        tag = builder.load(enum_utils.get_tag_ptr(codegen, value), name="display_tag")
    else:
        tag = enum_utils.extract_enum_tag(codegen, value, name="display_tag")
    data = None
    if any(variant.associated_types for variant in ty.variants):
        slot = value
        if not by_address:
            slot = entry_alloca(builder, value.type, name="display_enum")
            builder.store(value, slot)
        data = enum_utils.get_data_ptr(codegen, slot, "display_data")
    done = builder.append_basic_block(name="display_done")
    switch = builder.switch(tag, done)
    for index, variant in enumerate(ty.variants):
        case = builder.append_basic_block(name=f"display_{variant.name}")
        switch.add_case(ir.Constant(tag.type, index), case)
        builder.position_at_end(case)
        sb.emit_push_text(codegen, buffer, f"{_display_name(ty)}.{variant.name}")
        if variant.associated_types:
            sb.emit_push_text(codegen, buffer, "(")
            fields = _payload(codegen, data, variant.associated_types,
                              f"display_{variant.name}")
            for position, (field, field_type) in enumerate(
                    zip(fields, variant.associated_types, strict=True)):
                if position:
                    sb.emit_push_text(codegen, buffer, ", ")
                emit_value_fmt(codegen, field, field_type, buffer)
            sb.emit_push_text(codegen, buffer, ")")
        builder.branch(done)
    builder.position_at_end(done)


def _i32(codegen: 'LLVMCodegen', value: int) -> ir.Constant:
    return ir.Constant(codegen.types.i32, value)


def _payload(codegen: 'LLVMCodegen', data: ir.Value, types: Sequence[Type], name: str) -> list:
    """Each payload field of one variant, as `emit_value_fmt` takes it (`held_operand`)."""
    offsets = codegen.types.payload_field_offsets(list(types))
    return [held_operand(codegen, enum_utils.variant_field_address(codegen, data, ty, offset,
                                                                   name=f"{name}_{i}"),
                         ty, f"{name}_{i}")
            for i, (ty, offset) in enumerate(zip(types, offsets, strict=True))]
