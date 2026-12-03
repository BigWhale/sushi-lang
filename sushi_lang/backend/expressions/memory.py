"""Memory management operations for the Sushi language compiler."""
from __future__ import annotations
import enum
from typing import TYPE_CHECKING, Optional

from llvmlite import ir
from sushi_lang.backend.string_layout import string_size_i64
from sushi_lang.semantics.type_predicates import is_instance_of
from sushi_lang.backend.constants import INT64_BIT_WIDTH
from sushi_lang.semantics.typesys import (
    ArrayType, StructType, DynamicArrayType, EnumType, Type,
)
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.backend.memory.heap import emit_malloc
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.types.core.sizing import align_up
from sushi_lang.backend.generics.container_walk import emit_container_walk
from sushi_lang.backend import gep_utils

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


def get_element_size_constant(codegen: 'LLVMCodegen', element_type: ir.Type) -> ir.Value:
    """Get the size in bytes of an element type as an LLVM constant."""
    # Read the width off the type. The chain of `==` comparisons that stood here named
    # i32 and i8 and no other integer, so `i16[]`, `i64[]`, `u16[]`, `u64[]` and the four
    # matching `List@(T)` instantiations reached the CE0079 below -- an internal error on
    # ordinary code (#375). `calculate_llvm_type_size` was total over `ir.IntType` all
    # along, which is what made the two siblings disagree.
    if isinstance(element_type, ir.IntType):
        return ir.Constant(codegen.types.i32, element_type.width // 8)
    elif isinstance(element_type, ir.PointerType):
        return ir.Constant(codegen.types.i32, 8)  # pointer = 8 bytes (64-bit)
    elif isinstance(element_type, ir.FloatType):
        return ir.Constant(codegen.types.i32, 4)  # f32 = 4 bytes
    elif isinstance(element_type, ir.DoubleType):
        return ir.Constant(codegen.types.i32, 8)  # f64 = 8 bytes

    # `getelementptr(null, 1)` is the offset of the second element, i.e. one element's
    # padded size. BaseStructType, not LiteralStructType: a user struct is an IDENTIFIED
    # type and a SIBLING rather than a subclass, so the narrower check sent every one to
    # the CE0079 below (#257). A fixed array (`List@(i32[3])`) is an aggregate too (#884).
    elif isinstance(element_type, (ir.types.BaseStructType, ir.ArrayType)):
        null_ptr = ir.Constant(ir.PointerType(element_type), None)
        size_gep = codegen.builder.gep(
            null_ptr,
            [ir.Constant(codegen.types.i64, 1)],
            name="size_gep"
        )
        size_i64 = codegen.builder.ptrtoint(size_gep, codegen.types.i64, name="size_i64")
        size_i32 = codegen.builder.trunc(size_i64, codegen.types.i32, name="size_i32")
        return size_i32

    else:
        raise_internal_error("CE0079", type=str(element_type))


def emit_byte_size(codegen: 'LLVMCodegen', count: ir.Value, element_llvm_type: ir.Type,
                   name: str = "byte_size",
                   builder: Optional[ir.IRBuilder] = None) -> ir.Value:
    """The byte size of `count` elements, as an i64.

    The count and the element size widen to i64 BEFORE the multiply. A product that no
    `u64` holds becomes the `u64` maximum, so `malloc` or `realloc` answers NULL and the
    program stops with RE2021. A wrapped product would give a buffer that is too small.
    """
    b = builder if builder is not None else codegen.builder
    i64 = codegen.types.i64
    element_size = get_element_size_constant(codegen, element_llvm_type)
    if isinstance(count, ir.Constant) and isinstance(element_size, ir.Constant):
        product = (count.constant % (1 << count.type.width)) * element_size.constant
        if product < (1 << 64):
            return ir.Constant(i64, product)
    count_i64 = count if count.type == i64 else b.zext(count, i64, name=f"{name}_count")
    size_i64 = b.zext(element_size, i64, name=f"{name}_stride")
    return emit_byte_size_product(b, count_i64, size_i64, name=name)


def emit_byte_size_product(builder: ir.IRBuilder, count: ir.Value, size: ir.Value,
                           name: str = "byte_size") -> ir.Value:
    """`count * size` bytes, two i64 read as unsigned. A product that no `u64` holds
    becomes the `u64` maximum, so `malloc` or `realloc` answers NULL (RE2021)."""
    return _saturated(builder, builder.umul_with_overflow(count, size, name=f"{name}_product"),
                      name)


def emit_byte_size_sum(builder: ir.IRBuilder, left: ir.Value, right: ir.Value,
                       name: str = "byte_size") -> ir.Value:
    """`left + right` bytes, saturated to the `u64` maximum as `emit_byte_size_product` is."""
    return _saturated(builder, builder.uadd_with_overflow(left, right, name=f"{name}_sum"),
                      name)


def _saturated(builder: ir.IRBuilder, with_overflow: ir.Value, name: str) -> ir.Value:
    return builder.select(builder.extract_value(with_overflow, 1),
                          ir.Constant(with_overflow.type.elements[0], -1),
                          builder.extract_value(with_overflow, 0), name=name)


def calculate_llvm_type_size(llvm_type: 'ir.Type') -> int:
    """The ABI size in bytes of an LLVM type, padding included, as the data layout gives it.

    A struct is laid out field by field at each field's alignment, then rounded up to its
    own alignment, so a string `{i8*, i64, i8}` is 24 and not 17 (#145), and a tuple
    `(i32, u64, u64, i32)` is 32 and not 24. A generator copies this many bytes into a
    Result or Maybe payload, so a short answer cuts the last field off.
    """
    if isinstance(llvm_type, ir.types.BaseStructType):
        offset = 0
        for element_type in llvm_type.elements:
            offset = align_up(offset, _llvm_type_alignment(element_type))
            offset += calculate_llvm_type_size(element_type)
        return align_up(offset, _llvm_type_alignment(llvm_type))
    if isinstance(llvm_type, ir.ArrayType):
        return calculate_llvm_type_size(llvm_type.element) * llvm_type.count
    if isinstance(llvm_type, ir.IntType):
        return max(llvm_type.width // 8, 1)
    if isinstance(llvm_type, ir.FloatType):
        return 4
    if isinstance(llvm_type, (ir.PointerType, ir.DoubleType)):
        return 8
    return 16


def _llvm_type_alignment(llvm_type: 'ir.Type') -> int:
    """The ABI alignment of an LLVM type on the 64-bit targets Sushi builds for."""
    if isinstance(llvm_type, ir.types.BaseStructType):
        return max((_llvm_type_alignment(e) for e in llvm_type.elements), default=1)
    if isinstance(llvm_type, ir.ArrayType):
        return _llvm_type_alignment(llvm_type.element)
    if isinstance(llvm_type, ir.IntType):
        return min(max(llvm_type.width // 8, 1), 8)
    if isinstance(llvm_type, ir.FloatType):
        return 4
    return 8


def emit_realloc_call(codegen: 'LLVMCodegen', old_ptr: ir.Value, new_size: ir.Value) -> ir.Value:
    """Emit realloc() call with error checking."""
    realloc_func = codegen.get_realloc_func()

    if old_ptr.type != ir.PointerType(codegen.types.i8):
        old_ptr = codegen.builder.bitcast(old_ptr, ir.PointerType(codegen.types.i8), name="old_void_ptr")

    if new_size.type != ir.IntType(INT64_BIT_WIDTH):
        new_size = codegen.builder.zext(new_size, ir.IntType(INT64_BIT_WIDTH), name="size_i64")

    new_void_ptr = codegen.builder.call(realloc_func, [old_ptr, new_size], name="realloc_result")

    null_ptr = ir.Constant(ir.PointerType(codegen.types.i8), None)
    is_null = codegen.builder.icmp_unsigned('==', new_void_ptr, null_ptr, name="is_null")

    null_block = codegen.builder.append_basic_block(name="realloc_null")
    success_block = codegen.builder.append_basic_block(name="realloc_success")

    codegen.builder.cbranch(is_null, null_block, success_block)

    codegen.builder.position_at_end(null_block)
    codegen.runtime.errors.emit_runtime_error("RE2021")
    codegen.builder.unreachable()

    codegen.builder.position_at_end(success_block)

    return new_void_ptr


def emit_free_call(codegen: 'LLVMCodegen', ptr: ir.Value) -> None:
    """Emit free() call to deallocate memory."""
    free_func = codegen.get_free_func()
    codegen.builder.call(free_func, [ptr])


def clone_dynamic_array_value(codegen: 'LLVMCodegen', array_struct: ir.Value, element_type: Type) -> ir.Value:
    """Clone a dynamic array struct value (creates deep copy with independent memory)."""
    zero = ir.Constant(codegen.types.i64, 0)

    source_len = gep_utils.extract_len(codegen, array_struct, "source_len")
    source_cap = gep_utils.extract_cap(codegen, array_struct, "source_cap")
    source_data_ptr = codegen.builder.extract_value(array_struct, 2)

    element_llvm_type = codegen.types.ll_type(element_type)
    array_struct_type = array_struct.type

    len_is_zero = codegen.builder.icmp_unsigned('==', source_len, zero)

    empty_clone_bb = codegen.builder.append_basic_block('clone_empty')
    non_empty_clone_bb = codegen.builder.append_basic_block('clone_non_empty')
    clone_merge_bb = codegen.builder.append_basic_block('clone_merge')

    codegen.builder.cbranch(len_is_zero, empty_clone_bb, non_empty_clone_bb)

    codegen.builder.position_at_end(empty_clone_bb)
    null_ptr = ir.Constant(ir.PointerType(element_llvm_type), None)
    empty_array = ir.Constant(array_struct_type, ir.Undefined)
    empty_array = gep_utils.insert_len(codegen, empty_array, zero)
    empty_array = gep_utils.insert_cap(codegen, empty_array, zero)
    empty_array = codegen.builder.insert_value(empty_array, null_ptr, 2)
    codegen.builder.branch(clone_merge_bb)

    codegen.builder.position_at_end(non_empty_clone_bb)

    total_bytes = emit_byte_size(codegen, source_cap, element_llvm_type)

    new_data_ptr_i8 = emit_malloc(codegen, codegen.builder, total_bytes)
    new_data_ptr = codegen.builder.bitcast(new_data_ptr_i8, ir.PointerType(element_llvm_type))

    # An owning element must get its OWN buffers, or the clone and the source share them
    # and both free at scope exit. `emit_value_clone` is a no-op for a non-owning element
    # and recursion-safe for a self-referential one.
    def copy_element(src_elem_ptr: ir.Value, idx: ir.Value) -> None:
        emit_value_clone_into(codegen, codegen.builder.gep(new_data_ptr, [idx]), src_elem_ptr,
                              element_type)

    emit_container_walk(codegen, source_data_ptr, source_len, copy_element, prefix="copy")
    copy_exit = codegen.builder.block

    new_array = ir.Constant(array_struct_type, ir.Undefined)
    new_array = gep_utils.insert_len(codegen, new_array, source_len)
    new_array = gep_utils.insert_cap(codegen, new_array, source_cap)
    new_array = codegen.builder.insert_value(new_array, new_data_ptr, 2)
    codegen.builder.branch(clone_merge_bb)

    codegen.builder.position_at_end(clone_merge_bb)
    result_phi = codegen.builder.phi(array_struct_type, name="cloned_array")
    result_phi.add_incoming(empty_array, empty_clone_bb)
    result_phi.add_incoming(new_array, copy_exit)

    return result_phi


def emit_value_clone(codegen: 'LLVMCodegen', value: ir.Value, value_type: Type) -> ir.Value:
    """Return a deep copy of `value` that owns independent heap buffers."""
    from sushi_lang.semantics.typesys import (
        UnknownType, BuiltinType, ForeignPtrType, FunctionType, IteratorType
    )

    if isinstance(value_type, UnknownType):
        # A named type may be a struct OR an enum; resolve against both tables, else an
        # owning enum passed as UnknownType would fall through as a no-op and not be
        # deep-copied (double-free on a shared payload, #139).
        value_type = (codegen.struct_table.by_name.get(value_type.name)
                      or codegen.enum_table.by_name.get(value_type.name)
                      or value_type)

    if isinstance(value_type, ForeignPtrType):
        return value

    # Function value: duplicate the heap environment through the type-erased
    # `clone_ptr` slot, mirroring how the destructor frees it through `drop_ptr`.
    # A non-capturing value carries a null clone_ptr and passes through unchanged.
    if isinstance(value_type, FunctionType):
        return _clone_function_value(codegen, value)

    # An iterator value copies its cursor through its own `clone_fn` (#1259).
    if isinstance(value_type, IteratorType):
        from sushi_lang.backend.runtime.iterators import emit_iterator_clone
        return emit_iterator_clone(codegen, value)

    if isinstance(value_type, BuiltinType):
        if value_type == BuiltinType.STRING:
            return _clone_string_value(codegen, value)
        return value  # numerics, bool, I/O handles: nothing to clone

    if clones_by_address(codegen, value_type):
        b = codegen.builder
        source = entry_alloca(b, value.type, name="clone_array_source")
        b.store(value, source)
        dest = entry_alloca(b, value.type, name="clone_array_dest")
        _emit_composite_clone_into(codegen, dest, source, value_type)
        return b.load(dest, name="cloned_array")

    if isinstance(value_type, (DynamicArrayType, ArrayType, StructType, EnumType)):
        return _emit_composite_clone(codegen, value, value_type)

    return value


def clones_by_address(codegen: 'LLVMCodegen', value_type: Type) -> bool:
    """True for a fixed array, a struct, a tuple or an enum that moves by address: its clone
    reads a source address and writes a destination slot, and it is never one first-class
    value."""
    from sushi_lang.backend.types.arrays.runs import moves_by_address
    return (isinstance(value_type, (ArrayType, StructType, EnumType))
            and moves_by_address(codegen.types.ll_type(value_type)))


def emit_value_clone_into(codegen: 'LLVMCodegen', dest: ir.Value, source: ir.Value,
                          value_type: Type) -> None:
    """A deep copy of the value at `source` into the slot `dest`, which holds no value to
    destroy. The two addresses are equal or do not overlap; an in-place clone of a value
    that owns nothing emits nothing."""
    from sushi_lang.backend.destructors import needs_cleanup
    if dest is source and not needs_cleanup(codegen, value_type):
        return
    if clones_by_address(codegen, value_type):
        _emit_composite_clone_into(codegen, dest, source, value_type)
        return
    b = codegen.builder
    clone = emit_value_clone(codegen, b.load(source, name="clone_source"), value_type)
    b.store(codegen.utils.cast_for_param(clone, dest.type.pointee), dest)


def _clone_struct_value_dispatch(codegen: 'LLVMCodegen', value: ir.Value,
                                 value_type: Type,
                                 dest: Optional[ir.Value] = None) -> Optional[ir.Value]:
    """The struct kind's clone handler: containers first, then the field-walk clone. With
    `dest`, `value` is the address of the source and the clone goes into `dest` (a type that
    clones by address; a container never does)."""
    from sushi_lang.semantics.generics.cloning import CONTAINER_BASES
    if dest is not None:
        from sushi_lang.backend.types.arrays.runs import emit_aggregate_copy
        emit_aggregate_copy(codegen, dest, value, codegen.types.ll_type(value_type))
        _clone_struct_fields_in_place(codegen, dest, value_type)
        return None
    if is_instance_of(value_type, *CONTAINER_BASES):
        if is_instance_of(value_type, "Own"):
            return _clone_own_value(codegen, value, value_type)
        if is_instance_of(value_type, "List"):
            return _clone_list_value(codegen, value, value_type)
        return _clone_hashmap_value(codegen, value, value_type)
    return _clone_struct_value(codegen, value, value_type)


def _emit_composite_clone(codegen: 'LLVMCodegen', value: ir.Value, value_type: Type) -> ir.Value:
    """Deep-clone a composite type, breaking self-referential cycles."""
    from sushi_lang.backend import lifecycle
    key = lifecycle.composite_type_key(value_type)
    stack = codegen._clone_inprogress

    if key in stack:
        fn = lifecycle.get_or_emit_lifecycle_func(codegen, value_type, "clone")
        return codegen.builder.call(fn, [value])

    stack.append(key)
    try:
        return lifecycle.inline_clone(codegen, value, value_type)
    finally:
        stack.pop()


def _emit_composite_clone_into(codegen: 'LLVMCodegen', dest: ir.Value, source: ir.Value,
                               value_type: Type) -> None:
    """`_emit_composite_clone` for a type that clones by address."""
    from sushi_lang.backend import lifecycle
    key = lifecycle.composite_type_key(value_type)
    stack = codegen._clone_inprogress

    if key in stack:
        fn = lifecycle.get_or_emit_lifecycle_func(codegen, value_type, "clone")
        codegen.builder.call(fn, [dest, source])
        return

    stack.append(key)
    try:
        lifecycle.inline_clone_into(codegen, dest, source, value_type)
    finally:
        stack.pop()


def _declare_memcpy(codegen: 'LLVMCodegen'):
    """Declare the i64-length llvm.memcpy intrinsic (safe on ARM64, see #149)."""
    i8_ptr = ir.PointerType(codegen.types.i8)
    return codegen.module.declare_intrinsic(
        'llvm.memcpy', [i8_ptr, i8_ptr, ir.IntType(INT64_BIT_WIDTH)]
    )


def _declare_memmove(codegen: 'LLVMCodegen'):
    """Declare the i64-length llvm.memmove intrinsic (see #149)."""
    i8_ptr = ir.PointerType(codegen.types.i8)
    return codegen.module.declare_intrinsic(
        'llvm.memmove', [i8_ptr, i8_ptr, ir.IntType(INT64_BIT_WIDTH)]
    )


def _declare_memset(codegen: 'LLVMCodegen'):
    """Declare the i64-length llvm.memset intrinsic (see #149)."""
    i8_ptr = ir.PointerType(codegen.types.i8)
    return codegen.module.declare_intrinsic(
        'llvm.memset', [i8_ptr, ir.IntType(INT64_BIT_WIDTH)]
    )


def _byte_count_i64(codegen: 'LLVMCodegen', byte_count: ir.Value) -> ir.Value:
    if byte_count.type == ir.IntType(INT64_BIT_WIDTH):
        return byte_count
    return codegen.builder.zext(byte_count, ir.IntType(INT64_BIT_WIDTH),
                                name="copy_bytes_i64")


def _emit_mem_transfer(codegen: 'LLVMCodegen', intrinsic, dest: ir.Value, source: ir.Value,
                       byte_count: ir.Value) -> None:
    b = codegen.builder
    i8_ptr = ir.PointerType(codegen.types.i8)
    b.call(intrinsic,
           [b.bitcast(dest, i8_ptr), b.bitcast(source, i8_ptr),
            _byte_count_i64(codegen, byte_count), ir.Constant(ir.IntType(1), 0)])


def emit_memcpy_bytes(codegen: 'LLVMCodegen', dest: ir.Value, source: ir.Value,
                      byte_count: ir.Value) -> None:
    """`byte_count` bytes from `source` to `dest`, whatever the pointee types are.

    The i64-length form with a zero-extended count, never the raw i32: the upper half of a
    64-bit length register is otherwise garbage that glibc's memcpy reads (#149).
    """
    _emit_mem_transfer(codegen, _declare_memcpy(codegen), dest, source, byte_count)


def emit_memmove_bytes(codegen: 'LLVMCodegen', dest: ir.Value, source: ir.Value,
                       byte_count: ir.Value) -> None:
    """`emit_memcpy_bytes` for two ranges that can overlap (an element shift)."""
    _emit_mem_transfer(codegen, _declare_memmove(codegen), dest, source, byte_count)


def emit_memset_bytes(codegen: 'LLVMCodegen', dest: ir.Value, byte: int,
                      byte_count: ir.Value) -> None:
    """`byte_count` bytes at `dest` set to `byte`, with the i64 length of the other two."""
    b = codegen.builder
    i8_ptr = ir.PointerType(codegen.types.i8)
    b.call(_declare_memset(codegen),
           [b.bitcast(dest, i8_ptr), ir.Constant(codegen.types.i8, byte),
            _byte_count_i64(codegen, byte_count), ir.Constant(ir.IntType(1), 0)])


class GrowPolicy(enum.Enum):
    """How far `emit_grow_to_fit` grows a buffer that is too small."""
    DOUBLE = "double"
    EXACT = "exact"
    AT_LEAST = "at_least"


# The largest capacity that doubles and stays a positive i64.
_LARGEST_DOUBLING_CAP = (1 << 62) - 1

_I64_MAX = (1 << 63) - 1


def emit_grow_to_fit(codegen: 'LLVMCodegen', *, data_ptr: ir.Value, data_ptr_ptr: ir.Value,
                     header: ir.Value, current_cap: ir.Value, count: ir.Value,
                     element_llvm_type: ir.Type, policy: GrowPolicy) -> ir.Value:
    """Grow a contiguous buffer so that it holds enough elements; answer its data pointer.

    The count and the capacity are i64. DOUBLE: `count` elements are in the buffer and one
    more must fit. The capacity doubles (0 becomes 1); when the double is not a positive
    i64, the capacity becomes `count + 1`. EXACT: `count` elements must fit, and the
    capacity becomes exactly `count`. AT_LEAST: `count` elements must fit, and the capacity
    becomes `max(2 * cap, count)`, so a sequence of bulk appends takes linear time; when
    `2 * cap` is not a positive i64, the capacity becomes `count`. A need that is not a
    positive i64 (a `len + count` that wrapped) becomes the i64 maximum: its byte size
    saturates (`emit_byte_size`), `realloc` answers NULL, and that is RE2021. The new
    capacity and data pointer are stored in the `header` (the `T[]` or `List@(T)`) and
    through `data_ptr_ptr`; the answer is `data_ptr` or the grown pointer, whichever is
    live.
    """
    b = codegen.builder
    i64 = codegen.types.i64
    if policy is GrowPolicy.DOUBLE:
        need = b.add(count, ir.Constant(i64, 1), name="grow_need")
    else:
        need = count
    need_growth = b.icmp_unsigned(">", need, current_cap)

    before_growth = b.block
    with b.if_then(need_growth):
        need = saturate_wrapped_need(b, need, name="grow_need_fit")
        if policy is GrowPolicy.DOUBLE:
            cap_is_zero = b.icmp_unsigned("==", current_cap, ir.Constant(i64, 0))
            can_double = b.icmp_unsigned("<=", current_cap,
                                         ir.Constant(i64, _LARGEST_DOUBLING_CAP))
            double_cap = b.select(can_double, b.mul(current_cap, ir.Constant(i64, 2)), need)
            new_cap = b.select(cap_is_zero, ir.Constant(i64, 1), double_cap, name="new_cap")
        elif policy is GrowPolicy.AT_LEAST:
            new_cap = at_least_capacity(b, current_cap, need)
        else:
            new_cap = need
        new_total_size = emit_byte_size(codegen, new_cap, element_llvm_type,
                                        name="new_total_size")
        new_data_ptr = emit_realloc_call(codegen, data_ptr, new_total_size)
        typed_new_data_ptr = b.bitcast(new_data_ptr, ir.PointerType(element_llvm_type),
                                       name="typed_new_data_ptr")
        gep_utils.store_cap(codegen, header, new_cap)
        b.store(typed_new_data_ptr, data_ptr_ptr)
        after_growth = b.block

    phi = b.phi(data_ptr.type, name="data_ptr_phi")
    phi.add_incoming(data_ptr, before_growth)
    phi.add_incoming(typed_new_data_ptr, after_growth)
    return phi


def saturate_wrapped_need(b: ir.IRBuilder, need: ir.Value, name: str) -> ir.Value:
    """A need `len + count` that wrapped below zero becomes the i64 maximum, so its byte size
    makes the allocation answer NULL (RE2021) and never a small buffer."""
    wrapped = b.icmp_signed("<", need, ir.Constant(need.type, 0), name=f"{name}_wrapped")
    return b.select(wrapped, ir.Constant(need.type, _I64_MAX), need, name=name)


def at_least_capacity(b: ir.IRBuilder, current_cap: ir.Value, count: ir.Value) -> ir.Value:
    """`max(2 * current_cap, count)`, or `count` when the double is not a positive i64."""
    i64 = current_cap.type
    can_double = b.icmp_unsigned("<=", current_cap, ir.Constant(i64, _LARGEST_DOUBLING_CAP))
    double_cap = b.select(can_double, b.mul(current_cap, ir.Constant(i64, 2)), count,
                          name="double_cap")
    double_is_enough = b.icmp_unsigned(">=", double_cap, count)
    return b.select(double_is_enough, double_cap, count, name="new_cap")


def _clone_string_value(codegen: 'LLVMCodegen', fat: ir.Value) -> ir.Value:
    """Deep-copy a string's buffer, UNCONDITIONALLY."""
    b = codegen.builder
    size_i64 = string_size_i64(b, fat, name="clone_str_size")
    data = b.extract_value(fat, 0, name="clone_str_data")

    new_data = emit_malloc(codegen, codegen.builder, size_i64)  # i8*
    emit_memcpy_bytes(codegen, new_data, data, size_i64)
    cloned = b.insert_value(fat, new_data, 0)
    cloned = b.insert_value(cloned, ir.Constant(codegen.types.i8, 1), 2)
    return cloned


def _clone_function_value(codegen: 'LLVMCodegen', fat: ir.Value) -> ir.Value:
    """Duplicate a closure's heap environment through its `clone_ptr` slot."""
    b = codegen.builder
    clone_ptr = b.extract_value(fat, 3, name="closure_clone")
    env_ptr = b.extract_value(fat, 1, name="closure_env")

    slot = entry_alloca(b, fat.type, name="clone_closure_slot")
    b.store(fat, slot)  # default: return the input unchanged (clone_ptr == null)

    has_clone = b.icmp_unsigned("!=", clone_ptr, ir.Constant(clone_ptr.type, None))
    with b.if_then(has_clone):
        clone_fn_ty = ir.FunctionType(codegen.types.str_ptr, [codegen.types.str_ptr])
        callee = b.bitcast(clone_ptr, ir.PointerType(clone_fn_ty), name="closure_clone_fn")
        new_env = b.call(callee, [env_ptr], name="cloned_env")
        b.store(b.insert_value(fat, new_env, 1, name="cloned_closure"), slot)

    return b.load(slot, name="cloned_function_value")


def _clone_own_value(codegen: 'LLVMCodegen', value: ir.Value, value_type: StructType) -> ir.Value:
    """Deep-copy an Own<T>: mirror the destructor's Own path (recurse pointee, own ptr)."""
    from sushi_lang.semantics.generics.own import get_own_element_type

    b = codegen.builder
    elem_ty = get_own_element_type(value_type)
    elem_llvm = codegen.types.ll_type(elem_ty)
    ptr = b.extract_value(value, 0, name="clone_own_ptr")  # T*

    slot = entry_alloca(b, value.type, name="clone_own_slot")
    b.store(value, slot)  # default: passthrough (null ptr)

    is_not_null = b.icmp_unsigned("!=", ptr, ir.Constant(ptr.type, None))
    with b.if_then(is_not_null):
        new_raw = emit_malloc(codegen, codegen.builder, codegen.types.get_type_size_constant(elem_ty))
        new_ptr = b.bitcast(new_raw, ir.PointerType(elem_llvm), name="own_new_ptr")
        emit_value_clone_into(codegen, new_ptr, ptr, elem_ty)
        b.store(b.insert_value(value, new_ptr, 0), slot)

    return b.load(slot, name="cloned_own")


def _clone_list_value(codegen: 'LLVMCodegen', value: ir.Value, value_type: StructType) -> ir.Value:
    """Deep-copy a List<T>: allocate a fresh buffer and copy the elements."""
    from sushi_lang.backend.generics.list.types import extract_element_type
    from sushi_lang.backend.destructors import needs_cleanup
    from sushi_lang.backend.generics.container_walk import emit_container_walk

    b = codegen.builder
    elem_ty = extract_element_type(value_type, codegen)
    elem_llvm = codegen.types.ll_type(elem_ty)
    length = gep_utils.extract_len(codegen, value, "clone_list_len")
    cap = gep_utils.extract_cap(codegen, value, "clone_list_cap")
    data = b.extract_value(value, 2, name="clone_list_data")  # T*

    slot = entry_alloca(b, value.type, name="clone_list_slot")
    b.store(value, slot)  # default: passthrough (null data)

    is_not_null = b.icmp_unsigned("!=", data, ir.Constant(data.type, None))
    with b.if_then(is_not_null):
        total_bytes = emit_byte_size(codegen, cap, elem_llvm)
        new_raw = emit_malloc(codegen, codegen.builder, total_bytes)
        new_data = b.bitcast(new_raw, ir.PointerType(elem_llvm), name="list_new_data")

        bytes_to_copy = emit_byte_size(codegen, length, elem_llvm, name="list_copy_bytes")
        old_i8 = b.bitcast(data, ir.PointerType(codegen.types.i8), name="list_old_i8")
        emit_memcpy_bytes(codegen, new_raw, old_i8, bytes_to_copy)

        if needs_cleanup(codegen, elem_ty):
            def clone_element(element_ptr: ir.Value, _index: ir.Value) -> None:
                emit_value_clone_into(codegen, element_ptr, element_ptr, elem_ty)

            emit_container_walk(codegen, new_data, length, clone_element,
                                prefix="list_clone")

        codegen.builder.store(codegen.builder.insert_value(value, new_data, 2), slot)

    return b.load(slot, name="cloned_list")


def _clone_hashmap_value(codegen: 'LLVMCodegen', value: ir.Value, value_type: StructType) -> ir.Value:
    """Deep-copy a HashMap<K, V>: fresh bucket buffer, deep-cloned owning keys/values."""
    from sushi_lang.semantics.generics.hashmap import parse_hashmap_types
    from sushi_lang.backend.generics.hashmap.types import get_entry_type, ENTRY_OCCUPIED
    from sushi_lang.backend.generics.hashmap.utils import emit_entry_state_check
    from sushi_lang.backend.generics.container_walk import emit_container_walk
    from sushi_lang.backend.constants import ENTRY_KEY_INDICES, ENTRY_VALUE_INDICES

    b = codegen.builder
    key_type, val_type = parse_hashmap_types(value_type, codegen, on_missing="raise")
    entry_llvm = get_entry_type(codegen, key_type, val_type)

    buckets = b.extract_value(value, 0, name="clone_hm_buckets")   # {len, cap, Entry*}
    capacity = b.extract_value(value, 2, name="clone_hm_cap")      # outer capacity field
    data = b.extract_value(buckets, 2, name="clone_hm_data")       # Entry*

    slot = entry_alloca(b, value.type, name="clone_hm_slot")
    b.store(value, slot)  # default: passthrough (null data)

    is_not_null = b.icmp_unsigned("!=", data, ir.Constant(data.type, None))
    with b.if_then(is_not_null):
        entry_size_i64 = b.zext(get_element_size_constant(codegen, entry_llvm),
                                ir.IntType(INT64_BIT_WIDTH))
        cap_i64 = b.zext(capacity, ir.IntType(INT64_BIT_WIDTH))
        total_bytes = b.mul(cap_i64, entry_size_i64)
        new_raw = emit_malloc(codegen, codegen.builder, total_bytes)
        new_data = codegen.builder.bitcast(new_raw, ir.PointerType(entry_llvm),
                                           name="hm_new_data")

        old_i8 = codegen.builder.bitcast(data, ir.PointerType(codegen.types.i8),
                                         name="hm_old_i8")
        emit_memcpy_bytes(codegen, new_raw, old_i8, total_bytes)

        def occupied(entry_ptr: ir.Value, _index: ir.Value) -> ir.Value:
            return emit_entry_state_check(codegen, entry_ptr, ENTRY_OCCUPIED, "hm_occupied")

        def clone_entry(entry_ptr: ir.Value, _index: ir.Value) -> None:
            key_ptr = codegen.builder.gep(entry_ptr, ENTRY_KEY_INDICES, name="hm_key_ptr")
            val_ptr = codegen.builder.gep(entry_ptr, ENTRY_VALUE_INDICES, name="hm_val_ptr")
            emit_value_clone_into(codegen, key_ptr, key_ptr, key_type)
            emit_value_clone_into(codegen, val_ptr, val_ptr, val_type)

        emit_container_walk(codegen, new_data, capacity, clone_entry,
                            should_visit=occupied, prefix="hm_clone")

        new_buckets = codegen.builder.insert_value(buckets, new_data, 2, name="hm_new_buckets")
        codegen.builder.store(
            codegen.builder.insert_value(value, new_buckets, 0), slot)

    return b.load(slot, name="cloned_hashmap")


def _clone_fixed_array_value(codegen: 'LLVMCodegen', value: ir.Value,
                             value_type: 'ArrayType',
                             dest: Optional[ir.Value] = None) -> Optional[ir.Value]:
    """Deep-copy a fixed array `T[N]` element by element. With `dest`, `value` is the
    address of the source and the clone goes into `dest` (a type that clones by address)."""
    from sushi_lang.backend.destructors import needs_cleanup

    if dest is not None:
        _clone_fixed_array_into(codegen, dest, value, value_type)
        return None
    if not needs_cleanup(codegen, value_type.base_type):
        return value

    b = codegen.builder
    new_array = value
    for i in range(value_type.size):
        elem = b.extract_value(value, i, name=f"clone_elem_{i}")
        cloned = emit_value_clone(codegen, elem, value_type.base_type)
        new_array = b.insert_value(new_array, cloned, i, name=f"cloned_elem_{i}")
    return new_array


def _clone_fixed_array_into(codegen: 'LLVMCodegen', dest: ir.Value, source: ir.Value,
                            value_type: 'ArrayType') -> None:
    """One `memcpy` for a plain element; a counted walk over the slots for an owning one,
    each slot cloned into its destination slot. Never unrolled."""
    from sushi_lang.backend.destructors import needs_cleanup
    from sushi_lang.backend.types.arrays.runs import emit_aggregate_copy

    element = value_type.base_type
    if not needs_cleanup(codegen, element):
        emit_aggregate_copy(codegen, dest, source, codegen.types.ll_type(value_type))
        return
    zero = ir.Constant(codegen.types.i32, 0)
    dest_data = gep_utils.gep_fixed_array_element(codegen, dest, zero, "clone_dest_data")

    def clone_slot(source_slot: ir.Value, index: ir.Value) -> None:
        emit_value_clone_into(codegen, gep_utils.gep_array_element(codegen, dest_data, index),
                              source_slot, element)

    emit_container_walk(codegen,
                        gep_utils.gep_fixed_array_element(codegen, source, zero,
                                                          "clone_source_data"),
                        ir.Constant(codegen.types.i32, value_type.size), clone_slot,
                        prefix="fixed_clone")


def _clone_struct_value(codegen: 'LLVMCodegen', value: ir.Value, value_type: StructType) -> ir.Value:
    """Deep-copy a regular struct field-by-field, recursing through emit_value_clone."""
    from sushi_lang.backend.destructors import needs_cleanup

    b = codegen.builder
    if any(clones_by_address(codegen, field_type) for _name, field_type in value_type.fields):
        return _clone_struct_through_slots(codegen, value, value_type)
    new_struct = value
    for i, (_field_name, field_type) in enumerate(value_type.fields):
        if needs_cleanup(codegen, field_type):
            field_val = b.extract_value(value, i, name=f"clone_field_{i}")
            cloned = emit_value_clone(codegen, field_val, field_type)
            new_struct = b.insert_value(new_struct, cloned, i, name=f"cloned_field_{i}")
    return new_struct


def _clone_struct_through_slots(codegen: 'LLVMCodegen', value: ir.Value,
                                value_type: StructType) -> ir.Value:
    """A struct with a field that clones by address: the shallow copy goes into a slot, and
    each owning field of the slot is cloned in place. No field is a first-class value."""
    b = codegen.builder
    slot = entry_alloca(b, value.type, name="clone_struct_slot")
    b.store(value, slot)
    _clone_struct_fields_in_place(codegen, slot, value_type)
    return b.load(slot, name="cloned_struct")


def _clone_struct_fields_in_place(codegen: 'LLVMCodegen', slot: ir.Value,
                                  value_type: StructType) -> None:
    """Each owning field of the shallow copy in `slot`, cloned in place."""
    from sushi_lang.backend.destructors import needs_cleanup

    for i, (_field_name, field_type) in enumerate(value_type.fields):
        if needs_cleanup(codegen, field_type):
            field = gep_utils.gep_struct_field(codegen, slot, i, "clone_field")
            emit_value_clone_into(codegen, field, field, field_type)


def _clone_enum_value(codegen: 'LLVMCodegen', value: ir.Value, value_type,
                      dest: Optional[ir.Value] = None) -> Optional[ir.Value]:
    """Deep-copy an enum by cloning the active variant's owning associated data. With
    `dest`, `value` is the address of the source and the clone goes into `dest` (a type that
    clones by address)."""
    if dest is not None:
        from sushi_lang.backend.types.arrays.runs import emit_aggregate_copy
        emit_aggregate_copy(codegen, dest, value, codegen.types.ll_type(value_type))
        _clone_enum_payload_in_place(codegen, dest, value_type)
        return None
    if not _owning_variants(codegen, value_type):
        return value  # no owning payload in any variant -> nothing to clone
    slot = entry_alloca(codegen.builder, value.type, name="clone_enum_slot")
    codegen.builder.store(value, slot)
    _clone_enum_payload_in_place(codegen, slot, value_type)
    return codegen.builder.load(slot, name="cloned_enum")


def _owning_variants(codegen: 'LLVMCodegen', value_type) -> list:
    """(tag, variant) of each variant with an owning payload."""
    from sushi_lang.backend.destructors import needs_cleanup

    # Resolve the payload type before gating, exactly as `_emit_enum_destructor` does. An
    # `Own<IntList>` payload arrives as an unresolved name, and an unresolved name answers
    # "owns nothing" -- so the destructor (which resolves) would free it while the clone
    # (which did not) handed out a shallow copy sharing the same pointer: double free (#183).
    return [
        (i, v) for i, v in enumerate(value_type.variants)
        if v.associated_types and any(needs_cleanup(codegen, t) for t in v.associated_types)
    ]


def _clone_enum_payload_in_place(codegen: 'LLVMCodegen', slot: ir.Value, value_type) -> None:
    """The owning payload of the active variant of the shallow copy in `slot`, cloned in
    place."""
    from sushi_lang.backend.destructors import needs_cleanup
    from sushi_lang.backend.constants.llvm_values import ZERO_I32, ONE_I32, make_i32_const

    variants_nc = _owning_variants(codegen, value_type)
    if not variants_nc:
        return
    b = codegen.builder
    tag_ptr = b.gep(slot, [ZERO_I32, ZERO_I32], name="clone_enum_tag_ptr")
    tag = b.load(tag_ptr, name="clone_enum_tag")
    data_ptr = b.gep(slot, [ZERO_I32, ONE_I32], name="clone_enum_data_ptr")

    end_bb = b.append_basic_block(name="enum_clone_end")
    switch = b.switch(tag, end_bb)

    for tag_val, variant in variants_nc:
        case_bb = b.append_basic_block(name=f"clone_variant_{variant.name}")
        switch.add_case(make_i32_const(tag_val), case_bb)
        b.position_at_end(case_bb)

        # Field offsets from the ONE layout authority (#300 phase 2).
        field_offsets = codegen.types.payload_field_offsets(variant.associated_types)
        for assoc_type, field_offset in zip(variant.associated_types, field_offsets, strict=True):
            if needs_cleanup(codegen, assoc_type):
                data_i8_ptr = b.bitcast(data_ptr, ir.PointerType(ir.IntType(8)),
                                        name="clone_enum_data_i8")
                field_i8_ptr = b.gep(data_i8_ptr, [make_i32_const(field_offset)],
                                     name="clone_enum_field_i8")
                field_llvm = codegen.types.ll_type(assoc_type)
                field_ptr = b.bitcast(field_i8_ptr, ir.PointerType(field_llvm),
                                      name="clone_enum_field_ptr")
                emit_value_clone_into(codegen, field_ptr, field_ptr, assoc_type)

        b.branch(end_bb)

    b.position_at_end(end_bb)


# The CLONE half of every composite kind's handler; the DESTROY half registers in
# backend/destructors.py. A kind registered on one side only is a double free or a leak by
# construction, so tests/unit/test_lifecycle_handlers.py asserts the pairing.
from sushi_lang.backend.lifecycle import register_lifecycle as _register_lifecycle  # noqa: E402

_register_lifecycle(
    "dynamic_array",
    clone=lambda cg, v, ty: clone_dynamic_array_value(cg, v, ty.base_type),
)
_register_lifecycle("fixed_array", clone=_clone_fixed_array_value)
_register_lifecycle("struct", clone=_clone_struct_value_dispatch)
_register_lifecycle("enum", clone=_clone_enum_value)
