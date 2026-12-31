"""The emitters of the string methods of `METHOD_SPECS` (`semantics/string_methods.py`).

`len`, `size` and `is_ascii` are emitted inline at the call. Each other method is a function
with internal linkage, emitted once in each module that calls it (get or emit): a program
of two units has two private copies and no duplicate symbol. `llvm_strlen` keeps the
linkage of a runtime symbol (`INLINE_RUNTIME_SYMBOLS`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import llvmlite.ir as ir

from sushi_lang.backend.functions.signature import call_signature
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.runtime.freeze import freeze
from sushi_lang.backend.runtime.text_scan import emit_find_bytes, emit_find_last_bytes, load_word
from sushi_lang.backend.string_chars import emit_char_count, emit_char_range
from sushi_lang.backend.string_layout import (
    ascii_of, owned_of, string_size_i64, string_value, string_view,
)
from sushi_lang.semantics.string_methods import (
    METHOD_SPECS, STRING_APPEND, STRING_HAS_PREFIX, STRING_HAS_SUFFIX, string_method_symbol,
)
from sushi_lang.sushi_stdlib.src.libc_declarations import (
    declare_libc, declare_malloc, declare_memcpy, declare_realloc,
)
from sushi_lang.sushi_stdlib.src.results import emit_none, emit_some
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc, emit_checked_realloc
from sushi_lang.sushi_stdlib.src.type_definitions import (
    get_basic_types, get_string_types, get_tuple_type,
)

_I8 = ir.IntType(8)
_I64 = ir.IntType(64)


def _defined(module: ir.Module, name: str) -> Optional[ir.Function]:
    func = module.globals.get(name)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func
    return None


def _new_function(module: ir.Module, name: str, function_type: ir.FunctionType,
                  arg_names: tuple[str, ...]) -> ir.Function:
    """An internal function `name` with the type `function_type`, and no body yet."""
    func = ir.Function(module, function_type, name=name)
    func.linkage = "internal"
    for arg, arg_name in zip(func.args, arg_names, strict=True):
        arg.name = arg_name
    return func


def _method_function(module: ir.Module, method: str,
                     arg_names: tuple[str, ...]) -> ir.Function:
    """The internal function of the method `method`, with the signature of its row."""
    from sushi_lang.backend.expressions.calls.stdlib.strings import string_method_function_type
    return _new_function(module, string_method_symbol(method),
                         string_method_function_type(METHOD_SPECS[method]), arg_names)


# --- inline ------------------------------------------------------------------------------


def emit_strlen(module: ir.Module) -> ir.Function:
    """Get or emit `i64 llvm_strlen(i8* str)`: the byte count of a NUL-terminated text."""
    func = _defined(module, "llvm_strlen")
    if func is not None:
        return func
    _, i8_ptr, _, _ = get_basic_types()
    func = ir.Function(module, call_signature(_I64, [i8_ptr]).function_type, name="llvm_strlen")
    # Each unit that needs the helper emits its own body; linkonce_odr lets the linker
    # collapse them.
    func.linkage = "linkonce_odr"
    func.args[0].name = "str"
    entry, header, body, done = (func.append_basic_block(name) for name in
                                 ("entry", "loop_header", "loop_body", "loop_exit"))
    builder = ir.IRBuilder(entry)
    counter = entry_alloca(builder, _I64, name="counter")
    builder.store(ir.Constant(_I64, 0), counter)
    builder.branch(header)
    builder.position_at_end(header)
    char = builder.load(builder.gep(func.args[0], [builder.load(counter, name="idx")]),
                        name="char")
    builder.cbranch(builder.icmp_unsigned("==", char, ir.Constant(_I8, 0), name="is_null"),
                    done, body)
    builder.position_at_end(body)
    builder.store(builder.add(builder.load(counter), ir.Constant(_I64, 1), name="next_idx"),
                  counter)
    builder.branch(header)
    builder.position_at_end(done)
    builder.ret(builder.load(counter, name="length"))
    return func


def emit_is_empty(builder: ir.IRBuilder, text: ir.Value) -> ir.Value:
    """`text.is_empty()` inline: an i8."""
    size = string_size_i64(builder, text, name="size")
    return builder.zext(builder.icmp_unsigned("==", size, ir.Constant(_I64, 0)), _I8,
                        name="is_empty")


def _emit_size(builder: ir.IRBuilder, text: ir.Value) -> ir.Value:
    return string_size_i64(builder, text, name="size")


def _emit_len(builder: ir.IRBuilder, text: ir.Value) -> ir.Value:
    return emit_char_count(builder, text)


def emit_ascii_bit(builder: ir.IRBuilder, text: ir.Value) -> ir.Value:
    """`text.__sushi_ascii_bit()` inline, an i8: the cached ASCII bit, with no scan (a bundled
    stdlib unit only). Delete it when the string value has a second flag for "known to be not
    ASCII": `is_ascii()` then answers at once for each string whose producer knew."""
    return builder.zext(ascii_of(builder, text), _I8, name="ascii_bit")


