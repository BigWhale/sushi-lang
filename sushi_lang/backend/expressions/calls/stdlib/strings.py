"""Standard library string method call emission, from the method's row (#828).

`METHOD_SPECS` holds each method's arguments and return in Sushi types. This module
turns the row into the LLVM signature through `llvm_value_type`, and the emitters of
`backend/runtime/string_methods.py` define each function with that signature.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

from llvmlite import ir
from sushi_lang.backend.expressions.calls.stdlib.signatures import as_param_value, llvm_value_type
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.ffi_boundary import STRING_ASCII_BIT_METHOD, STRING_BYTE_VIEW_METHOD
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.backend.utils import require_builder
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.semantics.string_methods import METHOD_SPECS, MethodSpec

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


def string_method_function_type(spec: MethodSpec) -> ir.FunctionType:
    """The LLVM type of the emitted `string_<name>`: the receiver, then the arguments."""
    sushi_types = (spec.returns, BuiltinType.STRING, *spec.arg_types)
    types = [llvm_value_type(ty) for ty in sushi_types]
    for sushi_type, llvm_type in zip(sushi_types, types, strict=True):
        if llvm_type is None:
            raise_internal_error("CE0145", type=display_type(sushi_type))
    return_type, *param_types = types
    return ir.FunctionType(return_type, param_types)


def emit_string_append(codegen: 'LLVMCodegen', address: ir.Value, piece: ir.Value) -> None:
    """`s := s.concat(x)`, the concat peephole (docs/design/ir.md 8.9): `string_append` of
    the value at `address` and of `piece`, into `address`. It grows a buffer that the
    string owns in place, and copies one that it does not own."""
    from sushi_lang.backend.runtime.string_methods import emit_string_append as append_function

    require_builder(codegen)
    old = codegen.builder.load(address, name="appended_to")
    append = append_function(codegen.module)
    codegen.builder.store(codegen.builder.call(append, [old, piece], name="appended"),
                          address)


def emit_stdlib_string_call(
    codegen: 'LLVMCodegen',
    method: str,
    receiver_value: ir.Value,
    arg_values: list[ir.Value],
) -> ir.Value:
    """Emit a call to a built-in string method from the values of its operands.

    A value that arrives by pointer (a `peek` receiver) is loaded to the
    value that the emitted function takes. The i64 of an index position is passed as it is.
    `is_empty`, `clone`, `as_bytes` and the two stdlib-only methods (the byte view and the
    ASCII bit) are inline, with no call. `emit_string_method` emits each method of `METHOD_SPECS`.
    """
    from sushi_lang.backend.runtime.string_methods import (
        emit_ascii_bit, emit_is_empty, emit_string_method)

    require_builder(codegen)
    receiver = as_param_value(codegen, BuiltinType.STRING, receiver_value)
    if method == "is_empty":
        return emit_is_empty(codegen.builder, receiver)
    if method == STRING_ASCII_BIT_METHOD:
        return emit_ascii_bit(codegen.builder, receiver)
    if method == "clone":
        from sushi_lang.backend.ownership import copy_out
        return copy_out(codegen, receiver, BuiltinType.STRING)
    if method == "as_bytes":
        from sushi_lang.backend.string_layout import DATA_FIELD, string_size_i64
        from sushi_lang.backend.types.arrays.utils import descriptor
        data = codegen.builder.extract_value(receiver, DATA_FIELD, name="as_bytes_data")
        size = string_size_i64(codegen.builder, receiver, name="as_bytes_size")
        return descriptor(codegen, codegen.types.i8, size, size, data)
    if method == STRING_BYTE_VIEW_METHOD:
        from sushi_lang.backend.string_layout import string_view
        start, size = arg_values
        return string_view(codegen.builder, receiver, start, size, name="byte_view")

    spec = METHOD_SPECS.get(method)
    if spec is None:
        raise_internal_error("CE0077", method=method)

    values = [codegen.utils.require_index(value) if at in spec.indexes else value
              for at, value in enumerate(arg_values)]
    args = [as_param_value(codegen, ty, value)
            for ty, value in zip(spec.arg_types, values, strict=True)]
    return emit_string_method(codegen.builder, method, receiver, args)
