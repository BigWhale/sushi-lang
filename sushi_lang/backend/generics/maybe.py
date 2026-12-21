"""Built-in extension methods for Maybe<T> generic enum type."""

from typing import Any, Optional, TYPE_CHECKING, cast

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen
from sushi_lang.semantics.typesys import EnumType, Type
import llvmlite.ir as ir
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.semantics.generics.maybe import ensure_maybe_type_in_table


def emit_builtin_maybe_method(
    codegen: Any,
    method: str,
    maybe_value: ir.Value,
) -> ir.Value:
    """A method of `Maybe@(T)` that reads its receiver, over the value of its receiver
    (docs/design/ir.md 8.6). `expect` and `realise` are no call: SLIR lowering makes a
    switch on the tag of each one."""
    from sushi_lang.backend.generics.enum_methods_base import emit_enum_tag_check

    if method == "is_some":
        return codegen.utils.as_i8(emit_enum_tag_check(codegen, maybe_value, 0, "is_some"))
    if method == "is_none":
        return codegen.utils.as_i8(emit_enum_tag_check(codegen, maybe_value, 1, "is_none"))
    raise_internal_error("CE0094", method=method)


def emit_maybe_signature_method(
    codegen: Any,
    method: str,
    maybe_value: ir.Value,
    maybe_type: EnumType,
    argument: ir.Value,
    argument_type: Type,
    answer_type: EnumType,
) -> ir.Value:
    """A `Maybe@(T)` method that has a signature (docs/design/ir.md 8.3, 8.6), over the
    value of its receiver and of its argument. The method takes both (`Owned`). The answer
    type is the type of the destination of the call, because a method-level type parameter
    makes it depend on the argument."""
    if method == "or_err":
        return _emit_maybe_or_err(codegen, maybe_value, maybe_type, argument, argument_type,
                                  answer_type)
    raise_internal_error("CE0094", method=method)


def _emit_maybe_or_err(
    codegen: Any,
    maybe_value: ir.Value,
    maybe_type: EnumType,
    error_value: ir.Value,
    err_type: Type,
    result_type: EnumType,
) -> ir.Value:
    """Emit `m.or_err(nom e)`: `Some(v)` gives `Ok(v)`, and `None` gives `Err(e)`.

    The method owns the receiver and the error value. The payload moves into the `Ok`
    and the error value moves into the `Err`. On the `Some` path nothing holds the error
    value, so it is destroyed there.
    """
    from sushi_lang.backend.destructors import emit_value_destructor, needs_cleanup
    from sushi_lang.backend.generics.enum_methods_base import emit_enum_tag_check
    from sushi_lang.backend.generics.result_builder import (
        build_err_from_return_type, build_ok_variant)
    from sushi_lang.semantics.generics.results import result_ok_err
    from sushi_lang.semantics.typesys import BuiltinType

    some_index = maybe_type.get_variant_index("Some")
    if some_index is None:
        raise_internal_error("CE0092", enum=maybe_type.name)
    ok_type, _err = result_ok_err(result_type)
    builder = codegen.builder

    error_slot = entry_alloca(builder, codegen.types.ll_type(err_type), name="or_err_error")
    builder.store(error_value, error_slot)
    result_slot = entry_alloca(builder, codegen.types.ll_type(result_type),
                               name="or_err_result")
    is_some = emit_enum_tag_check(codegen, maybe_value, cast(int, some_index),
                                  "or_err_is_some")

    with builder.if_else(is_some) as (then_block, else_block):
        with then_block:
            payload = None
            if ok_type != BuiltinType.BLANK:
                _is_some, payload = codegen.functions.extract_value_from_result_enum(
                    maybe_value, codegen.types.ll_type(ok_type), ok_type)
            builder.store(build_ok_variant(codegen, result_type, payload), result_slot)
            if needs_cleanup(codegen, err_type):
                emit_value_destructor(codegen, error_slot, err_type)
        with else_block:
            error = builder.load(error_slot, name="or_err_error_value")
            builder.store(build_err_from_return_type(codegen, result_type, error),
                          result_slot)

    return builder.load(result_slot, name="or_err_value")


def ensure_maybe_type_exists(codegen: 'LLVMCodegen', value_type: Type) -> Optional[EnumType]:
    """Ensure that Maybe<T> exists in the enum table, creating it if necessary."""
    return ensure_maybe_type_in_table(codegen.enum_table, value_type, struct_table=codegen.struct_table.by_name)


def get_maybe_enum_type(codegen: 'LLVMCodegen', value_type: Type) -> ir.Type:
    """Get the LLVM type for Maybe<T> enum."""
    maybe_enum = ensure_maybe_type_exists(codegen, value_type)
    if maybe_enum is None:
        raise_internal_error("CE0047", type=str(value_type))

    return codegen.types.ll_type(maybe_enum)