def _emit_is_ascii(builder: ir.IRBuilder, text: ir.Value) -> ir.Value:
    """`text.is_ascii()` inline, an i8: 1 at once when the ASCII bit is set. Else a scan
    reads 8 bytes at a time, then the tail, and stops at the first byte at or above 0x80.
    The builder must be at the end of its block."""
    start = builder.block
    word_header, word_body, tail_header, tail_body, done = (
        builder.append_basic_block(f"is_ascii_{name}") for name in
        ("word_header", "word_body", "tail_header", "tail_body", "done"))
    data = builder.extract_value(text, 0, name="data")
    size = string_size_i64(builder, text, name="size")
    words_end = builder.and_(size, ir.Constant(_I64, ~7), name="words_end")
    builder.cbranch(ascii_of(builder, text), done, word_header)

    builder.position_at_end(word_header)
    word_index = builder.phi(_I64, name="word_index")
    word_index.add_incoming(ir.Constant(_I64, 0), start)
    builder.cbranch(builder.icmp_signed("<", word_index, words_end), word_body, tail_header)

    builder.position_at_end(word_body)
    high = builder.and_(load_word(builder, data, word_index),
                        ir.Constant(_I64, 0x8080808080808080), name="high")
    word_index.add_incoming(builder.add(word_index, ir.Constant(_I64, 8)), word_body)
    builder.cbranch(builder.icmp_unsigned("!=", high, ir.Constant(_I64, 0)), done, word_header)

    builder.position_at_end(tail_header)
    tail_index = builder.phi(_I64, name="tail_index")
    tail_index.add_incoming(word_index, word_header)
    builder.cbranch(builder.icmp_signed("<", tail_index, size), tail_body, done)

    builder.position_at_end(tail_body)
    byte = builder.load(builder.gep(data, [tail_index]), name="byte")
    tail_index.add_incoming(builder.add(tail_index, ir.Constant(_I64, 1)), tail_body)
    builder.cbranch(builder.icmp_unsigned(">=", byte, ir.Constant(_I8, 0x80)), done, tail_header)

    builder.position_at_end(done)
    answer = builder.phi(_I8, name="is_ascii")
    for block, value in ((start, 1), (word_body, 0), (tail_header, 1), (tail_body, 0)):
        answer.add_incoming(ir.Constant(_I8, value), block)
    return answer


# --- concat --------------------------------------------------------------------------------


def emit_string_concat(module: ir.Module) -> ir.Function:
    """Get or emit `string string_concat(string str1, string str2)`: a new owned string."""
    func = _defined(module, string_method_symbol("concat"))
    if func is not None:
        return func
    malloc, memcpy = declare_malloc(module), declare_memcpy(module)
    func = _method_function(module, "concat", ("str1", "str2"))
    first, second = func.args
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    data1 = builder.extract_value(first, 0, name="data1")
    size1 = string_size_i64(builder, first, name="size1")
    data2 = builder.extract_value(second, 0, name="data2")
    size2 = string_size_i64(builder, second, name="size2")
    total_size = builder.add(size1, size2, name="total_size")
    new_data = emit_checked_malloc(builder, malloc, total_size, name="new_data")
    no = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [new_data, data1, size1, no])
    builder.call(memcpy, [builder.gep(new_data, [size1], name="offset_ptr"), data2, size2, no])
    ascii = builder.and_(ascii_of(builder, first), ascii_of(builder, second), name="ascii")
    builder.ret(string_value(builder, new_data, total_size, owned=1, ascii=ascii, name="result"))
    return func


