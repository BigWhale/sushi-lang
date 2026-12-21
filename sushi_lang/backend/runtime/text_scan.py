"""Shared emitters for the scan of text: the byte search and the UTF-8 character count.

The string methods (`backend/runtime/string_methods.py`) and the iterators `split` and
`lines` call these functions, so each scan has one emitter. Each UTF-8 scan is a function
with internal linkage, emitted in each module that calls it.
Design: docs/design/string-representation.md, "The character count".
"""

import llvmlite.ir as ir

from sushi_lang.backend.functions.signature import call_signature
from sushi_lang.semantics.string_methods import UTF8_BYTE_OFFSET, UTF8_CHAR_RANGE, UTF8_COUNT
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_extern, declare_libc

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

    func = ir.Function(module, call_signature(i64, [i8.as_pointer(), i64]).function_type,
                       name=UTF8_COUNT)
    func.linkage = "internal"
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


def emit_utf8_byte_offset_intrinsic(module: ir.Module) -> ir.Function:
    """Emit `i64 llvm_utf8_byte_offset(i8* data, i64 size, i64 char_index)`; -1 at once below 0."""
    func = module.globals.get(UTF8_BYTE_OFFSET)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i8 = ir.IntType(8)
    i64 = ir.IntType(64)
    ctpop = declare_extern(module, "llvm.ctpop.i64", i64, [i64])

    func = ir.Function(module, call_signature(i64, [i8.as_pointer(), i64, i64]).function_type,
                       name=UTF8_BYTE_OFFSET)
    func.linkage = "internal"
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
    params = [ir.IntType(8).as_pointer(), i64, i64, i64]
    func = ir.Function(module, call_signature(pair, params).function_type,
                       name=UTF8_CHAR_RANGE)
    func.linkage = "internal"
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


def emit_memchr(builder: ir.IRBuilder, data: ir.Value, byte: ir.Value,
                count: ir.Value) -> tuple[ir.Value, ir.Value]:
    """The first `byte` (an i8) in the `count` bytes at `data`: `(no_hit i1, hit)`, and `hit`
    is NULL when there is none. The count is an i64 above 0: an empty array has a NULL
    pointer, which `memchr` does not take."""
    memchr = declare_libc(builder.module, "memchr")
    hit = builder.call(memchr, [data, builder.zext(byte, ir.IntType(32)), count], name="hit")
    return builder.icmp_unsigned("==", hit, ir.Constant(hit.type, None), name="no_hit"), hit


def emit_byte_distance(builder: ir.IRBuilder, start: ir.Value, at: ir.Value,
                       name: str = "") -> ir.Value:
    """The count of bytes from the pointer `start` to the pointer `at`, as an i64."""
    i64 = ir.IntType(64)
    return builder.sub(builder.ptrtoint(at, i64), builder.ptrtoint(start, i64), name=name)


