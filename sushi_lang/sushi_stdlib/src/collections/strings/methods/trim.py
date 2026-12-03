"""Trim String Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_size_i64
from ..intrinsics import declare_isspace_intrinsic
from ..common import declare_malloc, declare_memcpy, allocate_substring
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.backend.memory.allocas import entry_alloca


def emit_string_tleft(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_tleft({i8*, i64, i8} str)`."""
    func_name = "string_tleft"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, i32, i64, string_type = get_string_types()

    fn_ty = ir.FunctionType(string_type, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    isspace = declare_isspace_intrinsic(module)
    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    entry_block = func.append_basic_block("entry")
    loop_cond_block = func.append_basic_block("loop_cond")
    loop_body_block = func.append_basic_block("loop_body")
    after_loop_block = func.append_basic_block("after_loop")

    builder = ir.IRBuilder(entry_block)
    data = builder.extract_value(func.args[0], 0, name="data")
    size = string_size_i64(builder, func.args[0], name="size")

    start_ptr = entry_alloca(builder, i64, name="start_ptr")
    builder.store(ir.Constant(i64, 0), start_ptr)
    builder.branch(loop_cond_block)

    builder = ir.IRBuilder(loop_cond_block)
    start_val = builder.load(start_ptr, name="start")
    is_in_bounds = builder.icmp_signed("<", start_val, size, name="is_in_bounds")

    char_ptr = builder.gep(data, [start_val], name="char_ptr")
    char_byte = builder.load(char_ptr, name="char_byte")
    char_extended = builder.zext(char_byte, i32, name="char_extended")
    is_ws = builder.call(isspace, [char_extended], name="is_ws")
    is_ws_bool = builder.icmp_unsigned("!=", is_ws, ir.Constant(i8, 0), name="is_ws_bool")

    should_continue = builder.and_(is_in_bounds, is_ws_bool, name="should_continue")
    builder.cbranch(should_continue, loop_body_block, after_loop_block)

    builder = ir.IRBuilder(loop_body_block)
    start_val_inc = builder.load(start_ptr, name="start_inc")
    next_start = builder.add(start_val_inc, ir.Constant(i64, 1), name="next_start")
    builder.store(next_start, start_ptr)
    builder.branch(loop_cond_block)

    builder = ir.IRBuilder(after_loop_block)
    final_start = builder.load(start_ptr, name="final_start")
    new_size = builder.sub(size, final_start, name="new_size")

    result = allocate_substring(builder, malloc, memcpy, data, final_start, new_size, i64)
    builder.ret(result)

    return func


def emit_string_tright(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_tright({i8*, i64, i8} str)`."""
    func_name = "string_tright"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, i32, i64, string_type = get_string_types()

    fn_ty = ir.FunctionType(string_type, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    isspace = declare_isspace_intrinsic(module)
    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    entry_block = func.append_basic_block("entry")
    loop_cond_block = func.append_basic_block("loop_cond")
    loop_body_block = func.append_basic_block("loop_body")
    after_loop_block = func.append_basic_block("after_loop")

    builder = ir.IRBuilder(entry_block)
    data = builder.extract_value(func.args[0], 0, name="data")
    size = string_size_i64(builder, func.args[0], name="size")

    end_ptr = entry_alloca(builder, i64, name="end_ptr")
    builder.store(size, end_ptr)
    builder.branch(loop_cond_block)

    builder = ir.IRBuilder(loop_cond_block)
    end_val = builder.load(end_ptr, name="end")
    is_positive = builder.icmp_signed(">", end_val, ir.Constant(i64, 0), name="is_positive")

    char_idx = builder.sub(end_val, ir.Constant(i64, 1), name="char_idx")
    char_ptr = builder.gep(data, [char_idx], name="char_ptr")
    char_byte = builder.load(char_ptr, name="char_byte")
    char_extended = builder.zext(char_byte, i32, name="char_extended")
    is_ws = builder.call(isspace, [char_extended], name="is_ws")
    is_ws_bool = builder.icmp_unsigned("!=", is_ws, ir.Constant(i8, 0), name="is_ws_bool")

    should_continue = builder.and_(is_positive, is_ws_bool, name="should_continue")
    builder.cbranch(should_continue, loop_body_block, after_loop_block)

    builder = ir.IRBuilder(loop_body_block)
    end_val_dec = builder.load(end_ptr, name="end_dec")
    next_end = builder.sub(end_val_dec, ir.Constant(i64, 1), name="next_end")
    builder.store(next_end, end_ptr)
    builder.branch(loop_cond_block)

    builder = ir.IRBuilder(after_loop_block)
    final_end = builder.load(end_ptr, name="final_end")

    zero_offset = ir.Constant(i64, 0)
    result = allocate_substring(builder, malloc, memcpy, data, zero_offset, final_end, i64)
    builder.ret(result)

    return func


def emit_string_trim(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_trim({i8*, i64, i8} str)`."""
    func_name = "string_trim"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, i32, i64, string_type = get_string_types()

    fn_ty = ir.FunctionType(string_type, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    isspace = declare_isspace_intrinsic(module)
    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    entry_block = func.append_basic_block("entry")
    left_loop_cond_block = func.append_basic_block("left_loop_cond")
    left_loop_body_block = func.append_basic_block("left_loop_body")
    right_loop_cond_block = func.append_basic_block("right_loop_cond")
    right_loop_body_block = func.append_basic_block("right_loop_body")
    after_loops_block = func.append_basic_block("after_loops")

    builder = ir.IRBuilder(entry_block)
    data = builder.extract_value(func.args[0], 0, name="data")
    size = string_size_i64(builder, func.args[0], name="size")

    start_ptr = entry_alloca(builder, i64, name="start_ptr")
    end_ptr = entry_alloca(builder, i64, name="end_ptr")
    builder.store(ir.Constant(i64, 0), start_ptr)
    builder.store(size, end_ptr)
    builder.branch(left_loop_cond_block)

    builder = ir.IRBuilder(left_loop_cond_block)
    start_val = builder.load(start_ptr, name="start")
    end_val_temp = builder.load(end_ptr, name="end_temp")
    is_in_bounds = builder.icmp_signed("<", start_val, end_val_temp, name="is_in_bounds")

    char_ptr = builder.gep(data, [start_val], name="char_ptr")
    char_byte = builder.load(char_ptr, name="char_byte")
    char_extended = builder.zext(char_byte, i32, name="char_extended")
    is_ws = builder.call(isspace, [char_extended], name="is_ws")
    is_ws_bool = builder.icmp_unsigned("!=", is_ws, ir.Constant(i8, 0), name="is_ws_bool")

    should_continue_left = builder.and_(is_in_bounds, is_ws_bool, name="should_continue_left")
    builder.cbranch(should_continue_left, left_loop_body_block, right_loop_cond_block)

    builder = ir.IRBuilder(left_loop_body_block)
    start_val_inc = builder.load(start_ptr, name="start_inc")
    next_start = builder.add(start_val_inc, ir.Constant(i64, 1), name="next_start")
    builder.store(next_start, start_ptr)
    builder.branch(left_loop_cond_block)

    builder = ir.IRBuilder(right_loop_cond_block)
    end_val = builder.load(end_ptr, name="end")
    start_val_check = builder.load(start_ptr, name="start_check")
    is_positive = builder.icmp_signed(">", end_val, start_val_check, name="is_positive")

    char_idx = builder.sub(end_val, ir.Constant(i64, 1), name="char_idx")
    char_ptr_right = builder.gep(data, [char_idx], name="char_ptr_right")
    char_byte_right = builder.load(char_ptr_right, name="char_byte_right")
    char_extended_right = builder.zext(char_byte_right, i32, name="char_extended_right")
    is_ws_right = builder.call(isspace, [char_extended_right], name="is_ws_right")
    is_ws_bool_right = builder.icmp_unsigned("!=", is_ws_right, ir.Constant(i8, 0), name="is_ws_bool_right")

    should_continue_right = builder.and_(is_positive, is_ws_bool_right, name="should_continue_right")
    builder.cbranch(should_continue_right, right_loop_body_block, after_loops_block)

    builder = ir.IRBuilder(right_loop_body_block)
    end_val_dec = builder.load(end_ptr, name="end_dec")
    next_end = builder.sub(end_val_dec, ir.Constant(i64, 1), name="next_end")
    builder.store(next_end, end_ptr)
    builder.branch(right_loop_cond_block)

    builder = ir.IRBuilder(after_loops_block)
    final_start = builder.load(start_ptr, name="final_start")
    final_end = builder.load(end_ptr, name="final_end")
    new_size = builder.sub(final_end, final_start, name="new_size")

    result = allocate_substring(builder, malloc, memcpy, data, final_start, new_size, i64)
    builder.ret(result)

    return func