def emit_string_append(module: ir.Module) -> ir.Function:
    """Get or emit `string string_append(string str1, string str2)`.

    The backend calls it for `s := s.concat(x)` (docs/design/string-representation.md):
    `str1` is the value the rebind would destroy, so an owned buffer grows in place. A
    `str2` that points into that buffer is read at its new address. A buffer that `str1`
    does not own is copied, as `string_concat` does.
    """
    func = _defined(module, STRING_APPEND)
    if func is not None:
        return func
    concat = emit_string_concat(module)
    realloc, memcpy = declare_realloc(module), declare_memcpy(module)
    func = _new_function(module, STRING_APPEND, concat.function_type, ("str1", "str2"))
    first, second = func.args
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    grow_block = func.append_basic_block("grow")
    copy_block = func.append_basic_block("copy")
    builder.cbranch(owned_of(builder, first), grow_block, copy_block)

    builder.position_at_end(copy_block)
    builder.ret(builder.call(concat, [first, second], name="copied"))

    builder.position_at_end(grow_block)
    data1 = builder.extract_value(first, 0, name="data1")
    size1 = string_size_i64(builder, first, name="size1")
    data2 = builder.extract_value(second, 0, name="data2")
    size2 = string_size_i64(builder, second, name="size2")
    total_size = builder.add(size1, size2, name="total_size")
    start1 = builder.ptrtoint(data1, _I64, name="start1")
    start2 = builder.ptrtoint(data2, _I64, name="start2")
    offset2 = builder.sub(start2, start1, name="offset2")
    inside = builder.icmp_unsigned("<", offset2, size1, name="inside")
    # realloc(p, 0) may free p and answer null, which reads as a failed allocation.
    request = builder.select(builder.icmp_unsigned("==", total_size, ir.Constant(_I64, 0)),
                             ir.Constant(_I64, 1), total_size, name="request")
    new_data = emit_checked_realloc(builder, realloc, data1, request, name="new_data")
    moved2 = builder.gep(new_data, [offset2], name="moved2")
    source = builder.select(inside, moved2, data2, name="source")
    tail = builder.gep(new_data, [size1], name="tail")
    builder.call(memcpy, [tail, source, size2, ir.Constant(ir.IntType(1), 0)])
    ascii = builder.and_(ascii_of(builder, first), ascii_of(builder, second), name="ascii")
    builder.ret(string_value(builder, new_data, total_size, owned=1, ascii=ascii, name="result"))
    return func


# --- search --------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Scan:
    """The values of one search that a hook can read."""

    string: ir.Value
    str_size: ir.Value
    needle_size: ir.Value


_Found = Callable[[ir.IRBuilder, _Scan, ir.Value], None]
_Exhausted = Callable[[ir.IRBuilder], None]


def _emit_search(func: ir.Function, *, on_found: _Found, on_exhausted: _Exhausted,
                 reverse: bool) -> ir.Function:
    """The body of `func(string str, string needle)` over `emit_find_bytes`.

    `on_found` gets the byte offset of the first match, or of the last match in `reverse`
    (`emit_find_last_bytes`); an empty needle is a match at the start of the string (the end
    in `reverse`). `on_exhausted` answers when there is no match.
    """
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    size_check_block = func.append_basic_block("size_check")
    search_block = func.append_basic_block("search")
    found_block = func.append_basic_block("found")
    exhausted_block = func.append_basic_block("exhausted")

    zero = ir.Constant(_I64, 0)
    text, needle = func.args
    str_data = builder.extract_value(text, 0, name="str_data")
    str_size = string_size_i64(builder, text, name="str_size")
    needle_data = builder.extract_value(needle, 0, name="needle_data")
    needle_size = string_size_i64(builder, needle, name="needle_size")
    is_empty = builder.icmp_unsigned("==", needle_size, zero, name="is_empty")
    entry_block = builder.block
    builder.cbranch(is_empty, found_block, size_check_block)

    builder.position_at_end(size_check_block)
    size_ok = builder.icmp_unsigned("<=", needle_size, str_size, name="size_ok")
    builder.cbranch(size_ok, search_block, exhausted_block)

    builder.position_at_end(search_block)
    if reverse:
        at = emit_find_last_bytes(builder, str_data, str_size, needle_data, needle_size)
    else:
        at = emit_find_bytes(builder, str_data, str_size, needle_data, needle_size, zero)
    hit = builder.icmp_signed(">=", at, zero, name="hit")
    searched_block = builder.block
    builder.cbranch(hit, found_block, exhausted_block)

    builder.position_at_end(found_block)
    found_at = builder.phi(_I64, name="found_at")
    found_at.add_incoming(str_size if reverse else zero, entry_block)
    found_at.add_incoming(at, searched_block)
    on_found(builder, _Scan(text, str_size, needle_size), found_at)

    builder.position_at_end(exhausted_block)
    on_exhausted(builder)
    return func


