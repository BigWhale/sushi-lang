"""How a Sushi type of a generated stdlib function crosses to C: its LLVM shape (#550).

The rows of `METHOD_SPECS` (`<collections/strings>`) hold their types in Sushi types. This
module turns such a type into the LLVM type that the generated function takes or answers.
The declared signature must byte-match what the generator emitted, which is why the
container types are built through the SAME helpers the generator used.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from llvmlite import ir

from sushi_lang.semantics.generics.tuples import is_tuple_type, tuple_elements
from sushi_lang.semantics.generics.types import GenericTypeRef
from sushi_lang.semantics.typesys import BuiltinType, DynamicArrayType

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen

# A `bool` crosses as i8, not i1: that is the ABI the generators emit, and the caller
# narrows with `as_i1` where a condition needs one.
_SCALARS = {
    BuiltinType.I8: lambda: ir.IntType(8),
    BuiltinType.I16: lambda: ir.IntType(16),
    BuiltinType.I32: lambda: ir.IntType(32),
    BuiltinType.I64: lambda: ir.IntType(64),
    BuiltinType.U8: lambda: ir.IntType(8),
    BuiltinType.U16: lambda: ir.IntType(16),
    BuiltinType.U32: lambda: ir.IntType(32),
    BuiltinType.U64: lambda: ir.IntType(64),
    BuiltinType.F32: lambda: ir.FloatType(),
    BuiltinType.F64: lambda: ir.DoubleType(),
    BuiltinType.BOOL: lambda: ir.IntType(8),
}


def llvm_value_type(ty) -> Optional[ir.Type]:
    """The LLVM type a Sushi type crosses as, BY VALUE, or None if it cannot."""
    from sushi_lang.sushi_stdlib.src.type_definitions import (
        get_byte_array_type, get_dynamic_array_type, get_maybe_type, get_string_type,
        get_tuple_type,
    )

    scalar = _SCALARS.get(ty)
    if scalar is not None:
        return scalar()
    if ty == BuiltinType.STRING:
        return get_string_type()
    if isinstance(ty, DynamicArrayType):
        if ty.base_type == BuiltinType.U8:
            return get_byte_array_type()
        element = llvm_value_type(ty.base_type)
        return None if element is None else get_dynamic_array_type(element)
    if isinstance(ty, GenericTypeRef) and ty.base_name == "Maybe" and len(ty.type_args) == 1:
        inner = llvm_value_type(ty.type_args[0])
        return None if inner is None else get_maybe_type(inner)
    if is_tuple_type(ty):
        elements = [llvm_value_type(element) for element in tuple_elements(ty)]
        return None if any(e is None for e in elements) else get_tuple_type(elements)
    return None


def as_param_value(codegen: 'LLVMCodegen', ty, value: ir.Value) -> ir.Value:
    """An aggregate BY VALUE, whatever shape the argument arrived in.

    A named local yields the descriptor already; a `peek` parameter is a reference and
    arrives as a pointer to one. The string method emitter builds its calls by hand and
    so does not pass through `cast_for_param`, which is where `emit_named_call`
    normalizes this.
    """
    expected = llvm_value_type(ty)
    if (expected is not None and isinstance(value.type, ir.PointerType)
            and value.type.pointee == expected):
        return codegen.builder.load(value, name="arg_by_value")
    return value