def emit_find_bytes(builder: ir.IRBuilder, hay_data: ir.Value, hay_size: ir.Value,
                    needle_data: ir.Value, needle_size: ir.Value, from_: ir.Value) -> ir.Value:
    """The byte offset of the first match of the needle in the hay at or after `from_`, or -1.

    `memchr` finds the next first byte of the needle, and `memcmp` compares the rest (a
    one-byte needle needs no `memcmp`). An empty needle matches at `from_`. Each size and
    `from_` is an i64, and `from_` is not negative. The builder is at the end of its block,
    and stays at the end of the answer's block.
    """
    i64 = ir.IntType(64)
    module = builder.module
    memcmp = declare_libc(module, "memcmp")
    none = ir.Constant(i64, -1)
    one = ir.Constant(i64, 1)
    last = builder.sub(hay_size, needle_size, name="last_start")
    entry = builder.block
    scan = builder.append_basic_block("find_bytes_scan")
    nonempty = builder.append_basic_block("find_bytes_nonempty")
    first = builder.append_basic_block("find_bytes_first")
    rest = builder.append_basic_block("find_bytes_rest")
    compare = builder.append_basic_block("find_bytes_compare")
    done = builder.append_basic_block("find_bytes_done")
    builder.branch(scan)

    builder.position_at_end(scan)
    pos = builder.phi(i64, name="from")
    pos.add_incoming(from_, entry)
    in_range = builder.icmp_signed("<=", pos, last, name="in_range")
    builder.cbranch(in_range, nonempty, done)

    builder.position_at_end(nonempty)
    is_empty = builder.icmp_signed("==", needle_size, ir.Constant(i64, 0), name="is_empty")
    builder.cbranch(is_empty, done, first)

    builder.position_at_end(first)
    lead = builder.load(needle_data, name="lead")
    span = builder.add(builder.sub(last, pos), one, name="span")
    no_hit, hit = emit_memchr(builder, builder.gep(hay_data, [pos]), lead, span)
    builder.cbranch(no_hit, done, rest)

    builder.position_at_end(rest)
    at = emit_byte_distance(builder, hay_data, hit, name="at")
    after = builder.add(at, one, name="after")
    builder.cbranch(builder.icmp_signed("==", needle_size, one, name="one_byte"), done, compare)

    builder.position_at_end(compare)
    differs = builder.call(memcmp, [builder.gep(hay_data, [after]), builder.gep(needle_data, [one]),
                                    builder.sub(needle_size, one)], name="differs")
    pos.add_incoming(after, compare)
    same = builder.icmp_signed("==", differs, ir.Constant(differs.type, 0), name="same")
    builder.cbranch(same, done, scan)

    builder.position_at_end(done)
    found = builder.phi(i64, name="found")
    found.add_incoming(none, scan)
    found.add_incoming(pos, nonempty)
    found.add_incoming(none, first)
    found.add_incoming(at, rest)
    found.add_incoming(at, compare)
    return found