def _emit_string_split_at(module: ir.Module, method: str, reverse: bool) -> ir.Function:
    """Get or emit a search that answers the two parts around its match as
    `Maybe@((string, string))`.

    Each part is a view of the receiver: no copy, the owned bit clear, and the ASCII bit of
    the receiver. The separator is in neither part. An empty separator matches at the start
    of the scan: at byte 0 forward, and at the end of the string in `reverse`.
    """
    func = _defined(module, string_method_symbol(method))
    if func is not None:
        return func
    func = _method_function(module, method, ("str", "needle"))
    maybe_type = func.function_type.return_type
    string_type = get_string_types()[4]
    pair_type = get_tuple_type([string_type, string_type])

    def on_found(builder: ir.IRBuilder, scan: _Scan, at: ir.Value) -> None:
        after = builder.add(at, scan.needle_size, name="after")
        head = string_view(builder, scan.string, ir.Constant(at.type, 0), at, name="head")
        tail = string_view(builder, scan.string, after,
                           builder.sub(scan.str_size, after, name="tail_size"), name="tail")
        pair = builder.insert_value(ir.Constant(pair_type, ir.Undefined), head, 0)
        pair = builder.insert_value(pair, tail, 1, name="parts")
        builder.ret(emit_some(builder, maybe_type, pair))

    return _emit_search(func, on_found=on_found,
                        on_exhausted=lambda builder: builder.ret(emit_none(builder, maybe_type)),
                        reverse=reverse)


def emit_string_split_once(module: ir.Module) -> ir.Function:
    """Get or emit `Maybe@((string, string)) string_split_once(string str, string needle)`."""
    return _emit_string_split_at(module, "split_once", reverse=False)


def emit_string_rsplit_once(module: ir.Module) -> ir.Function:
    """Get or emit `Maybe@((string, string)) string_rsplit_once(string str, string needle)`."""
    return _emit_string_split_at(module, "rsplit_once", reverse=True)


# --- trim ----------------------------------------------------------------------------------


def _branch_on_space(builder: ir.IRBuilder, data: ir.Value, in_bounds: ir.Value,
                     index: ir.Value, more: ir.Block, done: ir.Block) -> None:
    """Branch to `more` when `in_bounds` holds and the byte `data[index]` is white space (9 to
    13, or 32: the C `isspace` set), else to `done`. The byte is loaded only in bounds."""
    load_block = builder.function.append_basic_block(f"{builder.block.name}_byte")
    builder.cbranch(in_bounds, load_block, done)
    builder.position_at_end(load_block)
    byte = builder.load(builder.gep(data, [index], name="char_ptr"), name="char_byte")
    is_space = builder.icmp_unsigned("==", byte, ir.Constant(_I8, 32), name="is_space")
    is_control = builder.icmp_unsigned("<=", builder.sub(byte, ir.Constant(_I8, 9)),
                                       ir.Constant(_I8, 4), name="is_control_space")
    builder.cbranch(builder.or_(is_space, is_control, name="is_ws"), more, done)


