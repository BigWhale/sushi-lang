"""UTF-8 Character Count Intrinsic

The count of the bytes that are not continuation bytes (`10xxxxxx`), eight bytes at a time
(docs/design/string-representation.md, "The character count").
"""

import llvmlite.ir as ir

from sushi_lang.backend.string_chars import UTF8_COUNT
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_extern

_WORD_BYTES = 8
_LOW_BIT_OF_EACH_BYTE = 0x0101010101010101


def emit_lead_bits(builder: ir.IRBuilder, word: ir.Value) -> ir.Value:
    """The low bit of each byte of `word` is 1 when that byte is not a continuation byte."""
    i64 = ir.IntType(64)
    not_high = builder.lshr(builder.not_(word), ir.Constant(i64, 7))
    lead_bit = builder.lshr(word, ir.Constant(i64, 6))
    return builder.and_(builder.or_(not_high, lead_bit),
                        ir.Constant(i64, _LOW_BIT_OF_EACH_BYTE), name="lead")


def load_word(builder: ir.IRBuilder, data: ir.Value, index: ir.Value) -> ir.Value:
    """The 8 bytes at `data + index`, as one unaligned `i64`."""
    word_ptr = builder.bitcast(builder.gep(data, [index]), ir.IntType(64).as_pointer())
    return builder.load(word_ptr, name="word", align=1)


def emit_utf8_count_intrinsic(module: ir.Module) -> ir.Function:
    """Emit `i64 llvm_utf8_count(i8* data, i64 size)`."""
    func = module.globals.get(UTF8_COUNT)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i8 = ir.IntType(8)
    i64 = ir.IntType(64)
    ctpop = declare_extern(module, "llvm.ctpop.i64", i64, [i64])

    func = ir.Function(module, ir.FunctionType(i64, [i8.as_pointer(), i64]), name=UTF8_COUNT)
    data, size = func.args
    data.name = "data"
    size.name = "size"

    entry = func.append_basic_block("entry")
    word_header = func.append_basic_block("word_header")
    word_body = func.append_basic_block("word_body")
    tail_header = func.append_basic_block("tail_header")
    tail_body = func.append_basic_block("tail_body")
    done = func.append_basic_block("done")

    builder = ir.IRBuilder(entry)
    zero = ir.Constant(i64, 0)
    words_end = builder.and_(size, ir.Constant(i64, ~(_WORD_BYTES - 1)), name="words_end")
    builder.branch(word_header)

    builder.position_at_end(word_header)
    word_index = builder.phi(i64, name="word_index")
    word_count = builder.phi(i64, name="word_count")
    word_index.add_incoming(zero, entry)
    word_count.add_incoming(zero, entry)
    builder.cbranch(builder.icmp_signed("<", word_index, words_end), word_body, tail_header)

    builder.position_at_end(word_body)
    lead = emit_lead_bits(builder, load_word(builder, data, word_index))
    word_count_next = builder.add(word_count, builder.call(ctpop, [lead]))
    word_index_next = builder.add(word_index, ir.Constant(i64, _WORD_BYTES))
    word_index.add_incoming(word_index_next, word_body)
    word_count.add_incoming(word_count_next, word_body)
    builder.branch(word_header)

    builder.position_at_end(tail_header)
    tail_index = builder.phi(i64, name="tail_index")
    tail_count = builder.phi(i64, name="tail_count")
    tail_index.add_incoming(word_index, word_header)
    tail_count.add_incoming(word_count, word_header)
    builder.cbranch(builder.icmp_signed("<", tail_index, size), tail_body, done)

    builder.position_at_end(tail_body)
    byte = builder.load(builder.gep(data, [tail_index]), name="byte")
    masked = builder.and_(byte, ir.Constant(i8, 0xC0))
    is_lead = builder.icmp_unsigned("!=", masked, ir.Constant(i8, 0x80), name="is_lead")
    tail_count_next = builder.add(tail_count, builder.zext(is_lead, i64))
    tail_index_next = builder.add(tail_index, ir.Constant(i64, 1))
    tail_index.add_incoming(tail_index_next, tail_body)
    tail_count.add_incoming(tail_count_next, tail_body)
    builder.branch(tail_header)

    builder.position_at_end(done)
    builder.ret(tail_count)

    return func
