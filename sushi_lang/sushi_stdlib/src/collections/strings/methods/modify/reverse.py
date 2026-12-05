"""String Reverse Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import ascii_of, string_size_i64
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_malloc, declare_memcpy
from ...common import build_string_struct, clone_string_to_owned
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc


def emit_string_reverse(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_reverse({i8*, i64, i8} str)`. One pass from the end:
    an ASCII text reverses its bytes; another text copies each character, lead byte and
    continuation bytes, forward."""
    func = module.globals.get("string_reverse")
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i8, _, _, i64, string_type = get_string_types()

    malloc = declare_malloc(module)
    memcpy = declare_memcpy(module)

    func = ir.Function(module, ir.FunctionType(string_type, [string_type]), name="string_reverse")
    func.args[0].name = "str"

    entry_block = func.append_basic_block("entry")
    reverse_block = func.append_basic_block("reverse")
    byte_cond = func.append_basic_block("byte_cond")
    byte_body = func.append_basic_block("byte_body")
    char_cond = func.append_basic_block("char_cond")
    char_scan = func.append_basic_block("char_scan")
    char_back = func.append_basic_block("char_back")
    char_copy = func.append_basic_block("char_copy")
    loop_done = func.append_basic_block("loop_done")
    return_original = func.append_basic_block("return_original")

    one = ir.Constant(i64, 1)
    builder = ir.IRBuilder(entry_block)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    is_ascii = ascii_of(builder, func.args[0])
    builder.cbranch(builder.icmp_signed("<=", str_size, one), return_original, reverse_block)

    builder.position_at_end(reverse_block)
    result_data = emit_checked_malloc(builder, malloc, str_size, name="result_data")
    reverse_end = builder.block
    builder.cbranch(is_ascii, byte_cond, char_cond)

    builder.position_at_end(byte_cond)
    byte_index = builder.phi(i64, name="byte_index")
    byte_index.add_incoming(ir.Constant(i64, 0), reverse_end)
    builder.cbranch(builder.icmp_signed("<", byte_index, str_size), byte_body, loop_done)

    builder.position_at_end(byte_body)
    from_index = builder.sub(builder.sub(str_size, one), byte_index, name="from_index")
    byte = builder.load(builder.gep(str_data, [from_index]), name="byte")
    builder.store(byte, builder.gep(result_data, [byte_index]))
    byte_index.add_incoming(builder.add(byte_index, one), byte_body)
    builder.branch(byte_cond)

    builder.position_at_end(char_cond)
    char_end = builder.phi(i64, name="char_end")
    output_pos = builder.phi(i64, name="output_pos")
    char_end.add_incoming(str_size, reverse_end)
    output_pos.add_incoming(ir.Constant(i64, 0), reverse_end)
    last_byte = builder.sub(char_end, one, name="last_byte")
    builder.cbranch(builder.icmp_signed(">", char_end, ir.Constant(i64, 0)), char_scan, loop_done)

    builder.position_at_end(char_scan)
    char_start = builder.phi(i64, name="char_start")
    char_start.add_incoming(last_byte, char_cond)
    lead = builder.load(builder.gep(str_data, [char_start]), name="lead")
    is_continuation = builder.icmp_unsigned(
        "==", builder.and_(lead, ir.Constant(i8, 0xC0)), ir.Constant(i8, 0x80))
    has_more = builder.icmp_signed(">", char_start, ir.Constant(i64, 0))
    builder.cbranch(builder.and_(is_continuation, has_more), char_back, char_copy)

    builder.position_at_end(char_back)
    char_start.add_incoming(builder.sub(char_start, one), char_back)
    builder.branch(char_scan)

    builder.position_at_end(char_copy)
    char_bytes = builder.sub(char_end, char_start, name="char_bytes")
    src_ptr = builder.gep(str_data, [char_start], name="src_ptr")
    dst_ptr = builder.gep(result_data, [output_pos], name="dst_ptr")
    builder.call(memcpy, [dst_ptr, src_ptr, char_bytes, ir.Constant(ir.IntType(1), 0)])
    char_end.add_incoming(char_start, char_copy)
    output_pos.add_incoming(builder.add(output_pos, char_bytes), char_copy)
    builder.branch(char_cond)

    builder.position_at_end(loop_done)
    builder.ret(build_string_struct(builder, result_data, str_size, owned=1, ascii=is_ascii))

    # Return original: reversal is identity here, but clone so the result is independently
    # owned (aliasing the input's buffer would double-free under string RAII, issue #145).
    builder.position_at_end(return_original)
    builder.ret(clone_string_to_owned(builder, module, func.args[0]))

    return func
