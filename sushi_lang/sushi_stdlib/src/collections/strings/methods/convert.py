"""Conversion Operations for Strings"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import STRING_BYTES, ascii_of, string_size_i64
from ..common import allocate_substring, build_string_struct, declare_malloc, declare_memcpy
from .search import emit_find_bytes, emit_string_count
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types, get_dynamic_array_type
from sushi_lang.backend.gep_utils import extract_len, insert_cap, insert_len
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.expressions.memory import emit_byte_size_product, emit_byte_size_sum
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc


def emit_string_to_bytes(module: ir.Module) -> ir.Function:
    """Emit `{i64 len, i64 cap, u8* data} string_to_bytes({i8*, i64, i8} str)`."""
    func_name = "string_to_bytes"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _, i64, string_type = get_string_types()
    dyn_array_type = get_dynamic_array_type(i8)

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(dyn_array_type, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    entry_block = func.append_basic_block("entry")
    builder = ir.IRBuilder(entry_block)

    data = builder.extract_value(func.args[0], 0, name="data")
    size = string_size_i64(builder, func.args[0], name="size")

    byte_data = emit_checked_malloc(builder, malloc, size, name="byte_data")

    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [byte_data, data, size, is_volatile])

    undef_struct = ir.Constant(dyn_array_type, ir.Undefined)
    struct_with_len = insert_len(None, undef_struct, size, builder=builder)
    struct_with_cap = insert_cap(None, struct_with_len, size, builder=builder)
    struct_complete = builder.insert_value(struct_with_cap, byte_data, 2, name="result")

    builder.ret(struct_complete)

    return func


def emit_string_split(module: ir.Module) -> ir.Function:
    """Emit `{i64 len, i64 cap, {i8*, i64, i8}* data} string_split({i8*, i64, i8} str, {i8*, i64, i8} delim)`.
    """
    func_name = "string_split"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    _i8, _i8_ptr, _, i64, string_type = get_string_types()
    string_ptr = string_type.as_pointer()
    dyn_array_type = get_dynamic_array_type(string_type)

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(dyn_array_type, [string_type, string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "delim"

    entry_block = func.append_basic_block("entry")
    empty_delim_block = func.append_basic_block("empty_delim")
    normal_split_block = func.append_basic_block("normal_split")
    split_loop_block = func.append_basic_block("split_loop")
    split_match_block = func.append_basic_block("split_match")
    split_done_block = func.append_basic_block("split_done")
    return_block = func.append_basic_block("return")

    builder = ir.IRBuilder(entry_block)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    delim_data = builder.extract_value(func.args[1], 0, name="delim_data")
    delim_size = string_size_i64(builder, func.args[1], name="delim_size")

    delim_is_empty = builder.icmp_signed("==", delim_size, ir.Constant(i64, 0), name="delim_is_empty")
    builder.cbranch(delim_is_empty, empty_delim_block, normal_split_block)

    builder.position_at_end(empty_delim_block)
    one_elem = ir.Constant(i64, 1)
    array_data_empty = emit_checked_malloc(builder, malloc, ir.Constant(i64, STRING_BYTES), name="array_data_empty")
    array_data_empty_typed = builder.bitcast(array_data_empty, string_ptr, name="array_data_empty_typed")
    builder.store(func.args[0], array_data_empty_typed)

    undef_empty = ir.Constant(dyn_array_type, ir.Undefined)
    struct_empty_len = insert_len(None, undef_empty, one_elem, builder=builder)
    struct_empty_cap = insert_cap(None, struct_empty_len, one_elem, builder=builder)
    result_empty = builder.insert_value(struct_empty_cap, array_data_empty_typed, 2, name="result_empty")
    empty_delim_end = builder.block
    builder.branch(return_block)

    builder.position_at_end(normal_split_block)
    count = builder.call(emit_string_count(module), [func.args[0], func.args[1]], name="count")
    num_strings = builder.add(count, ir.Constant(i64, 1), name="num_strings")
    array_bytes = builder.mul(num_strings, ir.Constant(i64, STRING_BYTES), name="array_bytes")
    array_data_raw = emit_checked_malloc(builder, malloc, array_bytes, name="array_data_raw")
    array_data = builder.bitcast(array_data_raw, string_ptr, name="array_data")
    ascii = ascii_of(builder, func.args[0])
    normal_split_end = builder.block
    builder.branch(split_loop_block)

    def store_piece(index: ir.Value, start: ir.Value, end: ir.Value) -> None:
        piece = allocate_substring(builder, malloc, memcpy, str_data, start,
                                   builder.sub(end, start, name="piece_size"), i64, ascii)
        builder.store(piece, builder.gep(array_data, [index], name="piece_ptr"))

    builder.position_at_end(split_loop_block)
    start = builder.phi(i64, name="start")
    index = builder.phi(i64, name="index")
    start.add_incoming(ir.Constant(i64, 0), normal_split_end)
    index.add_incoming(ir.Constant(i64, 0), normal_split_end)
    at = emit_find_bytes(builder, str_data, str_size, delim_data, delim_size, start)
    hit = builder.icmp_signed(">=", at, ir.Constant(i64, 0), name="hit")
    builder.cbranch(hit, split_match_block, split_done_block)

    builder.position_at_end(split_match_block)
    store_piece(index, start, at)
    start.add_incoming(builder.add(at, delim_size, name="after"), builder.block)
    index.add_incoming(builder.add(index, ir.Constant(i64, 1), name="next_index"), builder.block)
    builder.branch(split_loop_block)

    builder.position_at_end(split_done_block)
    store_piece(index, start, str_size)

    undef_result = ir.Constant(dyn_array_type, ir.Undefined)
    result_with_len = insert_len(None, undef_result, num_strings, builder=builder)
    result_with_cap = insert_cap(None, result_with_len, num_strings, builder=builder)
    result_normal = builder.insert_value(result_with_cap, array_data, 2, name="result_normal")
    split_done_end = builder.block
    builder.branch(return_block)

    builder.position_at_end(return_block)
    result_phi = builder.phi(dyn_array_type, name="result")
    result_phi.add_incoming(result_empty, empty_delim_end)
    result_phi.add_incoming(result_normal, split_done_end)
    builder.ret(result_phi)

    return func


def emit_string_join(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_join({i8*, i64, i8} sep, {i64, i64, {i8*, i64, i8}*} parts)`."""
    func_name = "string_join"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _, i64, string_type = get_string_types()
    dyn_array_type = get_dynamic_array_type(string_type)

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(string_type, [string_type, dyn_array_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "sep"
    func.args[1].name = "parts"

    entry_block = func.append_basic_block("entry")
    empty_array_block = func.append_basic_block("empty_array")
    single_elem_block = func.append_basic_block("single_elem")
    calc_size_block = func.append_basic_block("calc_size")
    size_loop_block = func.append_basic_block("size_loop")
    size_done_block = func.append_basic_block("size_done")
    alloc_block = func.append_basic_block("alloc")
    copy_loop_block = func.append_basic_block("copy_loop")
    copy_part_block = func.append_basic_block("copy_part")
    copy_sep_block = func.append_basic_block("copy_sep")
    copy_continue_block = func.append_basic_block("copy_continue")
    copy_done_block = func.append_basic_block("copy_done")
    return_block = func.append_basic_block("return")

    builder = ir.IRBuilder(entry_block)
    sep_data = builder.extract_value(func.args[0], 0, name="sep_data")
    sep_size = string_size_i64(builder, func.args[0], name="sep_size")
    arr_len = extract_len(None, func.args[1], name="arr_len", builder=builder)
    arr_data = builder.extract_value(func.args[1], 2, name="arr_data")

    is_empty = builder.icmp_signed("==", arr_len, ir.Constant(i64, 0), name="is_empty")
    builder.cbranch(is_empty, empty_array_block, calc_size_block)

    builder.position_at_end(empty_array_block)
    empty_string = build_string_struct(builder, ir.Constant(i8_ptr, None), ir.Constant(i64, 0), owned=0,
                                       ascii=1)
    builder.branch(return_block)

    builder.position_at_end(calc_size_block)
    is_single = builder.icmp_signed("==", arr_len, ir.Constant(i64, 1), name="is_single")
    builder.cbranch(is_single, single_elem_block, size_loop_block)

    builder.position_at_end(single_elem_block)
    single_elem_ptr = builder.gep(arr_data, [ir.Constant(i64, 0)], name="single_elem_ptr")
    single_elem = builder.load(single_elem_ptr, name="single_elem")
    single_data = builder.extract_value(single_elem, 0, name="single_data")
    single_size = string_size_i64(builder, single_elem, name="single_size")
    single_copy = emit_checked_malloc(builder, malloc, single_size, name="single_copy")
    is_volatile = ir.Constant(ir.IntType(1), 0)
    builder.call(memcpy, [single_copy, single_data, single_size, is_volatile])
    single_result = build_string_struct(builder, single_copy, single_size, owned=1,
                                        ascii=ascii_of(builder, single_elem))
    single_elem_end = builder.block
    builder.branch(return_block)

    builder.position_at_end(size_loop_block)
    idx_ptr = entry_alloca(builder, i64, name="idx_ptr")
    builder.store(ir.Constant(i64, 0), idx_ptr)
    total_size_ptr = entry_alloca(builder, i64, name="total_size_ptr")
    builder.store(ir.Constant(i64, 0), total_size_ptr)
    ascii_ptr = entry_alloca(builder, ir.IntType(1), name="ascii_ptr")
    builder.store(ascii_of(builder, func.args[0]), ascii_ptr)

    size_loop_cond = func.append_basic_block("size_loop_cond")
    size_loop_body = func.append_basic_block("size_loop_body")

    builder.branch(size_loop_cond)

    builder.position_at_end(size_loop_cond)
    idx = builder.load(idx_ptr, name="idx")
    loop_continue = builder.icmp_signed("<", idx, arr_len, name="loop_continue")
    builder.cbranch(loop_continue, size_loop_body, size_done_block)

    builder.position_at_end(size_loop_body)
    elem_ptr = builder.gep(arr_data, [idx], name="elem_ptr")
    elem = builder.load(elem_ptr, name="elem")
    elem_size = string_size_i64(builder, elem, name="elem_size")
    total_size = builder.load(total_size_ptr, name="total_size")
    new_total = emit_byte_size_sum(builder, total_size, elem_size, name="new_total")
    builder.store(new_total, total_size_ptr)
    builder.store(builder.and_(builder.load(ascii_ptr), ascii_of(builder, elem)), ascii_ptr)
    next_idx = builder.add(idx, ir.Constant(i64, 1), name="next_idx")
    builder.store(next_idx, idx_ptr)
    builder.branch(size_loop_cond)

    builder.position_at_end(size_done_block)
    parts_total_size = builder.load(total_size_ptr, name="parts_total_size")
    num_separators = builder.sub(arr_len, ir.Constant(i64, 1), name="num_separators")
    sep_total_size = emit_byte_size_product(builder, num_separators, sep_size,
                                            name="sep_total_size")
    final_size = emit_byte_size_sum(builder, parts_total_size, sep_total_size, name="final_size")
    builder.branch(alloc_block)

    builder.position_at_end(alloc_block)
    result_data = emit_checked_malloc(builder, malloc, final_size, name="result_data")

    builder.store(ir.Constant(i64, 0), idx_ptr)

    offset_ptr = entry_alloca(builder, i64, name="offset_ptr")
    builder.store(ir.Constant(i64, 0), offset_ptr)
    builder.branch(copy_loop_block)

    builder.position_at_end(copy_loop_block)
    copy_idx = builder.load(idx_ptr, name="copy_idx")
    copy_continue = builder.icmp_signed("<", copy_idx, arr_len, name="copy_continue")
    builder.cbranch(copy_continue, copy_part_block, copy_done_block)

    builder.position_at_end(copy_part_block)
    part_ptr = builder.gep(arr_data, [copy_idx], name="part_ptr")
    part = builder.load(part_ptr, name="part")
    part_data = builder.extract_value(part, 0, name="part_data")
    part_size = string_size_i64(builder, part, name="part_size")

    offset = builder.load(offset_ptr, name="offset")
    dest_ptr = builder.gep(result_data, [offset], name="dest_ptr")
    builder.call(memcpy, [dest_ptr, part_data, part_size, is_volatile])
    new_offset = builder.add(offset, part_size, name="new_offset")
    builder.store(new_offset, offset_ptr)

    is_last = builder.icmp_signed("==", copy_idx, num_separators, name="is_last")
    builder.cbranch(is_last, copy_continue_block, copy_sep_block)

    builder.position_at_end(copy_sep_block)
    sep_offset = builder.load(offset_ptr, name="sep_offset")
    sep_dest_ptr = builder.gep(result_data, [sep_offset], name="sep_dest_ptr")
    builder.call(memcpy, [sep_dest_ptr, sep_data, sep_size, is_volatile])
    sep_new_offset = builder.add(sep_offset, sep_size, name="sep_new_offset")
    builder.store(sep_new_offset, offset_ptr)
    builder.branch(copy_continue_block)

    builder.position_at_end(copy_continue_block)
    copy_next_idx = builder.add(copy_idx, ir.Constant(i64, 1), name="copy_next_idx")
    builder.store(copy_next_idx, idx_ptr)
    builder.branch(copy_loop_block)

    builder.position_at_end(copy_done_block)
    join_result = build_string_struct(builder, result_data, final_size, owned=1,
                                      ascii=builder.load(ascii_ptr, name="ascii"))
    builder.branch(return_block)

    builder.position_at_end(return_block)
    result_phi = builder.phi(string_type, name="result")
    result_phi.add_incoming(empty_string, empty_array_block)
    result_phi.add_incoming(single_result, single_elem_end)
    result_phi.add_incoming(join_result, copy_done_block)
    builder.ret(result_phi)

    return func
