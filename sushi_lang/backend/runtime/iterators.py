"""The `Iterator@(T)` value: `{next_fn, state, drop_fn, clone_fn}` (#1259).

The value has the four fields of a closure, but its own calling convention, and the
backend reads the SEMANTIC type (`IteratorType`) to know it is one:

- `next_fn(i8* state) -> Maybe@(T)` answers the next item, or `None` at the end.
- `drop_fn(i8* state)` frees what the state owns. Null when the state owns nothing.
- `clone_fn(i8* state) -> {next_fn, state, drop_fn, clone_fn}` answers a whole new value:
  the copy of the cursor, on the heap, with the drop function of a heap state.

Each source supplies its own three functions: a cursor over contiguous elements (`T[]`,
`T[N]`, `List@(T)`), a cursor over the buckets of a HashMap (one per method), a range,
and `Iterator.new`. The state of a LENT iterator is a stack slot of the caller (an
`entry_alloca`), so its `drop_fn` is null; an OWNED iterator keeps its state on the heap,
and its `drop_fn` destroys what the state holds and frees it.

A function here is emitted once per module, out of line, with `codegen.builder` and
`codegen.func` swapped for its own, as the lifecycle bodies are (`backend/lifecycle.py`).
The design is docs/design/iteration.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional

from llvmlite import ir

from sushi_lang.backend import gep_utils
from sushi_lang.backend.stored_width import as_stored_i64
from sushi_lang.backend.lifecycle import lifecycle_symbol
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.memory.heap import emit_free, emit_malloc
from sushi_lang.backend.functions.signature import (
    call_signature, emit_call_answer, emit_return)
from sushi_lang.backend.runtime.closures import build_closure_value
from sushi_lang.backend.types.arrays.runs import moves_by_address

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen
    from sushi_lang.semantics.typesys import Type

#: The name of the `next_fn` pointer at a walk of a value; a fixture reads it in the IR.
NEXT_FN_NAME = "iter_next_fn"

# The fields of a cursor, `{i64 index, i64 length, E* data}`.
_INDEX, _LENGTH, _DATA = 0, 1, 2
# The fields of an owned state, `{cursor, container}`.
_CURSOR, _CONTAINER = 0, 1


# ---------------------------------------------------------------------------------------
# The value and its three function types


def iterator_value(codegen: 'LLVMCodegen', next_fn: ir.Function, state: ir.Value,
                   drop_fn: Optional[ir.Function],
                   clone_fn: Optional[ir.Function]) -> ir.Value:
    """Assemble an iterator value at `codegen.builder`."""
    b = codegen.builder
    i8p = codegen.types.str_ptr

    def erase(value: Optional[ir.Value]) -> ir.Value:
        if value is None:
            return ir.Constant(i8p, None)
        return value if value.type == i8p else b.bitcast(value, i8p)

    return build_closure_value(codegen, erase(next_fn), erase(state), erase(drop_fn),
                               erase(clone_fn))


def _next_type(codegen: 'LLVMCodegen', item_type: 'Type') -> ir.FunctionType:
    """`next_fn(state)`, which answers a `Maybe@(T)`: into a slot of the caller when the
    `Maybe` moves by address (`call_signature`)."""
    from sushi_lang.backend.generics.maybe import get_maybe_enum_type
    return call_signature(get_maybe_enum_type(codegen, item_type),
                          [codegen.types.str_ptr]).function_type


def _drop_type(codegen: 'LLVMCodegen') -> ir.FunctionType:
    return ir.FunctionType(ir.VoidType(), [codegen.types.str_ptr])


def _clone_type(codegen: 'LLVMCodegen') -> ir.FunctionType:
    return ir.FunctionType(codegen.types.closure_struct, [codegen.types.str_ptr])


def _function(codegen: 'LLVMCodegen', name: str, fn_type: ir.FunctionType,
              emit_body: Callable[[ir.Function], None]) -> ir.Function:
    """The function `name` of this module, emitted on first use by `emit_body`."""
    existing = codegen.module.globals.get(name)
    if isinstance(existing, ir.Function):
        return existing
    fn = ir.Function(codegen.module, fn_type, name=name)
    fn.linkage = "linkonce_odr"
    builder = ir.IRBuilder(fn.append_basic_block("entry"))
    saved = codegen.builder, codegen.func
    codegen.builder, codegen.func = builder, fn
    try:
        emit_body(fn)
    finally:
        codegen.builder, codegen.func = saved
    return fn


def _heap_state(codegen: 'LLVMCodegen', state_type: ir.Type) -> tuple[ir.Value, ir.Value]:
    """A new heap state of `state_type`: the `i8*` and the typed pointer."""
    from sushi_lang.backend.expressions.memory import get_element_size_constant
    size = get_element_size_constant(codegen, state_type)
    raw = emit_malloc(codegen, codegen.builder, size)
    return raw, codegen.builder.bitcast(raw, ir.PointerType(state_type), name="iter_state")


def _free_state(codegen: 'LLVMCodegen') -> ir.Function:
    """`drop_fn` of a state that owns nothing but its own heap block."""
    def body(fn: ir.Function) -> None:
        emit_free(codegen.builder, codegen, fn.args[0])
        codegen.builder.ret_void()
    return _function(codegen, "__sushi_iter_free_state", _drop_type(codegen), body)


# ---------------------------------------------------------------------------------------
# Walking a value


def emit_next(codegen: 'LLVMCodegen', value: ir.Value, item_type: 'Type',
              dest: Optional[ir.Value] = None) -> Optional[ir.Value]:
    """Call `next_fn(state)` of an iterator value; answers its `Maybe@(T)`, or, with `dest`,
    writes it into that slot and answers None."""
    from sushi_lang.backend.generics.maybe import get_maybe_enum_type
    b = codegen.builder
    fn_type = _next_type(codegen, item_type)
    next_ptr = b.bitcast(b.extract_value(value, 0), ir.PointerType(fn_type),
                         name=NEXT_FN_NAME)
    return emit_call_answer(codegen, next_ptr, [b.extract_value(value, 1, name="iter_state")],
                            get_maybe_enum_type(codegen, item_type), dest)


def emit_iterator_clone(codegen: 'LLVMCodegen', value: ir.Value) -> ir.Value:
    """`it.clone()`: call `clone_fn(state)`, which answers the whole new value."""
    b = codegen.builder
    clone_ptr = b.bitcast(b.extract_value(value, 3), ir.PointerType(_clone_type(codegen)),
                          name="iter_clone_fn")
    return b.call(clone_ptr, [b.extract_value(value, 1)], name="iter_clone")


# ---------------------------------------------------------------------------------------
# A cursor over a source with a count of slots: an array, a List, the HashMap buckets


@dataclass(frozen=True)
class CursorSource:
    """What a cursor walks: its item and how one slot answers it.

    `key` names the source in a symbol. `item` loads the item of slot `index` of `data`;
    `live`, when there is one, answers whether a slot holds an item at all (a HashMap
    bucket may be empty), and a dead slot is stepped over.
    """
    key: str
    item_type: 'Type'
    data_type: ir.Type
    item: Callable[['LLVMCodegen', ir.Value, ir.Value], ir.Value]
    live: Optional[Callable[['LLVMCodegen', ir.Value, ir.Value], ir.Value]] = None

    def cursor_type(self, codegen: 'LLVMCodegen') -> ir.LiteralStructType:
        return ir.LiteralStructType([codegen.types.i64, codegen.types.i64,
                                     ir.PointerType(self.data_type)])


@dataclass(frozen=True)
class OwnedContainer:
    """The container an OWNED cursor takes: its value, its type, and where its slots are.

    `slots(codegen, container_ptr)` answers `(length, data)` for a container at an address.
    """
    value: ir.Value
    semantic_type: 'Type'
    slots: Callable[['LLVMCodegen', ir.Value], tuple[ir.Value, ir.Value]]


def emit_lent_cursor(codegen: 'LLVMCodegen', source: CursorSource, length: ir.Value,
                     data: ir.Value, heap: bool) -> ir.Value:
    """A value that borrows its slots: its cursor is a stack slot, or a heap block when it
    leaves through a `peek` return (#1229)."""
    cursor_type = source.cursor_type(codegen)
    zero = ir.Constant(codegen.types.i64, 0)
    if heap:
        raw, cursor = _heap_state(codegen, cursor_type)
        _store_cursor(codegen, cursor, zero, length, data, source)
        return iterator_value(codegen, _cursor_next(codegen, source), raw,
                              _free_state(codegen), _lent_cursor_clone(codegen, source))
    slot = entry_alloca(codegen.builder, cursor_type, name="iter_cursor")
    _store_cursor(codegen, slot, zero, length, data, source)
    return iterator_value(codegen, _cursor_next(codegen, source), slot, None,
                          _lent_cursor_clone(codegen, source))


def _store_cursor(codegen: 'LLVMCodegen', cursor_ptr: ir.Value, index: ir.Value,
                  length: ir.Value, data: ir.Value, source: CursorSource) -> None:
    b = codegen.builder
    b.store(as_stored_i64(b, index), gep_utils.gep_struct_field(codegen, cursor_ptr, _INDEX, "iter_index"))
    b.store(as_stored_i64(b, length), gep_utils.gep_struct_field(codegen, cursor_ptr, _LENGTH,
                                                     "iter_length"))
    b.store(b.bitcast(data, ir.PointerType(source.data_type)),
            gep_utils.gep_struct_field(codegen, cursor_ptr, _DATA, "iter_data"))


def _cursor_next(codegen: 'LLVMCodegen', source: CursorSource) -> ir.Function:
    """`next_fn` of a cursor: the item of the next live slot, or `None` after the last."""
    from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        cursor = b.bitcast(fn.args[0], ir.PointerType(source.cursor_type(codegen)),
                           name="cursor")
        step = fn.append_basic_block("next.step")
        slot = fn.append_basic_block("next.slot")
        found = fn.append_basic_block("next.found")
        done = fn.append_basic_block("next.done")
        b.branch(step)

        b.position_at_end(step)
        index_ptr = gep_utils.gep_struct_field(codegen, cursor, _INDEX, "index_ptr")
        index = b.load(index_ptr, name="index")
        length = b.load(gep_utils.gep_struct_field(codegen, cursor, _LENGTH, "length_ptr"),
                        name="length")
        b.cbranch(b.icmp_signed("<", index, length, name="more"), slot, done)

        b.position_at_end(slot)
        data = b.load(gep_utils.gep_struct_field(codegen, cursor, _DATA, "data_ptr"),
                      name="data")
        b.store(b.add(index, ir.Constant(codegen.types.i64, 1), name="next_index"),
                index_ptr)
        if source.live is None:
            b.branch(found)
        else:
            b.cbranch(source.live(codegen, data, index), found, step)

        b.position_at_end(found)
        emit_return(codegen, fn, emit_maybe_some(codegen, source.item_type,
                                                 source.item(codegen, data, index)))

        b.position_at_end(done)
        emit_return(codegen, fn, emit_maybe_none(codegen, source.item_type))

    return _function(codegen, f"__sushi_iter_next_{source.key}",
                     _next_type(codegen, source.item_type), body)


def _lent_cursor_clone(codegen: 'LLVMCodegen', source: CursorSource) -> ir.Function:
    """`clone_fn` of a lent cursor: the same position, on the heap, over the same slots.

    The clone borrows the same owners as the original, which the borrow pass states. Its
    state is a heap copy of the cursor, so its `drop_fn` frees that copy and nothing else.
    """
    def body(fn: ir.Function) -> None:
        b = codegen.builder
        cursor_type = source.cursor_type(codegen)
        raw, copy = _heap_state(codegen, cursor_type)
        old = b.bitcast(fn.args[0], ir.PointerType(cursor_type))
        b.store(b.load(old, name="cursor"), copy)
        b.ret(iterator_value(codegen, _cursor_next(codegen, source), raw,
                             _free_state(codegen), fn))

    return _function(codegen, f"__sushi_iter_clone_{source.key}", _clone_type(codegen),
                     body)


def _owned_state_type(codegen: 'LLVMCodegen', source: CursorSource,
                      container_type: 'Type') -> ir.LiteralStructType:
    return ir.LiteralStructType([source.cursor_type(codegen),
                                 codegen.types.ll_type(container_type)])


def emit_owned_cursor(codegen: 'LLVMCodegen', source: CursorSource,
                      container: OwnedContainer) -> ir.Value:
    """A cursor that owns its container: both on the heap, the container after the cursor."""
    b = codegen.builder
    state_type = _owned_state_type(codegen, source, container.semantic_type)
    raw, state = _heap_state(codegen, state_type)
    held = gep_utils.gep_struct_field(codegen, state, _CONTAINER, "iter_container")
    b.store(container.value, held)
    length, data = container.slots(codegen, held)
    cursor = gep_utils.gep_struct_field(codegen, state, _CURSOR, "iter_cursor")
    _store_cursor(codegen, cursor, ir.Constant(codegen.types.i64, 0), length, data, source)
    return iterator_value(codegen, _cursor_next(codegen, source), raw,
                          _owned_drop(codegen, source, container),
                          _owned_clone(codegen, source, container))


def _owned_key(source: CursorSource, container: OwnedContainer) -> str:
    return lifecycle_symbol(f"{source.key}_", container.semantic_type)


def _owned_drop(codegen: 'LLVMCodegen', source: CursorSource,
                container: OwnedContainer) -> ir.Function:
    """`drop_fn` of an owned cursor: destroy the container, then free the state."""
    from sushi_lang.backend.destructors import emit_value_destructor

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state = b.bitcast(fn.args[0], ir.PointerType(
            _owned_state_type(codegen, source, container.semantic_type)))
        held = gep_utils.gep_struct_field(codegen, state, _CONTAINER, "iter_container")
        emit_value_destructor(codegen, held, container.semantic_type)
        emit_free(b, codegen, fn.args[0])
        b.ret_void()

    return _function(codegen, f"__sushi_iter_drop_{_owned_key(source, container)}",
                     _drop_type(codegen), body)


def _owned_clone(codegen: 'LLVMCodegen', source: CursorSource,
                 container: OwnedContainer) -> ir.Function:
    """`clone_fn` of an owned cursor: a deep copy of the container, at the same position."""
    from sushi_lang.backend.ownership import copy_out_into

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state_type = _owned_state_type(codegen, source, container.semantic_type)
        old = b.bitcast(fn.args[0], ir.PointerType(state_type), name="old_state")
        raw, state = _heap_state(codegen, state_type)
        old_held = gep_utils.gep_struct_field(codegen, old, _CONTAINER, "old_container")
        held = gep_utils.gep_struct_field(codegen, state, _CONTAINER, "iter_container")
        copy_out_into(codegen, held, old_held, container.semantic_type)
        old_cursor = gep_utils.gep_struct_field(codegen, old, _CURSOR, "old_cursor")
        index = b.load(gep_utils.gep_struct_field(codegen, old_cursor, _INDEX, "old_index"),
                       name="index")
        length, data = container.slots(codegen, held)
        cursor = gep_utils.gep_struct_field(codegen, state, _CURSOR, "iter_cursor")
        _store_cursor(codegen, cursor, index, length, data, source)
        b.ret(iterator_value(codegen, _cursor_next(codegen, source), raw,
                             _owned_drop(codegen, source, container), fn))

    return _function(codegen, f"__sushi_iter_clone_{_owned_key(source, container)}",
                     _clone_type(codegen), body)


def array_source(codegen: 'LLVMCodegen', element_type: 'Type') -> CursorSource:
    """The cursor over contiguous elements of `element_type`: an array or a List."""
    def item(codegen: 'LLVMCodegen', data: ir.Value, index: ir.Value) -> ir.Value:
        b = codegen.builder
        return b.load(b.gep(data, [index], name="item_ptr"), name="item")
    return CursorSource(key=lifecycle_symbol("elements_", element_type),
                        item_type=element_type,
                        data_type=codegen.types.ll_type(element_type), item=item)


# ---------------------------------------------------------------------------------------
# A range and `Iterator.new`: an owned state on the heap

# The range state of the item type `T`: `{i64 k, i64 count, T first, T step}`; the item is
# first + step * k, with k cut to `T`: the item is in the range of `T`, so the low bits of
# k give it. An i64 range reads k itself.
_RANGE_K, _RANGE_COUNT, _RANGE_FIRST, _RANGE_STEP = 0, 1, 2, 3


def emit_range_iterator(codegen: 'LLVMCodegen', item_type: 'Type', first: ir.Value,
                        count: ir.Value, step: int) -> ir.Value:
    """A range of `item_type` as a value: its first value, its count and its step in a
    heap state."""
    i64 = ir.IntType(64)
    item = codegen.types.ll_type(item_type)
    raw, state = _heap_state(codegen, _range_state_type(codegen, item_type))
    b = codegen.builder
    for field, value in ((_RANGE_K, ir.Constant(i64, 0)), (_RANGE_COUNT, count),
                         (_RANGE_FIRST, first), (_RANGE_STEP, ir.Constant(item, step))):
        b.store(value, gep_utils.gep_struct_field(codegen, state, field, "range_field"))
    return iterator_value(codegen, _range_next(codegen, item_type), raw, _free_state(codegen),
                          _range_clone(codegen, item_type))


def _range_state_type(codegen: 'LLVMCodegen', item_type: 'Type') -> ir.LiteralStructType:
    i64, item = ir.IntType(64), codegen.types.ll_type(item_type)
    return ir.LiteralStructType([i64, i64, item, item])


def _range_symbol(item_type: 'Type') -> str:
    return lifecycle_symbol("range_", item_type)


def _range_next(codegen: 'LLVMCodegen', item_type: 'Type') -> ir.Function:
    from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state = b.bitcast(fn.args[0], ir.PointerType(_range_state_type(codegen, item_type)))

        def field(index: int) -> ir.Value:
            return gep_utils.gep_struct_field(codegen, state, index, "range_field")

        k_ptr = field(_RANGE_K)
        k = b.load(k_ptr, name="k")
        found = fn.append_basic_block("next.found")
        done = fn.append_basic_block("next.done")
        b.cbranch(b.icmp_signed("<", k, b.load(field(_RANGE_COUNT), name="count")),
                  found, done)

        b.position_at_end(found)
        b.store(b.add(k, ir.Constant(k.type, 1)), k_ptr)
        item = codegen.types.ll_type(item_type)
        at = k if item == k.type else b.trunc(k, item, name="k_item")
        value = b.add(b.load(field(_RANGE_FIRST), name="first"),
                      b.mul(b.load(field(_RANGE_STEP), name="step"), at), name="item")
        emit_return(codegen, fn, emit_maybe_some(codegen, item_type, value))

        b.position_at_end(done)
        emit_return(codegen, fn, emit_maybe_none(codegen, item_type))

    return _function(codegen, f"__sushi_iter_next_{_range_symbol(item_type)}",
                     _next_type(codegen, item_type), body)


def _range_clone(codegen: 'LLVMCodegen', item_type: 'Type') -> ir.Function:
    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state_type = _range_state_type(codegen, item_type)
        raw, state = _heap_state(codegen, state_type)
        b.store(b.load(b.bitcast(fn.args[0], ir.PointerType(state_type))), state)
        b.ret(iterator_value(codegen, _range_next(codegen, item_type), raw,
                             _free_state(codegen), fn))

    return _function(codegen, f"__sushi_iter_clone_{_range_symbol(item_type)}",
                     _clone_type(codegen), body)


def emit_new_iterator(codegen: 'LLVMCodegen', value: ir.Value, value_type: 'Type',
                      item_type: 'Type', next_method: ir.Function,
                      by_pointer: bool) -> ir.Value:
    """`Iterator.new(nom x)`: `x` on the heap, and `next_fn` calls its `next()`."""
    raw, state = _heap_state(codegen, codegen.types.ll_type(value_type))
    codegen.builder.store(value, state)
    return iterator_value(
        codegen, _new_next(codegen, value_type, item_type, next_method, by_pointer), raw,
        _new_drop(codegen, value_type), _new_clone(codegen, value_type, item_type,
                                                   next_method, by_pointer))


def _new_next(codegen: 'LLVMCodegen', value_type: 'Type', item_type: 'Type',
              next_method: ir.Function, by_pointer: bool) -> ir.Function:
    """`next_fn` of `Iterator.new`: the `next()` of the value. Both functions have the
    signature of `call_signature`, so an answer that moves by address goes straight into
    the slot of the caller."""
    from sushi_lang.backend.generics.maybe import get_maybe_enum_type

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state = b.bitcast(fn.args[0], ir.PointerType(codegen.types.ll_type(value_type)))
        receiver = state if by_pointer else b.load(state, name="value")
        receiver = codegen.utils.cast_for_param(receiver, next_method.args[0].type)
        answer = get_maybe_enum_type(codegen, item_type)
        if moves_by_address(answer):
            emit_call_answer(codegen, next_method, [receiver], answer, fn.args[-1])
            b.ret_void()
        else:
            b.ret(emit_call_answer(codegen, next_method, [receiver], answer))

    return _function(codegen, lifecycle_symbol("__sushi_iter_next_new_", value_type),
                     _next_type(codegen, item_type), body)


def _new_drop(codegen: 'LLVMCodegen', value_type: 'Type') -> ir.Function:
    from sushi_lang.backend.destructors import emit_value_destructor

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state = b.bitcast(fn.args[0], ir.PointerType(codegen.types.ll_type(value_type)))
        emit_value_destructor(codegen, state, value_type)
        emit_free(b, codegen, fn.args[0])
        b.ret_void()

    return _function(codegen, lifecycle_symbol("__sushi_iter_drop_new_", value_type),
                     _drop_type(codegen), body)


def _new_clone(codegen: 'LLVMCodegen', value_type: 'Type', item_type: 'Type',
               next_method: ir.Function, by_pointer: bool) -> ir.Function:
    """`clone_fn` of `Iterator.new`: a deep copy of the value it walks."""
    from sushi_lang.backend.ownership import copy_out_into

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        if _holds_a_resource(codegen, value_type):
            codegen.runtime.errors.emit_runtime_error("RE2027")
            b.unreachable()
            return
        ll = codegen.types.ll_type(value_type)
        raw, state = _heap_state(codegen, ll)
        copy_out_into(codegen, state, b.bitcast(fn.args[0], ir.PointerType(ll)), value_type)
        b.ret(iterator_value(codegen,
                             _new_next(codegen, value_type, item_type, next_method,
                                       by_pointer),
                             raw, _new_drop(codegen, value_type), fn))

    return _function(codegen, lifecycle_symbol("__sushi_iter_clone_new_", value_type),
                     _clone_type(codegen), body)


def _holds_a_resource(codegen: 'LLVMCodegen', value_type: 'Type') -> bool:
    """Does a value of this type hold a resource, and so has no deep copy (CE2431)?"""
    from sushi_lang.backend.destructors import resolve_named_type
    from sushi_lang.backend.ownership import drops_of
    from sushi_lang.semantics.typesys import holds_declared_resource
    return holds_declared_resource(resolve_named_type(codegen, value_type), drops_of(codegen),
                                   resolve=lambda t: resolve_named_type(codegen, t))


# ---------------------------------------------------------------------------------------
# A cursor over the text of a string: `chars`, `split`, `lines` and `split_whitespace`

# The state of a text cursor, `{string text, i64 pos, string delimiter}`. `pos` is the byte
# offset where the next item starts; `split` puts it past the size after its last piece.
# Only `split` reads the delimiter, and the other three hold a string with no bytes there.
_TEXT, _POS, _DELIMITER = 0, 1, 2

_SPACE, _TAB, _CR, _NEWLINE = 32, 9, 13, 10


def _text_state_type(codegen: 'LLVMCodegen') -> ir.LiteralStructType:
    from sushi_lang.backend.string_layout import string_type
    return ir.LiteralStructType([string_type(), codegen.types.i64, string_type()])


def text_view(builder: ir.IRBuilder, text: ir.Value) -> ir.Value:
    """The whole of `text` as a view: the same bytes, the owned bit clear."""
    from sushi_lang.backend.string_layout import ascii_of, with_flags
    return with_flags(builder, text, 0, ascii_of(builder, text), name="text_view")


def emit_text_iterator(codegen: 'LLVMCodegen', method: str, item_type: 'Type',
                       text: ir.Value, delimiter: Optional[ir.Value], heap: bool) -> ir.Value:
    """A cursor over `text` for the producer `method`. The state holds `text` and the
    delimiter of `split` as the caller gives them: a view, which the state never frees, or
    a value that the state owns. The state is a stack slot when `heap` is false, and its
    `drop_fn` then destroys only what the state holds."""
    b = codegen.builder
    state_type = _text_state_type(codegen)
    if heap:
        raw, state = _heap_state(codegen, state_type)
    else:
        raw = state = entry_alloca(b, state_type, name="text_cursor")
    held = delimiter if delimiter is not None else ir.Constant(state_type.elements[0], None)
    for field, value in ((_TEXT, text), (_POS, ir.Constant(codegen.types.i64, 0)),
                         (_DELIMITER, held)):
        b.store(value, gep_utils.gep_struct_field(codegen, state, field, "text_field"))
    if heap:
        drop: Optional[ir.Function] = _text_drop(codegen, True)
    else:
        drop = _text_drop(codegen, False) if delimiter is not None else None
    return iterator_value(codegen, _text_next(codegen, method, item_type), raw, drop,
                          _text_clone(codegen, method, item_type))


def _text_drop(codegen: 'LLVMCodegen', heap: bool) -> ir.Function:
    """`drop_fn` of a text cursor: destroy the text and the delimiter (a view destroys
    nothing), then free the state when it is on the heap."""
    from sushi_lang.backend.destructors import emit_value_destructor
    from sushi_lang.semantics.typesys import BuiltinType

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state = b.bitcast(fn.args[0], ir.PointerType(_text_state_type(codegen)))
        for field in (_TEXT, _DELIMITER):
            emit_value_destructor(codegen, gep_utils.gep_struct_field(
                codegen, state, field, "text_field"), BuiltinType.STRING)
        if heap:
            emit_free(b, codegen, fn.args[0])
        b.ret_void()

    name = "__sushi_iter_drop_text_heap" if heap else "__sushi_iter_drop_text_stack"
    return _function(codegen, name, _drop_type(codegen), body)


def _text_clone(codegen: 'LLVMCodegen', method: str, item_type: 'Type') -> ir.Function:
    """`clone_fn` of a text cursor: a heap state at the same position. A view stays a view,
    because the clone borrows what the original borrows, and an owned string is copied."""
    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state_type = _text_state_type(codegen)
        old = b.bitcast(fn.args[0], ir.PointerType(state_type), name="old_state")
        raw, state = _heap_state(codegen, state_type)
        for field in (_TEXT, _POS, _DELIMITER):
            value = b.load(gep_utils.gep_struct_field(codegen, old, field, "old_field"))
            if field != _POS:
                value = _keep(codegen, value)
            b.store(value, gep_utils.gep_struct_field(codegen, state, field, "text_field"))
        b.ret(iterator_value(codegen, _text_next(codegen, method, item_type), raw,
                             _text_drop(codegen, True), fn))

    return _function(codegen, f"__sushi_iter_clone_text_{method}", _clone_type(codegen), body)


def _keep(codegen: 'LLVMCodegen', value: ir.Value) -> ir.Value:
    """`value` itself when it owns nothing, else its own copy (`copy_out`)."""
    from sushi_lang.backend.ownership import copy_out
    from sushi_lang.backend.string_layout import owned_of
    from sushi_lang.semantics.typesys import BuiltinType
    b = codegen.builder
    start = b.block
    copy_block = b.append_basic_block("keep.copy")
    join = b.append_basic_block("keep.join")
    b.cbranch(owned_of(b, value), copy_block, join)
    b.position_at_end(copy_block)
    copy = copy_out(codegen, value, BuiltinType.STRING)
    copied = b.block
    b.branch(join)
    b.position_at_end(join)
    kept = b.phi(value.type, name="kept")
    kept.add_incoming(value, start)
    kept.add_incoming(copy, copied)
    return kept


@dataclass(frozen=True)
class _TextStep:
    """What one step of a text cursor reads: the state, the text, its data and size, the
    position of the next item and its address, and the block of the end of the walk."""
    state: ir.Value
    text: ir.Value
    data: ir.Value
    size: ir.Value
    pos: ir.Value
    pos_ptr: ir.Value
    done: ir.Block


def _text_next(codegen: 'LLVMCodegen', method: str, item_type: 'Type') -> ir.Function:
    """`next_fn` of a text cursor: the step of `method`, which answers the next item or
    goes to the end of the walk."""
    from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some
    from sushi_lang.backend.string_layout import string_size_i64

    def body(fn: ir.Function) -> None:
        b = codegen.builder
        state = b.bitcast(fn.args[0], ir.PointerType(_text_state_type(codegen)),
                          name="text_state")
        text = b.load(gep_utils.gep_struct_field(codegen, state, _TEXT, "text_ptr"),
                      name="text")
        pos_ptr = gep_utils.gep_struct_field(codegen, state, _POS, "pos_ptr")
        done = fn.append_basic_block("next.done")
        step = _TextStep(state, text, b.extract_value(text, 0, name="text_data"),
                         string_size_i64(b, text, name="text_size"),
                         b.load(pos_ptr, name="pos"), pos_ptr, done)
        item = _TEXT_STEPS[method](codegen, step)
        emit_return(codegen, fn, emit_maybe_some(codegen, item_type, item))
        b.position_at_end(done)
        emit_return(codegen, fn, emit_maybe_none(codegen, item_type))

    return _function(codegen, f"__sushi_iter_next_text_{method}",
                     _next_type(codegen, item_type), body)


def _go_on(codegen: 'LLVMCodegen', step: _TextStep, more: ir.Value, name: str) -> None:
    """Go on in a new block when `more` holds, else to the end of the walk."""
    b = codegen.builder
    go = b.append_basic_block(name)
    b.cbranch(more, go, step.done)
    b.position_at_end(go)


def _piece(codegen: 'LLVMCodegen', step: _TextStep, start: ir.Value,
           end: ir.Value) -> ir.Value:
    """The view of the bytes `start..end` of the text."""
    from sushi_lang.sushi_stdlib.src.collections.strings.common import string_view
    b = codegen.builder
    return string_view(b, step.text, start, b.sub(end, start, name="piece_size"), name="piece")


def _byte_at(codegen: 'LLVMCodegen', step: _TextStep, at: ir.Value) -> ir.Value:
    b = codegen.builder
    return b.load(b.gep(step.data, [at], name="byte_ptr"), name="byte")


def _split_step(codegen: 'LLVMCodegen', step: _TextStep) -> ir.Value:
    """`split`: the bytes up to the next match of the delimiter, or up to the end. After the
    last piece the position is past the size. An empty delimiter matches nowhere, so the
    piece is the whole text."""
    from sushi_lang.backend.string_layout import string_size_i64
    from sushi_lang.sushi_stdlib.src.collections.strings.methods.search import emit_find_bytes
    b = codegen.builder
    i64 = codegen.types.i64
    _go_on(codegen, step, b.icmp_signed("<=", step.pos, step.size), "split.piece")
    delimiter = b.load(gep_utils.gep_struct_field(codegen, step.state, _DELIMITER,
                                                  "delimiter_ptr"), name="delimiter")
    width = string_size_i64(b, delimiter, name="delimiter_size")
    found = emit_find_bytes(b, step.data, step.size, b.extract_value(delimiter, 0), width,
                            step.pos)
    hit = b.and_(b.icmp_signed("!=", width, ir.Constant(i64, 0)),
                 b.icmp_signed(">=", found, ir.Constant(i64, 0)), name="hit")
    end = b.select(hit, found, step.size, name="end")
    b.store(b.select(hit, b.add(found, width), b.add(step.size, ir.Constant(i64, 1))),
            step.pos_ptr)
    return _piece(codegen, step, step.pos, end)


def _lines_step(codegen: 'LLVMCodegen', step: _TextStep) -> ir.Value:
    """`lines`: the bytes up to the next `\\n`, without one `\\r` before it, or up to the
    end. A final `\\n` starts no line."""
    from sushi_lang.sushi_stdlib.src.collections.strings.methods.search import emit_find_bytes
    b = codegen.builder
    i64, i8 = codegen.types.i64, ir.IntType(8)
    one = ir.Constant(i64, 1)
    _go_on(codegen, step, b.icmp_signed("<", step.pos, step.size), "lines.line")
    newline = entry_alloca(b, i8, name="newline")
    b.store(ir.Constant(i8, _NEWLINE), newline)
    found = emit_find_bytes(b, step.data, step.size, newline, one, step.pos)
    hit = b.icmp_signed(">=", found, ir.Constant(i64, 0), name="hit")
    cut = b.select(hit, found, step.size, name="cut")
    b.store(b.select(hit, b.add(found, one), step.size), step.pos_ptr)
    filled = b.icmp_signed(">", cut, step.pos, name="filled")
    last = _byte_at(codegen, step, b.select(filled, b.sub(cut, one), step.pos))
    carriage = b.and_(b.and_(hit, filled), b.icmp_unsigned("==", last, ir.Constant(i8, _CR)))
    return _piece(codegen, step, step.pos, b.select(carriage, b.sub(cut, one), cut))


def _is_space(codegen: 'LLVMCodegen', byte: ir.Value) -> ir.Value:
    """White space, the set of `trim()`: the bytes 9 to 13 and 32."""
    b = codegen.builder
    i8 = ir.IntType(8)
    control = b.icmp_unsigned("<=", b.sub(byte, ir.Constant(i8, _TAB)),
                              ir.Constant(i8, _CR - _TAB))
    return b.or_(control, b.icmp_unsigned("==", byte, ir.Constant(i8, _SPACE)), name="space")


def _scan_while(codegen: 'LLVMCodegen', step: _TextStep, start: ir.Value, space: bool,
                name: str) -> ir.Value:
    """The first offset at or after `start` whose byte is not white space (`space`), or is
    white space (not `space`), or the size."""
    b = codegen.builder
    entry = b.block
    head = b.append_basic_block(f"{name}.head")
    read = b.append_basic_block(f"{name}.read")
    exit_block = b.append_basic_block(f"{name}.exit")
    b.branch(head)
    b.position_at_end(head)
    at = b.phi(step.pos.type, name=f"{name}_at")
    at.add_incoming(start, entry)
    b.cbranch(b.icmp_signed("<", at, step.size), read, exit_block)
    b.position_at_end(read)
    is_space = _is_space(codegen, _byte_at(codegen, step, at))
    at.add_incoming(b.add(at, ir.Constant(at.type, 1)), read)
    b.cbranch(is_space if space else b.not_(is_space), head, exit_block)
    b.position_at_end(exit_block)
    return at


def _split_whitespace_step(codegen: 'LLVMCodegen', step: _TextStep) -> ir.Value:
    """`split_whitespace`: the next run of bytes that are not white space. No item is
    empty."""
    b = codegen.builder
    start = _scan_while(codegen, step, step.pos, True, "skip")
    _go_on(codegen, step, b.icmp_signed("<", start, step.size), "words.word")
    end = _scan_while(codegen, step, start, False, "word")
    b.store(end, step.pos_ptr)
    return _piece(codegen, step, start, end)


def _chars_step(codegen: 'LLVMCodegen', step: _TextStep) -> ir.Value:
    """`chars`: the `char` whose UTF-8 bytes start at the position. The lead byte gives the
    count of bytes, and `emit_char_decode` reads them."""
    from sushi_lang.backend.string_chars import emit_char_decode
    from sushi_lang.backend.types.arrays.methods.utf8_validate import lead_bounds
    b = codegen.builder
    i64, i8 = codegen.types.i64, ir.IntType(8)
    _go_on(codegen, step, b.icmp_signed("<", step.pos, step.size), "chars.char")
    lead = _byte_at(codegen, step, step.pos)
    following, _low, _high = lead_bounds(b, lead)
    width = b.select(b.icmp_unsigned("<", lead, ir.Constant(i8, 0x80)), ir.Constant(i64, 1),
                     b.add(following, ir.Constant(i64, 1)), name="width")
    end = b.add(step.pos, width, name="char_end")
    end = b.select(b.icmp_signed("<=", end, step.size), end, step.size, name="char_end")
    b.store(end, step.pos_ptr)
    return emit_char_decode(b, step.text, step.pos, end)


#: One step for each producer over a text.
_TEXT_STEPS: dict[str, Callable[['LLVMCodegen', _TextStep], ir.Value]] = {
    "split": _split_step,
    "lines": _lines_step,
    "split_whitespace": _split_whitespace_step,
    "chars": _chars_step,
}
