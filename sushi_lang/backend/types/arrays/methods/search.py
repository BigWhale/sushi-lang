"""`contains(v)`, `index_of(v)` and `index_of_from(v, start)`: one linear search.

The array kinds and `List@(T)` all call these emitters with `(data_ptr, count)`. A `u8` and
an `i8` element use `memchr`; any other element uses the counted walk.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

from llvmlite import ir

from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.backend import gep_utils
from sushi_lang.backend.generics.container_walk import emit_container_search
from sushi_lang.backend.runtime.text_scan import emit_byte_distance, emit_last_byte, emit_memchr

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen
    from sushi_lang.semantics.typesys import Type

_SIGNED_INTS = (BuiltinType.I8, BuiltinType.I16, BuiltinType.I32, BuiltinType.I64)
_BYTES = (BuiltinType.U8, BuiltinType.I8)
_FLOATS = (BuiltinType.F32, BuiltinType.F64)


def _normalize_needle(codegen: 'LLVMCodegen', needle: ir.Value,
                      element_semantic_type: 'Type') -> ir.Value:
    """The needle at the element's exact IR width, converted ONCE before the loop.

    The semantic pass already matched the TYPES; this only settles the IR width a
    context-typed literal may still carry (an i32-shaped 0 against a u8[] element,
    a double against an f32[]).
    """
    element_ll = codegen.types.ll_type(element_semantic_type)
    if needle.type == element_ll:
        return needle
    builder = codegen.builder
    if isinstance(element_ll, ir.IntType) and isinstance(needle.type, ir.IntType):
        if needle.type.width > element_ll.width:
            return builder.trunc(needle, element_ll, name="needle_narrow")
        if element_semantic_type in _SIGNED_INTS:
            return builder.sext(needle, element_ll, name="needle_widen")
        return builder.zext(needle, element_ll, name="needle_widen")
    if element_ll == ir.FloatType() and needle.type == ir.DoubleType():
        return builder.fptrunc(needle, element_ll, name="needle_narrow")
    if element_ll == ir.DoubleType() and needle.type == ir.FloatType():
        return builder.fpext(needle, element_ll, name="needle_widen")
    return needle


def _element_equals(codegen: 'LLVMCodegen', element_ptr: ir.Value, needle: ir.Value,
                    element_semantic_type: 'Type') -> ir.Value:
    """One element against the needle, as i1 -- the `==` the language defines.

    The semantic gate (CE2100) admits the `==` operator's set: a primitive, which
    compares here exactly as the operator does, and a struct or an enum, which asks
    the one equality seam.
    """
    builder = codegen.builder
    element = builder.load(element_ptr, name="search_elem")
    if not isinstance(element_semantic_type, BuiltinType):
        from sushi_lang.backend.types.contracts import emit_value_eq
        return emit_value_eq(codegen, element, needle, element_semantic_type)
    if element_semantic_type == BuiltinType.STRING:
        return codegen.runtime.strings.emit_string_comparison("==", element, needle)
    if element_semantic_type in _FLOATS:
        return builder.fcmp_ordered("==", element, needle, name="search_eq")
    if element_semantic_type == BuiltinType.BOOL:
        return builder.icmp_unsigned("==", codegen.utils.as_i1(element),
                                     codegen.utils.as_i1(needle), name="search_eq")
    return builder.icmp_unsigned("==", element, needle, name="search_eq")


def _search(codegen: 'LLVMCodegen', data_ptr: ir.Value, count: ir.Value,
            needle: ir.Value, element_semantic_type: 'Type') -> tuple[ir.Value, ir.Value]:
    needle = _normalize_needle(codegen, needle, element_semantic_type)
    if element_semantic_type in _BYTES:
        return _byte_search(codegen, data_ptr, count, needle)
    return emit_container_search(
        codegen, data_ptr, count,
        lambda element_ptr, _index: _element_equals(codegen, element_ptr, needle,
                                                    element_semantic_type))


def _byte_search(codegen: 'LLVMCodegen', data_ptr: ir.Value, count: ir.Value,
                 needle: ir.Value) -> tuple[ir.Value, ir.Value]:
    """The search of a one-byte element with `memchr`: `(found i1, index)`. The index has a
    meaning only when `found` is true. A count of 0 makes no call, because the data pointer
    of an empty array is NULL."""
    builder = codegen.builder
    entry = builder.block
    with builder.if_then(builder.icmp_signed(">", count, ir.Constant(count.type, 0),
                                             name="has_bytes")):
        no_hit, hit = emit_memchr(builder, data_ptr, needle, count)
        hit_found = builder.not_(no_hit, name="byte_hit")
        distance = emit_byte_distance(builder, data_ptr, hit)
        scanned = builder.block
    found = builder.phi(ir.IntType(1), name="byte_found")
    found.add_incoming(ir.Constant(ir.IntType(1), 0), entry)
    found.add_incoming(hit_found, scanned)
    index = builder.phi(count.type, name="byte_index")
    index.add_incoming(ir.Constant(count.type, -1), entry)
    index.add_incoming(distance, scanned)
    return found, index


def emit_array_contains(codegen: 'LLVMCodegen', data_ptr: ir.Value, count: ir.Value,
                        needle: ir.Value, element_semantic_type: 'Type',
                        to_i1: bool) -> ir.Value:
    """`contains(v)` as bool: i1 for a condition, i8 for a stored bool."""
    found, _ = _search(codegen, data_ptr, count, needle, element_semantic_type)
    if to_i1:
        return found
    return codegen.builder.zext(found, codegen.types.i8, name="contains_result")


def emit_array_index_of(codegen: 'LLVMCodegen', data_ptr: ir.Value, count: ir.Value,
                        needle: ir.Value, element_semantic_type: 'Type') -> ir.Value:
    """`index_of(v)` as `Maybe@(i64)`: `Some(first match)`, else `None`."""
    found, index = _search(codegen, data_ptr, count, needle, element_semantic_type)
    return _maybe_index(codegen, found, index)


def emit_array_index_of_from(codegen: 'LLVMCodegen', data_ptr: ir.Value, count: ir.Value,
                             needle: ir.Value, start: ir.Value,
                             element_semantic_type: 'Type', clamp: bool = True) -> ir.Value:
    """`index_of_from(v, start)` as `Maybe@(i64)`: the first match at an index >= start.

    `start` is clamped into `0..count` (D3, the rule of `.s()` and the bulk copy), so
    nothing traps: a negative start reads from 0, and a start at or past the end leaves
    an empty range and answers `None`. The search is the one walk over the shorter range
    `data[start..count)`, and its index is moved back by `start`.

    With `clamp` false this is `__sushi_index_of_from(v, start)`, the stdlib-only twin for a
    byte scan in a loop: the caller promises `0 <= start <= count`, and nothing checks it.
    Delete the twin when the compiler proves index ranges and removes the clamp of
    `index_of_from` itself (#1244).
    """
    builder = codegen.builder
    if clamp:
        zero = ir.Constant(count.type, 0)
        low = builder.select(builder.icmp_signed("<", start, zero, name="from_negative"),
                             zero, start, name="from_low")
        start = builder.select(builder.icmp_signed(">", low, count, name="from_past_end"),
                               count, low, name="from_start")
    rest = builder.sub(count, start, name="from_rest")
    rest_data = gep_utils.gep_array_element(codegen, data_ptr, start, "from_data")
    found, offset = _search(codegen, rest_data, rest, needle, element_semantic_type)
    index = builder.add(offset, start, name="from_index")
    return _maybe_index(codegen, found, index)


def emit_array_last_index_before(codegen: 'LLVMCodegen', data_ptr: ir.Value,
                                 needle: ir.Value, end: ir.Value,
                                 element_semantic_type: 'Type') -> ir.Value:
    """`__sushi_last_index_before(v, end)` of a one-byte element, for the bundled stdlib only:
    the last index below `end` that holds `v`, or -1. The caller promises `end <= len()`.
    Delete it when Sushi can read eight bytes of a `u8[]` as one word: the loop of
    `emit_last_byte` can then be Sushi too.
    """
    needle = _normalize_needle(codegen, needle, element_semantic_type)
    return emit_last_byte(codegen.builder, data_ptr, needle, end)


def _maybe_index(codegen: 'LLVMCodegen', found: ir.Value, index: ir.Value) -> ir.Value:
    """`Some(index)` when `found`, else `None`, as one `Maybe@(i64)` value."""
    from sushi_lang.backend.generics.maybe import emit_maybe_of
    from sushi_lang.backend.stored_width import as_stored_i64

    return emit_maybe_of(codegen, BuiltinType.I64, found,
                         as_stored_i64(codegen.builder, index))
