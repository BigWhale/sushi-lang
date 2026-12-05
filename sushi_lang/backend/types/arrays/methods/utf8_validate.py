"""The one UTF-8 check of bytes: `string.from_bytes` and `ptr.to_string` (through
`emit_checked_text`) and the repair of `backend/string_repair.py` call it.

The helper answers `{i64 valid_up_to, i1 ascii}`. `valid_up_to` is the byte offset where the
first bad sequence starts, or the length when every byte is valid. `ascii` is 1 when every
byte is below 0x80; it is only correct when the bytes are valid.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

import llvmlite.ir as ir
from sushi_lang.backend.constants import INT8_BIT_WIDTH, INT64_BIT_WIDTH
from sushi_lang.backend.generics.result_builder import build_ok_variant, build_payload_variant
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.memory.heap import emit_free
from sushi_lang.backend.string_layout import string_value
from sushi_lang.semantics.typesys import EnumType

if TYPE_CHECKING:
    from sushi_lang.backend.slir.state import FunctionState
    from sushi_lang.semantics.typesys import Type
    from sushi_lang.backend.codegen_llvm import LLVMCodegen

_VALIDATE_FN_NAME = "sushi_utf8_validate"


def is_bad_lead(b: ir.IRBuilder, b0: ir.Value) -> ir.Value:
    """Whether the byte `b0` (0x80 or more) cannot start a sequence: below 0xC2 or above
    0xF4."""
    i8 = ir.IntType(INT8_BIT_WIDTH)
    return b.or_(b.icmp_unsigned("<", b0, ir.Constant(i8, 0xC2)),
                 b.icmp_unsigned(">", b0, ir.Constant(i8, 0xF4)))


def lead_bounds(b: ir.IRBuilder, b0: ir.Value) -> tuple[ir.Value, ir.Value, ir.Value]:
    """For a lead byte `b0` in 0xC2..0xF4: the count of continuation bytes (an i64), and
    the low and the high bound of the second byte (two i8)."""
    i8 = ir.IntType(INT8_BIT_WIDTH)
    i64 = ir.IntType(INT64_BIT_WIDTH)
    need = b.select(
        b.icmp_unsigned("<", b0, ir.Constant(i8, 0xE0)), ir.Constant(i64, 1),
        b.select(b.icmp_unsigned("<", b0, ir.Constant(i8, 0xF0)),
                 ir.Constant(i64, 2), ir.Constant(i64, 3)),
    )
    lo2 = b.select(b.icmp_unsigned("==", b0, ir.Constant(i8, 0xE0)), ir.Constant(i8, 0xA0),
                   b.select(b.icmp_unsigned("==", b0, ir.Constant(i8, 0xF0)),
                            ir.Constant(i8, 0x90), ir.Constant(i8, 0x80)))
    hi2 = b.select(b.icmp_unsigned("==", b0, ir.Constant(i8, 0xED)), ir.Constant(i8, 0x9F),
                   b.select(b.icmp_unsigned("==", b0, ir.Constant(i8, 0xF4)),
                            ir.Constant(i8, 0x8F), ir.Constant(i8, 0xBF)))
    return need, lo2, hi2


def second_byte_fits(b: ir.IRBuilder, c1: ir.Value, lo2: ir.Value,
                     hi2: ir.Value) -> ir.Value:
    """Whether the second byte `c1` is in the bounds of its lead byte."""
    return b.and_(b.icmp_unsigned(">=", c1, lo2), b.icmp_unsigned("<=", c1, hi2))


def is_continuation(b: ir.IRBuilder, byte: ir.Value) -> ir.Value:
    """Whether `byte` is a continuation byte (0x80..0xBF)."""
    i8 = ir.IntType(INT8_BIT_WIDTH)
    return b.icmp_unsigned("==", b.and_(byte, ir.Constant(i8, 0xC0)), ir.Constant(i8, 0x80))


def get_or_emit_utf8_validate(codegen: "LLVMCodegen") -> ir.Function:
    """Get or emit the `{i64, i1} sushi_utf8_validate(i8* data, i64 len)` helper."""
    module = codegen.module
    existing = module.globals.get(_VALIDATE_FN_NAME)
    if isinstance(existing, ir.Function):
        return existing

    i1 = ir.IntType(1)
    i8 = ir.IntType(INT8_BIT_WIDTH)
    i64 = ir.IntType(INT64_BIT_WIDTH)
    i8p = ir.PointerType(i8)

    answer = ir.LiteralStructType([i64, i1])
    fn = ir.Function(module, ir.FunctionType(answer, [i8p, i64]), name=_VALIDATE_FN_NAME)
    fn.linkage = "internal"
    data, length = fn.args
    data.name, length.name = "data", "len"

    b = ir.IRBuilder(fn.append_basic_block("entry"))
    idx = entry_alloca(b, i64, name="i")
    b.store(ir.Constant(i64, 0), idx)
    all_ascii = entry_alloca(b, i1, name="all_ascii")
    b.store(ir.Constant(i1, 1), all_ascii)

    head = fn.append_basic_block("head")
    body = fn.append_basic_block("body")
    ret_true = fn.append_basic_block("ret_true")
    ret_false = fn.append_basic_block("ret_false")
    b.branch(head)

    b.position_at_end(head)
    i_head = b.load(idx)
    b.cbranch(b.icmp_unsigned("<", i_head, length), body, ret_true)

    b.position_at_end(body)
    i_cur = b.load(idx)
    b0 = b.load(b.gep(data, [i_cur]), name="b0")

    ascii_bb = fn.append_basic_block("ascii")
    multi_bb = fn.append_basic_block("multi")
    b.cbranch(b.icmp_unsigned("<", b0, ir.Constant(i8, 0x80)), ascii_bb, multi_bb)

    b.position_at_end(ascii_bb)
    b.store(b.add(i_cur, ir.Constant(i64, 1)), idx)
    b.branch(head)

    b.position_at_end(multi_bb)
    b.store(ir.Constant(i1, 0), all_ascii)
    bad_lead = is_bad_lead(b, b0)
    ok_lead_bb = fn.append_basic_block("ok_lead")
    b.cbranch(bad_lead, ret_false, ok_lead_bb)

    b.position_at_end(ok_lead_bb)
    need, lo2, hi2 = lead_bounds(b, b0)

    room = b.icmp_unsigned("<", b.add(i_cur, need), length)
    room_ok_bb = fn.append_basic_block("room_ok")
    b.cbranch(room, room_ok_bb, ret_false)

    b.position_at_end(room_ok_bb)
    c1 = b.load(b.gep(data, [b.add(i_cur, ir.Constant(i64, 1))]), name="c1")
    c1_ok = second_byte_fits(b, c1, lo2, hi2)
    cont_bb = fn.append_basic_block("cont_loop")
    b.cbranch(c1_ok, cont_bb, ret_false)

    b.position_at_end(cont_bb)
    j = entry_alloca(b, i64, name="j")
    b.store(ir.Constant(i64, 2), j)
    cl_head = fn.append_basic_block("cl_head")
    cl_body = fn.append_basic_block("cl_body")
    cl_next = fn.append_basic_block("cl_next")
    cl_done = fn.append_basic_block("cl_done")
    b.branch(cl_head)

    b.position_at_end(cl_head)
    j_cur = b.load(j)
    b.cbranch(b.icmp_unsigned("<=", j_cur, need), cl_body, cl_done)

    b.position_at_end(cl_body)
    ck = b.load(b.gep(data, [b.add(i_cur, j_cur)]), name="ck")
    b.cbranch(is_continuation(b, ck), cl_next, ret_false)

    b.position_at_end(cl_next)
    b.store(b.add(j_cur, ir.Constant(i64, 1)), j)
    b.branch(cl_head)

    b.position_at_end(cl_done)
    b.store(b.add(i_cur, b.add(need, ir.Constant(i64, 1))), idx)
    b.branch(head)

    b.position_at_end(ret_true)
    valid = b.insert_value(ir.Constant(answer, ir.Undefined), length, 0)
    b.ret(b.insert_value(valid, b.load(all_ascii), 1))
    b.position_at_end(ret_false)
    bad = b.insert_value(ir.Constant(answer, ir.Undefined), b.load(idx), 0)
    b.ret(b.insert_value(bad, ir.Constant(i1, 0), 1))

    return fn


def emit_utf8_check(codegen: "LLVMCodegen", data: ir.Value,
                    length: ir.Value) -> tuple[ir.Value, ir.Value, ir.Value]:
    """The check of `length` bytes at `data`: `(valid, valid_up_to, ascii)`, an i1, an i64
    and an i1."""
    builder = codegen.builder
    answer = builder.call(get_or_emit_utf8_validate(codegen), [data, length], name="utf8")
    valid_up_to = builder.extract_value(answer, 0, name="utf8_valid_up_to")
    valid = builder.icmp_unsigned("==", valid_up_to, length, name="utf8_valid")
    return valid, valid_up_to, builder.extract_value(answer, 1, name="utf8_ascii")


def emit_checked_text(state: "FunctionState", result_type: "Type", data: ir.Value,
                      size: ir.Value) -> ir.Value:
    """The `string | Utf8Error` of the `size` owned bytes at `data`, through the one UTF-8
    check: valid bytes are the buffer of an owned string, with the ASCII bit of the check;
    bad bytes give `Err(Utf8Error.Invalid(offset))`, and the buffer is freed.
    `string.from_bytes` and `ptr.to_string` answer it."""
    codegen = state.codegen
    builder = state.builder
    utf8_error = codegen.enum_table.by_name.get("Utf8Error")
    if not isinstance(result_type, EnumType) or utf8_error is None:
        state.fault(f"a checked string into the type {result_type}")
    valid, valid_up_to, ascii = emit_utf8_check(codegen, data, size)
    text = string_value(builder, data, size, owned=1, ascii=ascii, name="checked_text")
    ok = build_ok_variant(codegen, result_type, text)
    error = build_payload_variant(codegen, utf8_error, "Invalid", valid_up_to)
    err = build_payload_variant(codegen, result_type, "Err", error)
    with builder.if_then(builder.not_(valid)):
        emit_free(builder, codegen, data)
    return builder.select(valid, ok, err, name="checked_text_result")
