"""UTF-8 Byte Offset Intrinsic"""

import llvmlite.ir as ir
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.string_chars import UTF8_BYTE_OFFSET


def emit_utf8_byte_offset_intrinsic(module: ir.Module) -> ir.Function:
    """Emit `i64 llvm_utf8_byte_offset(i8* data, i64 size, i64 char_index)`."""
    func_name = UTF8_BYTE_OFFSET

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8 = ir.IntType(8)
    i8_ptr = i8.as_pointer()
    i64 = ir.IntType(64)
    i1 = ir.IntType(1)

    fn_ty = ir.FunctionType(i64, [i8_ptr, i64, i64])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "data"
    func.args[1].name = "size"
    func.args[2].name = "char_index"

    entry_block = func.append_basic_block("entry")
    loop_header = func.append_basic_block("loop_header")
    loop_body = func.append_basic_block("loop_body")
    found_char = func.append_basic_block("found_char")
    loop_continue = func.append_basic_block("loop_continue")
    loop_exit = func.append_basic_block("loop_exit")

    builder = ir.IRBuilder(entry_block)

    char_count = entry_alloca(builder, i64, name="char_count")
    builder.store(ir.Constant(i64, 0), char_count)
    byte_idx = entry_alloca(builder, i64, name="byte_idx")
    builder.store(ir.Constant(i64, 0), byte_idx)
    builder.branch(loop_header)

    builder.position_at_end(loop_header)
    byte_idx_val = builder.load(byte_idx, name="byte_idx_val")
    cond = builder.icmp_signed("<", byte_idx_val, func.args[1], name="loop_cond")
    builder.cbranch(cond, loop_body, loop_exit)

    builder.position_at_end(loop_body)
    byte_idx_val = builder.load(byte_idx, name="byte_idx_val")

    byte_ptr = builder.gep(func.args[0], [byte_idx_val], name="byte_ptr")
    byte_val = builder.load(byte_ptr, name="byte_val")

    # Check if (byte & 0xC0) != 0x80
    # Continuation bytes: 10xxxxxx (0x80-0xBF)
    # Start/ASCII bytes: 0xxxxxxx, 110xxxxx, 1110xxxx, 11110xxx
    masked = builder.and_(byte_val, ir.Constant(i8, 0xC0), name="masked")
    is_continuation = builder.icmp_unsigned("==", masked, ir.Constant(i8, 0x80), name="is_continuation")
    is_start = builder.xor(is_continuation, ir.Constant(i1, 1), name="is_start")

    char_count_val = builder.load(char_count, name="char_count_val")
    target_reached = builder.icmp_signed("==", char_count_val, func.args[2], name="target_reached")
    found = builder.and_(is_start, target_reached, name="found")

    inc_char_block = func.append_basic_block("inc_char")

    builder.cbranch(found, found_char, inc_char_block)

    builder.position_at_end(inc_char_block)
    char_count_val = builder.load(char_count, name="char_count_val")
    incremented = builder.add(char_count_val, ir.Constant(i64, 1), name="incremented")
    new_count = builder.select(is_start, incremented, char_count_val, name="new_count")
    builder.store(new_count, char_count)
    builder.branch(loop_continue)

    builder.position_at_end(found_char)
    byte_idx_val = builder.load(byte_idx, name="byte_idx_val")
    builder.ret(byte_idx_val)

    builder.position_at_end(loop_continue)
    byte_idx_val = builder.load(byte_idx, name="byte_idx_val")
    next_idx = builder.add(byte_idx_val, ir.Constant(i64, 1), name="next_idx")
    builder.store(next_idx, byte_idx)
    builder.branch(loop_header)

    builder.position_at_end(loop_exit)
    char_count_val = builder.load(char_count, name="char_count_val")
    target_reached = builder.icmp_signed("==", char_count_val, func.args[2], name="target_reached_exit")

    byte_idx_val = builder.load(byte_idx, name="byte_idx_val")
    result = builder.select(target_reached, byte_idx_val, ir.Constant(i64, -1), name="result")
    builder.ret(result)

    return func
