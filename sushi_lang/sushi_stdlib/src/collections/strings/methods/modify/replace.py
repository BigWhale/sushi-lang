"""String Replace Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import ascii_of, string_size_i64
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_malloc, declare_memcpy
from ...common import build_string_struct, clone_string_to_owned
from sushi_lang.backend.expressions.memory import emit_byte_size_product, emit_byte_size_sum
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc
from sushi_lang.backend.runtime.text_scan import emit_find_bytes
from ..search import emit_string_count


def emit_string_replace(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_replace({i8*, i64, i8} str, {i8*, i64, i8} old, {i8*, i64, i8} new)`."""
    func_name = "string_replace"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, _, i64, string_type = get_string_types()

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    fn_ty = ir.FunctionType(string_type, [string_type, string_type, string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "old"
    func.args[2].name = "new"

    entry_block = func.append_basic_block("entry")
    alloc_result = func.append_basic_block("alloc_result")
    copy_loop = func.append_basic_block("copy_loop")
    copy_match = func.append_basic_block("copy_match")
    copy_done = func.append_basic_block("copy_done")
    return_original = func.append_basic_block("return_original")

    builder = ir.IRBuilder(entry_block)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    old_data = builder.extract_value(func.args[1], 0, name="old_data")
    old_size = string_size_i64(builder, func.args[1], name="old_size")
    new_data = builder.extract_value(func.args[2], 0, name="new_data")
    new_size = string_size_i64(builder, func.args[2], name="new_size")
    count = builder.call(emit_string_count(module), [func.args[0], func.args[1]], name="count")
    has_matches = builder.icmp_signed(">", count, ir.Constant(i64, 0), name="has_matches")
    builder.cbranch(has_matches, alloc_result, return_original)

    builder = ir.IRBuilder(alloc_result)
    old_total = builder.mul(old_size, count, name="old_total")
    new_total = emit_byte_size_product(builder, new_size, count, name="new_total")
    size_without_old = builder.sub(str_size, old_total, name="size_without_old")
    result_size = emit_byte_size_sum(builder, size_without_old, new_total, name="result_size")
    result_data = emit_checked_malloc(builder, malloc, result_size, name="result_data")
    alloc_result_end = builder.block
    builder.branch(copy_loop)

    is_volatile = ir.Constant(ir.IntType(1), 0)

    def copy(dst: ir.Value, src: ir.Value, size: ir.Value) -> None:
        builder.call(memcpy, [builder.gep(result_data, [dst]), src, size, is_volatile])

    builder = ir.IRBuilder(copy_loop)
    src_pos = builder.phi(i64, name="src_pos")
    dst_pos = builder.phi(i64, name="dst_pos")
    src_pos.add_incoming(ir.Constant(i64, 0), alloc_result_end)
    dst_pos.add_incoming(ir.Constant(i64, 0), alloc_result_end)
    at = emit_find_bytes(builder, str_data, str_size, old_data, old_size, src_pos)
    hit = builder.icmp_signed(">=", at, ir.Constant(i64, 0), name="hit")
    builder.cbranch(hit, copy_match, copy_done)

    builder = ir.IRBuilder(copy_match)
    chunk = builder.sub(at, src_pos, name="chunk")
    copy(dst_pos, builder.gep(str_data, [src_pos]), chunk)
    dst_new = builder.add(dst_pos, chunk, name="dst_new")
    copy(dst_new, new_data, new_size)
    src_pos.add_incoming(builder.add(at, old_size, name="src_next"), copy_match)
    dst_pos.add_incoming(builder.add(dst_new, new_size, name="dst_next"), copy_match)
    builder.branch(copy_loop)

    builder = ir.IRBuilder(copy_done)
    copy(dst_pos, builder.gep(str_data, [src_pos]), builder.sub(str_size, src_pos, name="tail"))
    ascii = builder.and_(ascii_of(builder, func.args[0]), ascii_of(builder, func.args[2]),
                         name="ascii")
    result_complete = build_string_struct(builder, result_data, result_size, owned=1, ascii=ascii)
    builder.ret(result_complete)

    # Return original: no matches / empty old string. Clone so the result is independently
    # owned (aliasing the input would double-free under string RAII, issue #145).
    builder = ir.IRBuilder(return_original)
    builder.ret(clone_string_to_owned(builder, module, func.args[0]))

    return func
