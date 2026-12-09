"""A C value as a Sushi value: the answer of a C function, the read of a C global, and the
methods of a `ptr` (docs/design/ir.md 8.4, 8.6).

A null is a state of the C boundary and never a Sushi value. A nullable pointer is a
`Maybe`: a null pointer is `None`. A `bool` is the byte `!= 0`, because C can give any byte
and a Sushi `bool` is 0 or 1 (#1402). A plain `ptr` or `string` that is null ends the program
with RE2025. A `char*` becomes an owned copy, repaired to valid UTF-8 (`string_repair.py`).
A C global is declared under its link name in each module (`codegen.external_vars`), and a
read loads it at the moment of the read.

A method of a `ptr` is a `gep` of the byte offset on the `i8*`, then the access, each one
`align 1`: a byte offset says nothing about the alignment. `offset` answers the address,
`to_string` a checked copy of the C string there (`string | Utf8Error`), `to_bytes` the exact
bytes of the C string there, and `load_ptr` a `Maybe@(ptr)`.
"""
from __future__ import annotations

from typing import Optional

from llvmlite import ir

from sushi_lang.backend.generics.container_table import blank
from sushi_lang.backend.expressions.memory import emit_memcpy_bytes
from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some
from sushi_lang.backend.memory.heap import emit_malloc
from sushi_lang.backend.slir.state import FunctionState
from sushi_lang.backend.string_repair import emit_utf8_repair
from sushi_lang.backend.types.arrays.methods.utf8_validate import emit_checked_text
from sushi_lang.backend.types.arrays.utils import emit_dynamic_array_of_length
from sushi_lang.semantics.ffi_boundary import is_pointer_value, nullable_payload
from sushi_lang.semantics.foreign_memory import FOREIGN_PTR_WIDTHS
from sushi_lang.semantics.typesys import BuiltinType, ForeignPtrType, Type


def c_answer(state: FunctionState, raw: ir.Value, ty: Optional[Type]) -> ir.Value:
    """The Sushi value of a C value of the declared type `ty`."""
    payload = nullable_payload(ty)
    if payload is not None:
        return _nullable_answer(state, raw, payload)
    if is_pointer_value(ty):
        _end_on_null(state, raw)
        return _pointer_value(state, raw, ty)
    if ty == BuiltinType.BOOL:
        truth = state.builder.icmp_unsigned("!=", raw, ir.Constant(raw.type, 0))
        return state.builder.zext(truth, raw.type)
    return raw


def c_answer_allocates(ty: Optional[Type]) -> bool:
    """Whether `c_answer` allocates for a C value of the declared type `ty`: a `string` and
    a `Maybe@(string)` become an owned copy."""
    return BuiltinType.STRING in (ty, nullable_payload(ty))


def extern_variable(state: FunctionState, symbol: str) -> Optional[ir.Value]:
    """The LLVM global of the C variable whose link name is `symbol`, or None."""
    for declared, var in state.codegen.external_vars.values():
        if var.link_name == symbol:
            return declared
    return None


def read_extern_variable(state: FunctionState, symbol: str, ty: Type) -> ir.Value:
    """A load of the C global `symbol`, as the Sushi value of `ty`."""
    declared = extern_variable(state, symbol)
    if declared is None:
        state.fault(f"the module declares no C global '{symbol}'")
    return c_answer(state, state.builder.load(declared), ty)


