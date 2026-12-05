"""String Padding and Repeat Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import ascii_of, string_size_i64
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_malloc, declare_memcpy
from sushi_lang.backend.string_chars import emit_char_count
from ...common import build_string_struct
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.expressions.memory import emit_byte_size_product, emit_byte_size_sum
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc


def emit_string_repeat(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_repeat({i8*, i64, i8} str, i64 n)`."""
    func_name = "string_repeat"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _i32, i64, string_type = get_string_types()

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(string_type, [string_type, i64])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "n"

    entry_block = func.append_basic_block("entry")
    check_n = func.append_basic_block("check_n")
    check_size = func.append_basic_block("check_size")
    allocate_block = func.append_basic_block("allocate")
    loop_cond = func.append_basic_block("loop_cond")
    loop_body = func.append_basic_block("loop_body")
    loop_done = func.append_basic_block("loop_done")
    return_empty = func.append_basic_block("return_empty")

    builder = ir.IRBuilder(entry_block)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    n = func.args[1]
    builder.branch(check_n)

    builder = ir.IRBuilder(check_n)
    n_positive = builder.icmp_signed(">", n, ir.Constant(i64, 0), name="n_positive")
    builder.cbranch(n_positive, check_size, return_empty)

    builder = ir.IRBuilder(check_size)
    size_nonzero = builder.icmp_unsigned(">", str_size, ir.Constant(i64, 0), name="size_nonzero")
    builder.cbranch(size_nonzero, allocate_block, return_empty)

    builder = ir.IRBuilder(allocate_block)
    total_size = emit_byte_size_product(builder, str_size, n, name="total_size")
    result_data = emit_checked_malloc(builder, malloc, total_size, name="result_data")
    allocate_end = builder.block

    builder.branch(loop_cond)

    builder = ir.IRBuilder(loop_cond)
    i_phi = builder.phi(i64, name="i")
    i_phi.add_incoming(ir.Constant(i64, 0), allocate_end)

    continue_loop = builder.icmp_unsigned("<", i_phi, n, name="continue_loop")
    builder.cbranch(continue_loop, loop_body, loop_done)

    builder = ir.IRBuilder(loop_body)
    offset = builder.mul(i_phi, str_size, name="offset")
    dest_ptr = builder.gep(result_data, [offset], name="dest_ptr")

    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [dest_ptr, str_data, str_size, is_volatile])

    i_next = builder.add(i_phi, ir.Constant(i64, 1), name="i_next")
    i_phi.add_incoming(i_next, loop_body)

    builder.branch(loop_cond)

    builder = ir.IRBuilder(loop_done)
    result_string = build_string_struct(builder, result_data, total_size, owned=1,
                                        ascii=ascii_of(builder, func.args[0]))
    builder.ret(result_string)

    builder = ir.IRBuilder(return_empty)
    null_ptr = ir.Constant(i8_ptr, None)
    empty_string = build_string_struct(builder, null_ptr, ir.Constant(i64, 0), owned=0, ascii=1)
    builder.ret(empty_string)

    return func