def emit_maybe_some(codegen: 'LLVMCodegen', value_type: Type, value: ir.Value) -> ir.Value:
    """Emit Maybe.Some(value) constructor."""

    maybe_enum = ensure_maybe_type_exists(codegen, value_type)
    if maybe_enum is None:
        raise_internal_error("CE0047", type=str(value_type))

    tag = ir.Constant(codegen.types.i32, maybe_enum.get_variant_index("Some"))
    return _tagged_value(codegen, maybe_enum, tag, value)


def emit_maybe_of(codegen: 'LLVMCodegen', value_type: Type, found: ir.Value,
                  value: ir.Value) -> ir.Value:
    """`Maybe.Some(value)` when the i1 `found` is true, else `Maybe.None`, with no branch.

    The tag is a select and the value is stored in both cases, so LLVM folds each read of
    the answer to a scalar. A `None` holds the bytes of `value`, which no reader looks at.
    So `value` must own no memory, and it must be computed with no side effect.
    """
    maybe_enum = ensure_maybe_type_exists(codegen, value_type)
    if maybe_enum is None:
        raise_internal_error("CE0047", type=str(value_type))

    i32 = codegen.types.i32
    tag = codegen.builder.select(
        found, ir.Constant(i32, maybe_enum.get_variant_index("Some")),
        ir.Constant(i32, maybe_enum.get_variant_index("None")), name="maybe_tag")
    return _tagged_value(codegen, maybe_enum, tag, value)


def _tagged_value(codegen: 'LLVMCodegen', maybe_enum: EnumType, tag: ir.Value,
                  value: ir.Value) -> ir.Value:
    """One value of `maybe_enum` from the tag and the payload `value`."""
    builder = codegen.builder
    llvm_enum_type = codegen.types.get_enum_type(maybe_enum)
    enum_value = builder.insert_value(ir.Constant(llvm_enum_type, ir.Undefined), tag, 0,
                                      name="maybe_some_tag")
    packed_data = _packed_payload(codegen, llvm_enum_type.elements[1], value)
    return builder.insert_value(enum_value, packed_data, 1, name="maybe_some_value")


def _packed_payload(codegen: 'LLVMCodegen', data_array_type: ir.ArrayType,
                    value: ir.Value) -> ir.Value:
    """`value` at offset 0 of the payload words. A value that is one word needs no slot."""
    builder = codegen.builder
    if data_array_type.count == 1 and value.type == data_array_type.element:
        return builder.insert_value(ir.Constant(data_array_type, ir.Undefined), value, 0,
                                    name="packed_data")

    # ENTRY block: a Maybe built inside a loop must not grow the frame (BUGS.md B1).
    # The data member is a [K x i64] array (#300 phase 2), so the slot is 8-aligned.
    temp_alloca = entry_alloca(builder, data_array_type, "enum_data_temp")
    value_ptr = builder.bitcast(temp_alloca, ir.PointerType(value.type), name="value_ptr_typed")
    builder.store(value, value_ptr)
    return builder.load(temp_alloca, name="packed_data")


def emit_maybe_into(codegen: 'LLVMCodegen', value_type: Type, dest: ir.Value,
                    source: Optional[ir.Value] = None) -> None:
    """A `Maybe@(T)` built in the slot `dest`: `Maybe.Some` of the bytes of the value at
    `source`, or `Maybe.None` when `source` is None. No load of the whole value."""
    from sushi_lang.backend import enum_utils
    from sushi_lang.backend.types.arrays.runs import emit_aggregate_copy

    maybe_enum = ensure_maybe_type_exists(codegen, value_type)
    if maybe_enum is None:
        raise_internal_error("CE0047", type=str(value_type))
    variant = "None" if source is None else "Some"
    codegen.builder.store(ir.Constant(codegen.types.i32, maybe_enum.get_variant_index(variant)),
                          enum_utils.get_tag_ptr(codegen, dest, name="maybe_tag"))
    if source is None:
        return
    payload = enum_utils.variant_field_address(
        codegen, enum_utils.get_data_ptr(codegen, dest), value_type, 0, name="maybe_some")
    emit_aggregate_copy(codegen, payload, source, codegen.types.ll_type(value_type))


def emit_maybe_none(codegen: 'LLVMCodegen', value_type: Type) -> ir.Value:
    """Emit Maybe.None() constructor."""
    maybe_enum = ensure_maybe_type_exists(codegen, value_type)
    if maybe_enum is None:
        raise_internal_error("CE0047", type=str(value_type))

    llvm_enum_type = codegen.types.get_enum_type(maybe_enum)

    none_index = maybe_enum.get_variant_index("None")

    enum_value = ir.Constant(llvm_enum_type, ir.Undefined)

    tag = ir.Constant(codegen.types.i32, none_index)
    enum_value = codegen.builder.insert_value(enum_value, tag, 0, name="maybe_none_tag")

    # None variant has no associated data, so we just set an undefined data field
    data_array_type = llvm_enum_type.elements[1]  # [N x i8] array
    undef_data = ir.Constant(data_array_type, ir.Undefined)
    enum_value = codegen.builder.insert_value(enum_value, undef_data, 1, name="maybe_none_value")

    return enum_value
