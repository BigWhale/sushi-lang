"""Basic String Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_chars import emit_char_count
from sushi_lang.backend.string_layout import ascii_of, owned_of, string_size_i64, string_value
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_malloc, declare_memcpy
from sushi_lang.backend.runtime.text_scan import load_word
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_realloc
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc, emit_checked_realloc


def emit_string_size(module: ir.Module) -> ir.Function:
    """Emit `i64 string_size({i8*, i64, i8} str)`: the stored size field."""
    func_name = "string_size"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _, i64, string_type = get_string_types()

    fn_ty = ir.FunctionType(i64, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    entry_block = func.append_basic_block("entry")
    builder = ir.IRBuilder(entry_block)

    builder.ret(string_size_i64(builder, func.args[0], name="size"))

    return func


def emit_string_len(module: ir.Module) -> ir.Function:
    """Emit `i64 string_len({i8*, i64, i8} str)`: the count of UTF-8 characters."""
    func_name = "string_len"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _, i64, string_type = get_string_types()

    fn_ty = ir.FunctionType(i64, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    builder = ir.IRBuilder(func.append_basic_block("entry"))
    builder.ret(emit_char_count(builder, func.args[0]))

    return func


def emit_string_is_ascii(module: ir.Module) -> ir.Function:
    """Emit `i8 string_is_ascii({i8*, i64, i8} str)`: 1 at once when the ASCII bit is set.
    Else a scan reads 8 bytes at a time, then the tail, and stops at the first byte at or
    above 0x80."""
    func = module.globals.get("string_is_ascii")
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i8, _, _, i64, string_type = get_string_types()
    func = ir.Function(module, ir.FunctionType(i8, [string_type]), name="string_is_ascii")
    text = func.args[0]
    text.name = "str"
    entry, word_header, word_body, tail_header, tail_body, yes, no = (
        func.append_basic_block(name) for name in
        ("entry", "word_header", "word_body", "tail_header", "tail_body", "yes", "no"))

    builder = ir.IRBuilder(entry)
    data = builder.extract_value(text, 0, name="data")
    size = string_size_i64(builder, text, name="size")
    words_end = builder.and_(size, ir.Constant(i64, ~7), name="words_end")
    builder.cbranch(ascii_of(builder, text), yes, word_header)

    builder.position_at_end(word_header)
    word_index = builder.phi(i64, name="word_index")
    word_index.add_incoming(ir.Constant(i64, 0), entry)
    builder.cbranch(builder.icmp_signed("<", word_index, words_end), word_body, tail_header)

    builder.position_at_end(word_body)
    high = builder.and_(load_word(builder, data, word_index),
                        ir.Constant(i64, 0x8080808080808080), name="high")
    word_index.add_incoming(builder.add(word_index, ir.Constant(i64, 8)), word_body)
    builder.cbranch(builder.icmp_unsigned("!=", high, ir.Constant(i64, 0)), no, word_header)

    builder.position_at_end(tail_header)
    tail_index = builder.phi(i64, name="tail_index")
    tail_index.add_incoming(word_index, word_header)
    builder.cbranch(builder.icmp_signed("<", tail_index, size), tail_body, yes)

    builder.position_at_end(tail_body)
    byte = builder.load(builder.gep(data, [tail_index]), name="byte")
    tail_index.add_incoming(builder.add(tail_index, ir.Constant(i64, 1)), tail_body)
    builder.cbranch(builder.icmp_unsigned(">=", byte, ir.Constant(i8, 0x80)), no, tail_header)

    builder.position_at_end(yes)
    builder.ret(ir.Constant(i8, 1))
    builder.position_at_end(no)
    builder.ret(ir.Constant(i8, 0))
    return func


def emit_string_concat(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_concat({i8*, i64, i8} str1, {i8*, i64, i8} str2)`."""
    func_name = "string_concat"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _, i64, string_type = get_string_types()

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(string_type, [string_type, string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str1"
    func.args[1].name = "str2"

    entry_block = func.append_basic_block("entry")
    builder = ir.IRBuilder(entry_block)

    data1 = builder.extract_value(func.args[0], 0, name="data1")
    size1 = string_size_i64(builder, func.args[0], name="size1")
    data2 = builder.extract_value(func.args[1], 0, name="data2")
    size2 = string_size_i64(builder, func.args[1], name="size2")

    total_size = builder.add(size1, size2, name="total_size")

    new_data = emit_checked_malloc(builder, malloc, total_size, name="new_data")

    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [new_data, data1, size1, is_volatile])

    offset_ptr = builder.gep(new_data, [size1], name="offset_ptr")
    builder.call(memcpy, [offset_ptr, data2, size2, is_volatile])

    ascii = builder.and_(ascii_of(builder, func.args[0]), ascii_of(builder, func.args[1]),
                         name="ascii")
    builder.ret(string_value(builder, new_data, total_size, owned=1, ascii=ascii, name="result"))

    return func


def emit_string_append(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_append({i8*, i64, i8} str1, {i8*, i64, i8} str2)`.

    The backend calls it for `s := s.concat(x)` (docs/design/string-representation.md):
    `str1` is the value the rebind would destroy, so an owned buffer grows in place. A
    `str2` that points into that buffer is read at its new address. A buffer that `str1`
    does not own is copied, as `string_concat` does.
    """
    func_name = "string_append"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _, i64, string_type = get_string_types()

    concat = emit_string_concat(module)
    realloc = declare_realloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(string_type, [string_type, string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str1"
    func.args[1].name = "str2"

    builder = ir.IRBuilder(func.append_basic_block("entry"))
    grow_block = func.append_basic_block("grow")
    copy_block = func.append_basic_block("copy")

    builder.cbranch(owned_of(builder, func.args[0]), grow_block, copy_block)

    builder.position_at_end(copy_block)
    builder.ret(builder.call(concat, [func.args[0], func.args[1]], name="copied"))

    builder.position_at_end(grow_block)
    data1 = builder.extract_value(func.args[0], 0, name="data1")
    size1 = string_size_i64(builder, func.args[0], name="size1")
    data2 = builder.extract_value(func.args[1], 0, name="data2")
    size2 = string_size_i64(builder, func.args[1], name="size2")
    total_size = builder.add(size1, size2, name="total_size")

    start1 = builder.ptrtoint(data1, i64, name="start1")
    start2 = builder.ptrtoint(data2, i64, name="start2")
    offset2 = builder.sub(start2, start1, name="offset2")
    inside = builder.icmp_unsigned("<", offset2, size1, name="inside")

    # realloc(p, 0) may free p and answer null, which reads as a failed allocation.
    one = ir.Constant(i64, 1)
    request = builder.select(builder.icmp_unsigned("==", total_size, ir.Constant(i64, 0)),
                             one, total_size, name="request")
    new_data = emit_checked_realloc(builder, realloc, data1, request, name="new_data")

    moved2 = builder.gep(new_data, [offset2], name="moved2")
    source = builder.select(inside, moved2, data2, name="source")
    tail = builder.gep(new_data, [size1], name="tail")
    builder.call(memcpy, [tail, source, size2, ir.Constant(ir.IntType(1), 0)])

    ascii = builder.and_(ascii_of(builder, func.args[0]), ascii_of(builder, func.args[1]),
                         name="ascii")
    builder.ret(string_value(builder, new_data, total_size, owned=1, ascii=ascii, name="result"))

    return func