def emit_string_pad_left(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_pad_left({i8*, i64, i8} str, i64 width, {i8*, i64, i8} pad_char)`."""
    func_name = "string_pad_left"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _i32, i64, string_type = get_string_types()

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(string_type, [string_type, i64, string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "width"
    func.args[2].name = "pad_char"

    entry_block = func.append_basic_block("entry")
    no_padding_block = func.append_basic_block("no_padding")
    do_padding_block = func.append_basic_block("do_padding")
    padding_loop_block = func.append_basic_block("padding_loop")
    padding_done_block = func.append_basic_block("padding_done")
    return_block = func.append_basic_block("return")

    builder = ir.IRBuilder(entry_block)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    width = func.args[1]
    pad_data = builder.extract_value(func.args[2], 0, name="pad_data")
    pad_size = string_size_i64(builder, func.args[2], name="pad_size")

    current_chars = emit_char_count(builder, func.args[0])
    is_short = builder.icmp_signed("<", current_chars, width, name="is_short")
    has_pad = builder.icmp_signed(">", pad_size, ir.Constant(i64, 0), name="has_pad")
    needs_padding = builder.and_(is_short, has_pad, name="needs_padding")
    builder.cbranch(needs_padding, do_padding_block, no_padding_block)

    builder.position_at_end(no_padding_block)
    no_pad_copy = emit_checked_malloc(builder, malloc, str_size, name="no_pad_copy")
    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [no_pad_copy, str_data, str_size, is_volatile])
    no_pad_result = build_string_struct(builder, no_pad_copy, str_size, owned=1,
                                        ascii=ascii_of(builder, func.args[0]))
    no_padding_end = builder.block
    builder.branch(return_block)

    builder.position_at_end(do_padding_block)
    needed_chars = builder.sub(width, current_chars, name="needed_chars")
    pad_bytes = emit_byte_size_product(builder, needed_chars, pad_size, name="pad_bytes")
    total_size = emit_byte_size_sum(builder, pad_bytes, str_size, name="total_size")
    result_data = emit_checked_malloc(builder, malloc, total_size, name="result_data")

    idx_ptr = entry_alloca(builder, i64, name="idx_ptr")
    builder.store(ir.Constant(i64, 0), idx_ptr)
    offset_ptr = entry_alloca(builder, i64, name="offset_ptr")
    builder.store(ir.Constant(i64, 0), offset_ptr)
    builder.branch(padding_loop_block)

    builder.position_at_end(padding_loop_block)
    idx = builder.load(idx_ptr, name="idx")
    loop_continue = builder.icmp_signed("<", idx, needed_chars, name="loop_continue")

    padding_body_block = func.append_basic_block("padding_body")
    builder.cbranch(loop_continue, padding_body_block, padding_done_block)

    builder.position_at_end(padding_body_block)
    offset = builder.load(offset_ptr, name="offset")
    dest_ptr = builder.gep(result_data, [offset], name="dest_ptr")
    builder.call(memcpy, [dest_ptr, pad_data, pad_size, is_volatile])
    new_offset = builder.add(offset, pad_size, name="new_offset")
    builder.store(new_offset, offset_ptr)
    next_idx = builder.add(idx, ir.Constant(i64, 1), name="next_idx")
    builder.store(next_idx, idx_ptr)
    builder.branch(padding_loop_block)

    builder.position_at_end(padding_done_block)
    final_offset = builder.load(offset_ptr, name="final_offset")
    str_dest_ptr = builder.gep(result_data, [final_offset], name="str_dest_ptr")
    builder.call(memcpy, [str_dest_ptr, str_data, str_size, is_volatile])
    ascii = builder.and_(ascii_of(builder, func.args[0]), ascii_of(builder, func.args[2]),
                         name="ascii")
    padded_result = build_string_struct(builder, result_data, total_size, owned=1, ascii=ascii)
    builder.branch(return_block)

    builder.position_at_end(return_block)
    result_phi = builder.phi(string_type, name="result")
    result_phi.add_incoming(no_pad_result, no_padding_end)
    result_phi.add_incoming(padded_result, padding_done_block)
    builder.ret(result_phi)

    return func


def emit_string_pad_right(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_pad_right({i8*, i64, i8} str, i64 width, {i8*, i64, i8} pad_char)`."""
    func_name = "string_pad_right"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _i32, i64, string_type = get_string_types()

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(string_type, [string_type, i64, string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "width"
    func.args[2].name = "pad_char"

    entry_block = func.append_basic_block("entry")
    no_padding_block = func.append_basic_block("no_padding")
    do_padding_block = func.append_basic_block("do_padding")
    padding_loop_block = func.append_basic_block("padding_loop")
    return_block = func.append_basic_block("return")

    builder = ir.IRBuilder(entry_block)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    width = func.args[1]
    pad_data = builder.extract_value(func.args[2], 0, name="pad_data")
    pad_size = string_size_i64(builder, func.args[2], name="pad_size")

    current_chars = emit_char_count(builder, func.args[0])
    is_short = builder.icmp_signed("<", current_chars, width, name="is_short")
    has_pad = builder.icmp_signed(">", pad_size, ir.Constant(i64, 0), name="has_pad")
    needs_padding = builder.and_(is_short, has_pad, name="needs_padding")
    builder.cbranch(needs_padding, do_padding_block, no_padding_block)

    builder.position_at_end(no_padding_block)
    no_pad_copy = emit_checked_malloc(builder, malloc, str_size, name="no_pad_copy")
    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [no_pad_copy, str_data, str_size, is_volatile])
    no_pad_result = build_string_struct(builder, no_pad_copy, str_size, owned=1,
                                        ascii=ascii_of(builder, func.args[0]))
    no_padding_end = builder.block
    builder.branch(return_block)

    builder.position_at_end(do_padding_block)
    needed_chars = builder.sub(width, current_chars, name="needed_chars")
    pad_bytes = emit_byte_size_product(builder, needed_chars, pad_size, name="pad_bytes")
    total_size = emit_byte_size_sum(builder, str_size, pad_bytes, name="total_size")
    result_data = emit_checked_malloc(builder, malloc, total_size, name="result_data")

    builder.call(memcpy, [result_data, str_data, str_size, is_volatile])

    idx_ptr = entry_alloca(builder, i64, name="idx_ptr")
    builder.store(ir.Constant(i64, 0), idx_ptr)
    offset_ptr = entry_alloca(builder, i64, name="offset_ptr")
    builder.store(str_size, offset_ptr)
    builder.branch(padding_loop_block)

    builder.position_at_end(padding_loop_block)
    idx = builder.load(idx_ptr, name="idx")
    loop_continue = builder.icmp_signed("<", idx, needed_chars, name="loop_continue")

    padding_body_block = func.append_basic_block("padding_body")
    padding_done_block = func.append_basic_block("padding_done")
    builder.cbranch(loop_continue, padding_body_block, padding_done_block)

    builder.position_at_end(padding_body_block)
    offset = builder.load(offset_ptr, name="offset")
    dest_ptr = builder.gep(result_data, [offset], name="dest_ptr")
    builder.call(memcpy, [dest_ptr, pad_data, pad_size, is_volatile])
    new_offset = builder.add(offset, pad_size, name="new_offset")
    builder.store(new_offset, offset_ptr)
    next_idx = builder.add(idx, ir.Constant(i64, 1), name="next_idx")
    builder.store(next_idx, idx_ptr)
    builder.branch(padding_loop_block)

    builder.position_at_end(padding_done_block)
    ascii = builder.and_(ascii_of(builder, func.args[0]), ascii_of(builder, func.args[2]),
                         name="ascii")
    padded_result = build_string_struct(builder, result_data, total_size, owned=1, ascii=ascii)
    builder.branch(return_block)

    builder.position_at_end(return_block)
    result_phi = builder.phi(string_type, name="result")
    result_phi.add_incoming(no_pad_result, no_padding_end)
    result_phi.add_incoming(padded_result, padding_done_block)
    builder.ret(result_phi)

    return func
