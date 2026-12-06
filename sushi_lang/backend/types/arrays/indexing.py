"""The element address, the length and the slice view of an array or a string, and the char
at a byte range of a string (docs/design/ir.md 8.4, 8.7).

Each function takes the ADDRESS of the storage of a `T[N]`, a `T[]` or a `string` and its
semantic type, never a layout match. SLIR lowering placed the bounds check before each
access, so nothing here checks. A `T[]` descriptor field is read through the `gep_utils`
trio, the one descriptor GEP seam.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from llvmlite import ir
from sushi_lang.backend.string_chars import emit_char_count, emit_char_decode, emit_char_range
from sushi_lang.backend.string_layout import ascii_of, string_size_at, string_value

from sushi_lang.backend import gep_utils
from sushi_lang.backend.generics.list.types import get_list_data_ptr
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.type_predicates import is_instance_of
from sushi_lang.semantics.typesys import ArrayType, BuiltinType, DynamicArrayType, Type

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen

_STRING_DATA = 0


def element_address(codegen: 'LLVMCodegen', base: ir.Value, ty: Type,
                    index: ir.Value) -> ir.Value:
    """The address of element `index` of the array or the `List@(T)` at `base`."""
    if isinstance(ty, ArrayType):
        return gep_utils.gep_fixed_array_element(codegen, base, index, "elem_ptr")
    return gep_utils.gep_array_element(codegen, array_data(codegen, base, ty), index, "elem_ptr")


def array_length(codegen: 'LLVMCodegen', base: ir.Value, ty: Type) -> ir.Value:
    """The length of the array, the `List@(T)` or the string at `base`, as the stored
    `i64`."""
    if isinstance(ty, ArrayType):
        return ir.Constant(codegen.types.i64, ty.size)
    if ty == BuiltinType.STRING:
        return string_size_at(codegen.builder, base, name="string_len")
    if isinstance(ty, DynamicArrayType):
        return gep_utils.load_len(codegen, base, "array_len")
    if is_instance_of(ty, "List"):
        return gep_utils.load_len(codegen, base, "list_len")
    raise_internal_error("CE0000", detail=f"the length of {ty}, which is no array")


def char_length(codegen: 'LLVMCodegen', base: ir.Value) -> ir.Value:
    """The count of characters of the string at `base`, as an `i64`. It adds blocks."""
    return emit_char_count(codegen.builder, codegen.builder.load(base, name="string"))


def char_range(codegen: 'LLVMCodegen', base: ir.Value, start: ir.Value,
               end: Optional[ir.Value]) -> ir.Value:
    """The `[3 x i64]` of the characters `start..end` of the string at `base`: the two byte
    offsets and the check as 0 or 1 (`CharRange`, `emit_char_range`). With no `end` the end
    is the count. It adds blocks."""
    builder = codegen.builder
    first, last, ok = emit_char_range(builder, builder.load(base, name="string"), start, end)
    value: ir.Value = ir.Constant(ir.ArrayType(codegen.types.i64, 3), ir.Undefined)
    for index, part in enumerate((first, last, builder.zext(ok, codegen.types.i64))):
        value = builder.insert_value(value, part, index)
    return value


def char_decode(codegen: 'LLVMCodegen', base: ir.Value, start: ir.Value,
                end: ir.Value) -> ir.Value:
    """The `char` at the byte offsets `start..end` of the string at `base` (`CharDecode`,
    `emit_char_decode`), an i32. It adds blocks."""
    builder = codegen.builder
    return emit_char_decode(builder, builder.load(base, name="string"), start, end)


def slice_value(codegen: 'LLVMCodegen', base: ir.Value, ty: Type, start: ir.Value,
                end: ir.Value) -> ir.Value:
    """`data[start..end]`: the descriptor `{end - start, end - start, data + start}`, by
    value. It owns nothing: the array or the `List@(T)` keeps its storage (#1226). The
    bounds are i64, and the check before the slice proved `0 <= start <= end <= len`. A
    string gives a string view; its bounds are the byte offsets of a `CharRange`."""
    from sushi_lang.backend.types.arrays.utils import descriptor

    if ty == BuiltinType.STRING:
        return _string_view(codegen, base, start, end)
    if not (isinstance(ty, (ArrayType, DynamicArrayType)) or is_instance_of(ty, "List")):
        raise_internal_error("CE0000", detail=f"a slice of {ty}, which is no array")
    first = array_data(codegen, base, ty)
    data = gep_utils.gep_array_element(codegen, first, start, "slice_data")
    length = codegen.builder.sub(end, start, name="slice_len")
    return descriptor(codegen, first.type.pointee, length, length, data)


def _string_view(codegen: 'LLVMCodegen', base: ir.Value, start: ir.Value,
                 end: ir.Value) -> ir.Value:
    """The string `{data + start, end - start, owned=0, ascii}` over the byte offsets
    `start` and `end`. It keeps the ASCII bit."""
    builder = codegen.builder
    fat = builder.load(base, name="string")
    data = builder.gep(builder.extract_value(fat, _STRING_DATA, name="string_data"), [start],
                       name="view_data")
    size = builder.sub(end, start, name="view_size")
    return string_value(builder, data, size, owned=0, ascii=ascii_of(builder, fat),
                        name="string_view")


def array_data(codegen: 'LLVMCodegen', base: ir.Value, ty: Type) -> ir.Value:
    """The address of the first element of the array, the `List@(T)` or the string at
    `base`."""
    if isinstance(ty, ArrayType):
        zero = ir.Constant(codegen.types.i32, 0)
        return codegen.builder.gep(base, [zero, zero], name="first_elem")
    if is_instance_of(ty, "List"):
        return codegen.builder.load(get_list_data_ptr(codegen.builder, base), name="list_data")
    if isinstance(ty, DynamicArrayType):
        return codegen.builder.load(gep_utils.gep_dynamic_array_data(codegen, base),
                                    name="array_data")
    if ty == BuiltinType.STRING:
        return codegen.builder.load(gep_utils.gep_struct_field(codegen, base, _STRING_DATA),
                                    name="string_data")
    raise_internal_error("CE0000", detail=f"an element of {ty}, which is no array")