def _emit_trim(module: ir.Module, method: str, left: bool, right: bool) -> ir.Function:
    """Get or emit `string string_<method>(string str)`: a view of `str` without the white
    space at its start (`left`) and at its end (`right`)."""
    func = _defined(module, string_method_symbol(method))
    if func is not None:
        return func
    func = _method_function(module, method, ("str",))
    text = func.args[0]
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    # In a chain of calls, LoopStrengthReduce expands the pointer over each earlier loop (#1559).
    data = freeze(builder, builder.extract_value(text, 0), name="data")
    start_ptr = entry_alloca(builder, _I64, name="start_ptr")
    end_ptr = entry_alloca(builder, _I64, name="end_ptr")
    builder.store(ir.Constant(_I64, 0), start_ptr)
    builder.store(string_size_i64(builder, text, name="size"), end_ptr)

    def _walk_trim(side: str, step: int) -> None:
        cond = func.append_basic_block(f"{side}_loop_cond")
        body = func.append_basic_block(f"{side}_loop_body")
        done = func.append_basic_block(f"{side}_done")
        builder.branch(cond)
        builder.position_at_end(cond)
        start = builder.load(start_ptr, name="start")
        end = builder.load(end_ptr, name="end")
        index = start if step > 0 else builder.sub(end, ir.Constant(_I64, 1), name="char_idx")
        in_bounds = builder.icmp_signed("<", start, end, name="in_bounds")
        _branch_on_space(builder, data, in_bounds, index, body, done)
        builder.position_at_end(body)
        moved, advance = (start_ptr, builder.add) if step > 0 else (end_ptr, builder.sub)
        builder.store(advance(builder.load(moved), ir.Constant(_I64, 1), flags=("nuw", "nsw")),
                      moved)
        builder.branch(cond)
        builder.position_at_end(done)

    if left:
        _walk_trim("left", 1)
    if right:
        _walk_trim("right", -1)
    start = builder.load(start_ptr, name="final_start")
    size = builder.sub(builder.load(end_ptr, name="final_end"), start, name="new_size")
    builder.ret(string_view(builder, text, start, size))
    return func


def emit_string_trim(module: ir.Module) -> ir.Function:
    """Get or emit `string string_trim(string str)`."""
    return _emit_trim(module, "trim", left=True, right=True)


def emit_string_tleft(module: ir.Module) -> ir.Function:
    """Get or emit `string string_tleft(string str)`."""
    return _emit_trim(module, "tleft", left=True, right=False)


def emit_string_tright(module: ir.Module) -> ir.Function:
    """Get or emit `string string_tright(string str)`."""
    return _emit_trim(module, "tright", left=False, right=True)


# --- strip ---------------------------------------------------------------------------------


def _emit_affix_check(module: ir.Module, at_end: bool) -> ir.Function:
    """Get or emit `i8 string_has_prefix(string str, string affix)`, or `string_has_suffix`
    when `at_end`: one `memcmp` of the affix with the start of `str`, or with its end. An
    empty affix matches with no `memcmp`."""
    name = STRING_HAS_SUFFIX if at_end else STRING_HAS_PREFIX
    func = _defined(module, name)
    if func is not None:
        return func
    string_type = get_string_types()[4]
    func = _new_function(module, name,
                         call_signature(_I8, [string_type, string_type]).function_type,
                         ("str", "affix"))
    text, affix = func.args
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    sized = func.append_basic_block("sized")
    compare = func.append_basic_block("compare")
    too_long = func.append_basic_block("too_long")
    empty_affix = func.append_basic_block("empty_affix")
    str_size = string_size_i64(builder, text, name="str_size")
    affix_size = string_size_i64(builder, affix, name="affix_size")
    builder.cbranch(builder.icmp_unsigned("==", affix_size, ir.Constant(_I64, 0), name="no_affix"),
                    empty_affix, sized)

    builder.position_at_end(sized)
    size_ok = builder.icmp_unsigned("<=", affix_size, str_size, name="size_ok")
    builder.cbranch(size_ok, compare, too_long)

    builder.position_at_end(compare)
    offset = builder.sub(str_size, affix_size) if at_end else ir.Constant(_I64, 0)
    window = builder.gep(builder.extract_value(text, 0), [offset], name="window")
    differs = builder.call(declare_libc(module, "memcmp"),
                           [window, builder.extract_value(affix, 0), affix_size])
    builder.ret(builder.zext(builder.icmp_signed("==", differs, ir.Constant(differs.type, 0)),
                             _I8))

    builder.position_at_end(too_long)
    builder.ret(ir.Constant(_I8, 0))
    builder.position_at_end(empty_affix)
    builder.ret(ir.Constant(_I8, 1))
    return func


