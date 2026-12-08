"""The repair of bytes from outside the program into a valid `string` (Ruling R7 a2).

argv, a C function that answers a `string` and a C global of the type `string` give bytes
that the program did not make. `emit_utf8_repair` is the one place that turns such bytes
into a string: it copies valid bytes as they are, and it replaces each maximal bad
subsequence with one U+FFFD (`EF BF BD`), the rule of Unicode 3.9 "U+FFFD Substitution of
Maximal Subparts" (WHATWG, Rust `String::from_utf8_lossy`). The rule is in
docs/design/string-representation.md, "The valid-UTF-8 rule".
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import llvmlite.ir as ir

from sushi_lang.backend.constants import INT8_BIT_WIDTH, INT64_BIT_WIDTH
from sushi_lang.backend.expressions.memory import emit_byte_size_product, emit_memcpy_bytes
from sushi_lang.backend.functions.signature import call_signature
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.memory.heap import emit_malloc
from sushi_lang.backend.string_layout import string_or_empty, string_value
from sushi_lang.backend.types.arrays.methods.utf8_validate import (
    emit_utf8_check, get_or_emit_utf8_validate, is_bad_lead, is_continuation, lead_bounds,
    second_byte_fits,
)

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen

_REPAIR_FN_NAME = "sushi_utf8_repair"

#: U+FFFD REPLACEMENT CHARACTER in UTF-8.
_REPLACEMENT = (0xEF, 0xBF, 0xBD)


def emit_utf8_repair(codegen: "LLVMCodegen", data: ir.Value, size: ir.Value) -> ir.Value:
    """An owned string of the `size` bytes at `data`, repaired to valid UTF-8.

    One scan with `emit_utf8_check`. Valid bytes are copied, and the ASCII bit comes from
    the scan; no bytes give `empty_string`, with no allocation. Bytes that are not valid go to `sushi_utf8_repair`, and the answer has a
    clear ASCII bit, because it holds at least one U+FFFD. No byte past `size` is read.
    """
    builder = codegen.builder
    valid, valid_up_to, ascii = emit_utf8_check(codegen, data, size)
    valid_block = builder.append_basic_block("utf8_repair_valid")
    bad_block = builder.append_basic_block("utf8_repair_bad")
    merge_block = builder.append_basic_block("utf8_repair_merge")
    builder.cbranch(valid, valid_block, bad_block)

    builder.position_at_end(valid_block)

    def copied(builder: ir.IRBuilder) -> ir.Value:
        copy = emit_malloc(codegen, builder, size)
        emit_memcpy_bytes(codegen, copy, data, size)
        return string_value(builder, copy, size, owned=1, ascii=ascii)

    valid_value = string_or_empty(builder, size, copied)
    valid_end = builder.block
    builder.branch(merge_block)

    builder.position_at_end(bad_block)
    # Each bad byte gives at most three bytes, U+FFFD.
    i64 = ir.IntType(INT64_BIT_WIDTH)
    out = emit_malloc(codegen, builder,
                      emit_byte_size_product(builder, size, ir.Constant(i64, 3),
                                             name="utf8_repair_room"))
    out_size = builder.call(_get_or_emit_repair(codegen), [data, size, valid_up_to, out],
                            name="utf8_repaired_size")
    bad_value = string_value(builder, out, out_size, owned=1, ascii=0)
    bad_end = builder.block
    builder.branch(merge_block)

    builder.position_at_end(merge_block)
    result = builder.phi(valid_value.type, name="utf8_repaired")
    result.add_incoming(valid_value, valid_end)
    result.add_incoming(bad_value, bad_end)
    return result


def _get_or_emit_repair(codegen: "LLVMCodegen") -> ir.Function:
    """Get or emit `i64 sushi_utf8_repair(i8* data, i64 size, i64 bad, i8* out)`.

    `data[0..bad)` is valid and a bad subsequence starts at `bad`. The function writes the
    repaired bytes to `out` (room for `3 * size` bytes) and answers their count. Each step
    writes one U+FFFD for the maximal subpart at `i`, then copies the valid run after it,
    which the validator measures.
    """
    module = codegen.module
    existing = module.globals.get(_REPAIR_FN_NAME)
    if isinstance(existing, ir.Function):
        return existing

    i8 = ir.IntType(INT8_BIT_WIDTH)
    i64 = ir.IntType(INT64_BIT_WIDTH)
    i8p = ir.PointerType(i8)
    validate = get_or_emit_utf8_validate(codegen)
    signature = call_signature(i64, [i8p, i64, i64, i8p])
    fn = ir.Function(module, signature.function_type, name=_REPAIR_FN_NAME)
    fn.linkage = "internal"
    data, size, bad, out = fn.args
    data.name, size.name, bad.name, out.name = "data", "size", "bad", "out"

    saved = codegen.builder
    b = ir.IRBuilder(fn.append_basic_block("entry"))
    codegen.builder = b
    try:
        emit_memcpy_bytes(codegen, out, data, bad)
        at = entry_alloca(b, i64, name="at")
        written = entry_alloca(b, i64, name="written")
        b.store(bad, at)
        b.store(bad, written)
        replace_block = fn.append_basic_block("replace")
        b.branch(replace_block)

        b.position_at_end(replace_block)
        i = b.load(at)
        o = b.load(written)
        for offset, byte in enumerate(_REPLACEMENT):
            b.store(ir.Constant(i8, byte), b.gep(out, [b.add(o, ir.Constant(i64, offset))]))
        b.store(b.add(o, ir.Constant(i64, len(_REPLACEMENT))), written)
        b.store(b.add(i, _maximal_subpart(fn, b, data, size, i)), at)
        run_block = fn.append_basic_block("run_head")
        done_block = fn.append_basic_block("done")
        b.branch(run_block)

        b.position_at_end(run_block)
        i = b.load(at)
        more_block = fn.append_basic_block("run_body")
        b.cbranch(b.icmp_unsigned("<", i, size), more_block, done_block)

        b.position_at_end(more_block)
        rest = b.sub(size, i)
        run = b.extract_value(b.call(validate, [b.gep(data, [i]), rest]), 0, name="run")
        o = b.load(written)
        emit_memcpy_bytes(codegen, b.gep(out, [o]), b.gep(data, [i]), run)
        b.store(b.add(o, run), written)
        b.store(b.add(i, run), at)
        b.cbranch(b.icmp_unsigned("<", run, rest), replace_block, done_block)

        b.position_at_end(done_block)
        b.ret(b.load(written))
    finally:
        codegen.builder = saved
    return fn


def _maximal_subpart(fn: ir.Function, b: ir.IRBuilder, data: ir.Value, size: ir.Value,
                     i: ir.Value) -> ir.Value:
    """The byte count of the maximal subpart of the bad sequence at `i`: 1, 2 or 3.

    A lead byte and the continuation bytes that can still follow it are one subpart. A
    byte that cannot start a sequence, or a lead byte whose second byte is out of its
    bounds, is a subpart alone. A load happens only below `size`.
    """
    i64 = ir.IntType(INT64_BIT_WIDTH)
    one, two, three = (ir.Constant(i64, n) for n in (1, 2, 3))
    start = b.block
    b0 = b.load(b.gep(data, [i]), name="lead")
    lead_block = fn.append_basic_block("subpart_lead")
    second_block = fn.append_basic_block("subpart_second")
    third_block = fn.append_basic_block("subpart_third")
    third_load_block = fn.append_basic_block("subpart_third_load")
    end_block = fn.append_basic_block("subpart_end")
    b.cbranch(is_bad_lead(b, b0), end_block, lead_block)

    b.position_at_end(lead_block)
    need, lo2, hi2 = lead_bounds(b, b0)
    b.cbranch(b.icmp_unsigned("<", b.add(i, one), size), second_block, end_block)

    b.position_at_end(second_block)
    c1 = b.load(b.gep(data, [b.add(i, one)]), name="second")
    b.cbranch(second_byte_fits(b, c1, lo2, hi2), third_block, end_block)

    # A valid two-byte sequence cannot start here, so `need` is 2 or 3. With `need` 2 the
    # subpart is the two bytes; with `need` 3 a continuation third byte joins it.
    b.position_at_end(third_block)
    may_take_third = b.and_(b.icmp_unsigned("==", need, three),
                            b.icmp_unsigned("<", b.add(i, two), size))
    b.cbranch(may_take_third, third_load_block, end_block)

    b.position_at_end(third_load_block)
    c2 = b.load(b.gep(data, [b.add(i, two)]), name="third")
    with_third = b.select(is_continuation(b, c2), three, two)
    b.branch(end_block)

    b.position_at_end(end_block)
    count = b.phi(i64, name="subpart")
    count.add_incoming(one, start)
    count.add_incoming(one, lead_block)
    count.add_incoming(one, second_block)
    count.add_incoming(two, third_block)
    count.add_incoming(with_third, third_load_block)
    return count