def emit_last_byte(builder: ir.IRBuilder, data: ir.Value, byte: ir.Value,
                   end: ir.Value) -> ir.Value:
    """The last index below `end` that holds `byte` (an i8), or -1. The "has a zero byte" test
    skips 16 bytes at a time, as two words, then eight, and the last bytes below eight are
    read one at a time. In a word with a hit, the highest zero byte is the last match: this
    needs the exact test, because a borrow in the first test can mark a byte above a zero
    byte. Each load is inside `0..end`. The builder stays at the end of the answer's block."""
    i64 = ir.IntType(64)
    zero, one, eight, sixteen = (ir.Constant(i64, n) for n in (0, 1, 8, 16))
    low, high, rest = (ir.Constant(i64, n * _LOW_BIT_OF_EACH_BYTE) for n in (1, 0x80, 0x7F))
    ctlz = declare_extern(builder.module, "llvm.ctlz.i64", i64, [i64, ir.IntType(1)])
    pattern = builder.mul(builder.zext(byte, i64), low, name="pattern")
    entry = builder.block
    window, pair, which, single, word, hit, tail, read, done = (
        builder.append_basic_block(f"last_byte_{name}")
        for name in ("window", "pair", "which", "single", "word", "hit", "tail", "read", "done"))

    def marked_at(index: ir.Value) -> tuple[ir.Value, ir.Value]:
        """The word at `index` with a zero byte for each hit, and its test: 0 for no hit."""
        marked = builder.xor(load_word(builder, data, index), pattern, name="marked")
        return marked, builder.and_(builder.sub(marked, low), builder.not_(marked))

    def no_hit(test: ir.Value) -> ir.Value:
        return builder.icmp_unsigned("==", builder.and_(test, high), zero, name="no_hit")

    builder.branch(window)

    builder.position_at_end(window)
    left = builder.phi(i64, name="left")
    builder.cbranch(builder.icmp_signed(">=", left, sixteen), pair, single)

    builder.position_at_end(pair)
    middle = builder.sub(left, eight, name="middle")
    below = builder.sub(left, sixteen, name="below")
    upper, upper_test = marked_at(middle)
    lower, lower_test = marked_at(below)
    builder.cbranch(no_hit(builder.or_(upper_test, lower_test)), window, which)

    builder.position_at_end(which)
    in_lower = no_hit(upper_test)
    pair_top = builder.select(in_lower, middle, left, name="pair_top")
    pair_word = builder.select(in_lower, lower, upper, name="pair_word")
    builder.branch(hit)

    builder.position_at_end(single)
    builder.cbranch(builder.icmp_signed(">=", left, eight), word, tail)

    builder.position_at_end(word)
    floor = builder.sub(left, eight, name="floor")
    last_word, last_test = marked_at(floor)
    builder.cbranch(no_hit(last_test), tail, hit)

    builder.position_at_end(hit)
    top = builder.phi(i64, name="top")
    marked = builder.phi(i64, name="hit_word")
    filled = builder.or_(builder.add(builder.and_(marked, rest), rest), marked)
    exact = builder.and_(builder.not_(filled), high, name="exact")
    above = builder.lshr(builder.call(ctlz, [exact, ir.Constant(ir.IntType(1), 1)]),
                         ir.Constant(i64, 3), name="above")
    in_word = builder.sub(builder.sub(top, one), above, name="in_word")
    builder.branch(done)

    builder.position_at_end(tail)
    stop = builder.phi(i64, name="stop")
    at = builder.sub(stop, one, name="at")
    builder.cbranch(builder.icmp_signed(">", stop, zero, name="more"), read, done)

    builder.position_at_end(read)
    found = builder.icmp_unsigned("==", builder.load(builder.gep(data, [at])), byte, name="found")
    builder.cbranch(found, done, tail)

    builder.position_at_end(done)
    last = builder.phi(i64, name="last_byte")
    for phi, incoming in ((left, ((end, entry), (below, pair))),
                          (top, ((pair_top, which), (left, word))),
                          (marked, ((pair_word, which), (last_word, word))),
                          (stop, ((left, single), (floor, word), (at, read))),
                          (last, ((ir.Constant(i64, -1), tail), (in_word, hit), (at, read)))):
        for value, block in incoming:
            phi.add_incoming(value, block)
    return last


def emit_find_last_bytes(builder: ir.IRBuilder, hay_data: ir.Value, hay_size: ir.Value,
                         needle_data: ir.Value, needle_size: ir.Value) -> ir.Value:
    """The twin of `emit_find_bytes` that scans down from the end: the byte offset of the
    last match of a needle that is not empty, or -1. `emit_last_byte` finds each first byte
    of the needle, and `memcmp` compares the rest. The builder stays at the end of the
    answer's block."""
    i64 = ir.IntType(64)
    one = ir.Constant(i64, 1)
    first = builder.load(needle_data, name="first")
    start_end = builder.add(builder.sub(hay_size, needle_size), one, name="start_end")
    entry = builder.block
    scan, compare, done = (builder.append_basic_block(f"find_last_bytes_{name}")
                           for name in ("scan", "compare", "done"))
    builder.branch(scan)

    builder.position_at_end(scan)
    end = builder.phi(i64, name="end")
    end.add_incoming(start_end, entry)
    at = emit_last_byte(builder, hay_data, first, end)
    scanned = builder.block
    builder.cbranch(builder.icmp_signed("<", at, ir.Constant(i64, 0), name="none"), done, compare)

    builder.position_at_end(compare)
    end.add_incoming(at, compare)
    differs = builder.call(declare_libc(builder.module, "memcmp"), [
        builder.gep(hay_data, [builder.add(at, one)]), builder.gep(needle_data, [one]),
        builder.sub(needle_size, one)], name="differs")
    builder.cbranch(builder.icmp_signed("==", differs, ir.Constant(differs.type, 0)), done, scan)

    builder.position_at_end(done)
    found = builder.phi(i64, name="found_last")
    found.add_incoming(at, scanned)
    found.add_incoming(at, compare)
    return found