def emit_foreign_ptr_method(state: FunctionState, name: str, receiver: ir.Value,
                            args: list[ir.Value], result_type: Optional[Type]) -> ir.Value:
    """The value of `p.<name>(args)`, from the value of each operand. `result_type` is the
    type of the destination."""
    builder = state.builder
    if not args:
        state.fault(f"the call of 'ptr.{name}' has no offset")
    address = builder.gep(receiver, [args[0]])
    if name == "offset":
        return address
    if name == "to_string":
        if result_type is None:
            state.fault("the call of 'ptr.to_string' has no destination type")
        data, size = _c_string_copy(state, address)
        return emit_checked_text(state, result_type, data, size)
    if name == "to_bytes":
        return _c_string_bytes(state, address)
    kind, _, suffix = name.partition("_")
    if suffix == "ptr":
        ll_type: ir.Type = ir.PointerType(ir.IntType(8))
    else:
        ll_type = state.codegen.types.ll_type(FOREIGN_PTR_WIDTHS[suffix])
    slot = builder.bitcast(address, ir.PointerType(ll_type))
    if kind == "store":
        if len(args) != 2 or args[1].type != ll_type:
            state.fault(f"the call of 'ptr.{name}' does not store a value of {ll_type}")
        builder.store(args[1], slot, align=1)
        return blank(state.codegen)
    loaded = builder.load(slot, align=1)
    if suffix == "ptr":
        return _nullable_answer(state, loaded, ForeignPtrType())
    return loaded


def _c_string_copy(state: FunctionState, text: ir.Value) -> tuple[ir.Value, ir.Value]:
    """An owned copy of the bytes of the C string at `text`, without its 0 byte, and their
    count."""
    codegen = state.codegen
    size = state.call(codegen.runtime.libc_strings.strlen, [text])
    copy = emit_malloc(codegen, state.builder, size)
    emit_memcpy_bytes(codegen, copy, text, size)
    return copy, size


def _c_string_bytes(state: FunctionState, text: ir.Value) -> ir.Value:
    """A `u8[]` of the exact bytes of the C string at `text`, without its 0 byte."""
    codegen = state.codegen
    size = state.call(codegen.runtime.libc_strings.strlen, [text])
    array, data = emit_dynamic_array_of_length(codegen, codegen.types.i8, size)
    emit_memcpy_bytes(codegen, data, text, size)
    return array


def _pointer_value(state: FunctionState, raw: ir.Value, ty: Optional[Type]) -> ir.Value:
    """A `char*` is an owned copy, repaired to valid UTF-8; a `ptr` is the pointer itself."""
    if ty == BuiltinType.STRING:
        codegen = state.codegen
        size = state.call(codegen.runtime.libc_strings.strlen, [raw])
        return emit_utf8_repair(codegen, raw, size)
    return raw


def _end_on_null(state: FunctionState, raw: ir.Value) -> None:
    """RE2025: a declaration that says non-null got a null pointer."""
    builder = state.builder
    is_null = builder.icmp_unsigned("==", raw, ir.Constant(raw.type, None))
    trap_block = builder.append_basic_block("ffi_null_trap")
    ok_block = builder.append_basic_block("ffi_non_null")
    builder.cbranch(is_null, trap_block, ok_block)
    builder.position_at_end(trap_block)
    state.codegen.runtime.errors.emit_runtime_error("RE2025")
    builder.unreachable()
    builder.position_at_end(ok_block)


def _nullable_answer(state: FunctionState, raw: ir.Value, payload: Type) -> ir.Value:
    """A null pointer is `Maybe.None`; any other pointer is `Maybe.Some` of its value."""
    codegen = state.codegen
    builder = state.builder
    is_null = builder.icmp_unsigned("==", raw, ir.Constant(raw.type, None))
    none_block = builder.append_basic_block("ffi_ret_none")
    some_block = builder.append_basic_block("ffi_ret_some")
    merge_block = builder.append_basic_block("ffi_ret_merge")
    builder.cbranch(is_null, none_block, some_block)
    builder.position_at_end(none_block)
    none_value = emit_maybe_none(codegen, payload)
    none_end = builder.block
    builder.branch(merge_block)
    builder.position_at_end(some_block)
    some_value = emit_maybe_some(codegen, payload, _pointer_value(state, raw, payload))
    some_end = builder.block
    builder.branch(merge_block)
    builder.position_at_end(merge_block)
    result = builder.phi(none_value.type)
    result.add_incoming(none_value, none_end)
    result.add_incoming(some_value, some_end)
    return result