def _emit_strip(module: ir.Module, method: str, at_end: bool) -> ir.Function:
    """Get or emit `string string_<method>(string str, string affix)`: a view of `str`
    without `affix` at its start, or at its end when `at_end`. A miss answers a view of all
    of `str`."""
    func = _defined(module, string_method_symbol(method))
    if func is not None:
        return func
    check = _emit_affix_check(module, at_end)
    func = _method_function(module, method, ("str", "affix"))
    text, affix = func.args
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    found = builder.icmp_unsigned("!=", builder.call(check, [text, affix]),
                                  ir.Constant(_I8, 0), name="found")
    zero = ir.Constant(_I64, 0)
    cut = builder.select(found, string_size_i64(builder, affix, name="affix_size"), zero,
                         name="cut")
    size = builder.sub(string_size_i64(builder, text, name="str_size"), cut, name="size")
    builder.ret(string_view(builder, text, zero if at_end else cut, size))
    return func


def emit_string_strip_prefix(module: ir.Module) -> ir.Function:
    """Get or emit `string string_strip_prefix(string str, string prefix)`."""
    return _emit_strip(module, "strip_prefix", at_end=False)


def emit_string_strip_suffix(module: ir.Module) -> ir.Function:
    """Get or emit `string string_strip_suffix(string str, string suffix)`."""
    return _emit_strip(module, "strip_suffix", at_end=True)


# --- get -----------------------------------------------------------------------------------


def emit_string_get(module: ir.Module) -> ir.Function:
    """Get or emit `Maybe@(string) string_get(string str, i64 start, i64 end)`: a view of the
    characters `start..end`, or None when `0 <= start <= end <= count` is false. One
    character-range scan (`emit_char_range`) finds both byte offsets."""
    func = _defined(module, string_method_symbol("get"))
    if func is not None:
        return func
    func = _method_function(module, "get", ("str", "start", "end"))
    maybe_type = func.function_type.return_type
    text, start, end = func.args
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    first, last, ok = emit_char_range(builder, text, start, end)
    in_range = func.append_basic_block("in_range")
    out_of_range = func.append_basic_block("out_of_range")
    builder.cbranch(ok, in_range, out_of_range)

    builder.position_at_end(in_range)
    view = string_view(builder, text, first, builder.sub(last, first, name="size"))
    builder.ret(emit_some(builder, maybe_type, view))
    builder.position_at_end(out_of_range)
    builder.ret(emit_none(builder, maybe_type))
    return func


# --- the table -----------------------------------------------------------------------------

_Inline = Callable[[ir.IRBuilder, ir.Value], ir.Value]

#: The methods of `METHOD_SPECS` that are emitted at the call.
INLINE_EMITTERS: dict[str, _Inline] = {
    "len": _emit_len,
    "size": _emit_size,
    "is_ascii": _emit_is_ascii,
}

#: The get-or-emit function of each other method of `METHOD_SPECS`.
FUNCTION_EMITTERS: dict[str, Callable[[ir.Module], ir.Function]] = {
    "concat": emit_string_concat,
    "split_once": emit_string_split_once,
    "rsplit_once": emit_string_rsplit_once,
    "trim": emit_string_trim,
    "tleft": emit_string_tleft,
    "tright": emit_string_tright,
    "strip_prefix": emit_string_strip_prefix,
    "strip_suffix": emit_string_strip_suffix,
    "get": emit_string_get,
}


def emit_string_method(builder: ir.IRBuilder, method: str, receiver: ir.Value,
                       args: list[ir.Value]) -> ir.Value:
    """The answer of the method `method` of `METHOD_SPECS` on `receiver`, at the builder.
    The builder must be at the end of its block."""
    inline = INLINE_EMITTERS.get(method)
    if inline is not None:
        return inline(builder, receiver)
    func = FUNCTION_EMITTERS[method](builder.module)
    return builder.call(func, [receiver, *args], name=f"{method}_result")
