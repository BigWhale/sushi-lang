"""UTF-8 Byte Offset Intrinsics: eight bytes at a time while the target character is not in
the word, then byte by byte (docs/design/string-representation.md, "The character count").
The range continues from the first offset, so it reads the text one time."""

import llvmlite.ir as ir

from sushi_lang.backend.string_chars import UTF8_BYTE_OFFSET, UTF8_CHAR_RANGE
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_extern
from .utf8_count import emit_lead_bits, load_word


def emit_utf8_byte_offset_intrinsic(module: ir.Module) -> ir.Function:
    """Emit `i64 llvm_utf8_byte_offset(i8* data, i64 size, i64 char_index)`; -1 at once below 0."""
    func = module.globals.get(UTF8_BYTE_OFFSET)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i8 = ir.IntType(8)
    i64 = ir.IntType(64)
    ctpop = declare_extern(module, "llvm.ctpop.i64", i64, [i64])

    func = ir.Function(module, ir.FunctionType(i64, [i8.as_pointer(), i64, i64]),
                       name=UTF8_BYTE_OFFSET)
    data, size, target = func.args
    data.name = "data"
    size.name = "size"
    target.name = "char_index"

    entry = func.append_basic_block("entry")
    before_start = func.append_basic_block("before_start")
    word_header = func.append_basic_block("word_header")
    word_load = func.append_basic_block("word_load")
    word_step = func.append_basic_block("word_step")
    byte_header = func.append_basic_block("byte_header")
    byte_body = func.append_basic_block("byte_body")
    found = func.append_basic_block("found")
    byte_step = func.append_basic_block("byte_step")
    done = func.append_basic_block("done")

    builder = ir.IRBuilder(entry)
    zero = ir.Constant(i64, 0)
    builder.cbranch(builder.icmp_signed("<", target, zero), before_start, word_header)

    builder.position_at_end(before_start)
    builder.ret(ir.Constant(i64, -1))

    builder.position_at_end(word_header)
    word_index = builder.phi(i64, name="word_index")
    word_count = builder.phi(i64, name="word_count")
    word_index.add_incoming(zero, entry)
    word_count.add_incoming(zero, entry)
    word_end = builder.add(word_index, ir.Constant(i64, 8), name="word_end")
    builder.cbranch(builder.icmp_signed("<=", word_end, size), word_load, byte_header)

    builder.position_at_end(word_load)
    lead = emit_lead_bits(builder, load_word(builder, data, word_index))
    word_count_next = builder.add(word_count, builder.call(ctpop, [lead]), name="word_count_next")
    builder.cbranch(builder.icmp_signed("<=", word_count_next, target), word_step, byte_header)

    builder.position_at_end(word_step)
    word_index.add_incoming(word_end, word_step)
    word_count.add_incoming(word_count_next, word_step)
    builder.branch(word_header)

    builder.position_at_end(byte_header)
    byte_index = builder.phi(i64, name="byte_index")
    byte_count = builder.phi(i64, name="byte_count")
    for block in (word_header, word_load):
        byte_index.add_incoming(word_index, block)
        byte_count.add_incoming(word_count, block)
    builder.cbranch(builder.icmp_signed("<", byte_index, size), byte_body, done)

    builder.position_at_end(byte_body)
    byte = builder.load(builder.gep(data, [byte_index]), name="byte")
    masked = builder.and_(byte, ir.Constant(i8, 0xC0))
    is_lead = builder.icmp_unsigned("!=", masked, ir.Constant(i8, 0x80), name="is_lead")
    at_target = builder.icmp_signed("==", byte_count, target, name="at_target")
    builder.cbranch(builder.and_(is_lead, at_target), found, byte_step)

    builder.position_at_end(found)
    builder.ret(byte_index)

    builder.position_at_end(byte_step)
    byte_index.add_incoming(builder.add(byte_index, ir.Constant(i64, 1)), byte_step)
    byte_count.add_incoming(builder.add(byte_count, builder.zext(is_lead, i64)), byte_step)
    builder.branch(byte_header)

    builder.position_at_end(done)
    reached = builder.icmp_signed("==", byte_count, target, name="reached")
    builder.ret(builder.select(reached, size, ir.Constant(i64, -1)))

    return func


def emit_utf8_char_range_intrinsic(module: ir.Module) -> ir.Function:
    """Emit `{i64, i64} llvm_utf8_char_range(i8* data, i64 size, i64 start, i64 end)`: the
    byte offsets of the characters `start` and `end`. The second is -1 when
    `0 <= start <= end <= count` is false."""
    func = module.globals.get(UTF8_CHAR_RANGE)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i64 = ir.IntType(64)
    offset = emit_utf8_byte_offset_intrinsic(module)
    pair = ir.LiteralStructType([i64, i64])
    func = ir.Function(module, ir.FunctionType(pair, [ir.IntType(8).as_pointer(), i64, i64,
                                                      i64]), name=UTF8_CHAR_RANGE)
    data, size, start, end = func.args
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    first = builder.call(offset, [data, size, start], name="first")
    missing = builder.icmp_signed("<", first, ir.Constant(i64, 0))
    first = builder.select(missing, size, first, name="from")
    rest = builder.call(offset, [builder.gep(data, [first]), builder.sub(size, first),
                                 builder.sub(end, start)], name="rest")
    missing = builder.or_(missing, builder.icmp_signed("<", rest, ir.Constant(i64, 0)))
    last = builder.select(missing, ir.Constant(i64, -1), builder.add(first, rest), name="last")
    builder.ret(builder.insert_value(builder.insert_value(ir.Constant(pair, ir.Undefined),
                                                          first, 0), last, 1))
    return func
