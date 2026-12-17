"""The decimal text of an integer, for each integer type (`i8` .. `u64`).

A hole, `print`, `println`, `to_str()` and the debug output write an integer here and
nowhere else. Each module gets one `linkonce_odr` helper function,
`i64 __sushi_int_text(i64 bits, i1 signed, i8* end)`: it writes the text into the bytes
before `end` and answers the byte count. It writes two digits for each step from a table
of the 100 pairs "00" .. "99", as Go's `strconv` does. A signed value is written as its
unsigned magnitude after the sign, so the minimum of each type is correct.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import llvmlite.ir as ir

from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.string_constants import text_global

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


INT_TEXT_MAX = 20
_SYMBOL = "__sushi_int_text"
_DIGITS_SYMBOL = ".int_text_digits"
_DIGITS = "".join(f"{pair:02d}" for pair in range(100))

_I1 = ir.IntType(1)
_I8 = ir.IntType(8)
_I64 = ir.IntType(64)


def emit_int_text(codegen: 'LLVMCodegen', value: ir.Value, signed: bool, end: ir.Value,
                  builder: ir.IRBuilder | None = None, name: str = "int_text_len") -> ir.Value:
    """Write the decimal text of the integer `value` into the bytes before `end`, at most
    `INT_TEXT_MAX` bytes. Answer the byte count, an i64. The text is ASCII."""
    builder = builder if builder is not None else codegen.builder
    width = value.type.width
    if width < 64:
        value = (builder.sext if signed else builder.zext)(value, _I64, name="int_bits")
    return builder.call(_helper(codegen.module), [value, ir.Constant(_I1, int(signed)), end],
                        name=name)


def emit_int_text_slot(codegen: 'LLVMCodegen', value: ir.Value, signed: bool,
                       spare: int = 0, builder: ir.IRBuilder | None = None,
                       name: str = "int_text_len") -> tuple[ir.Value, ir.Value, ir.Value]:
    """The text of `value` in an entry stack slot with `spare` free bytes after the text:
    the address of the text, its size (an i64) and the address of the first spare byte."""
    builder = builder if builder is not None else codegen.builder
    slot = entry_alloca(builder, ir.ArrayType(_I8, INT_TEXT_MAX + spare), name="int_text")
    zero = ir.Constant(ir.IntType(32), 0)
    end = builder.gep(slot, [zero, ir.Constant(ir.IntType(32), INT_TEXT_MAX)],
                      inbounds=True, name="int_text_end")
    count = emit_int_text(codegen, value, signed, end, builder=builder, name=name)
    data = builder.gep(end, [builder.neg(count)], inbounds=True, name="int_text_data")
    return data, count, end


def _helper(module: ir.Module) -> ir.Function:
    from sushi_lang.backend.functions.signature import call_signature

    existing = module.globals.get(_SYMBOL)
    if isinstance(existing, ir.Function):
        return existing
    i8_ptr = _I8.as_pointer()
    fn = ir.Function(module, call_signature(_I64, [_I64, _I1, i8_ptr]).function_type,
                     name=_SYMBOL)
    fn.linkage = "linkonce_odr"
    fn.attributes.add("nounwind")
    bits, signed, end = fn.args
    digits = text_global(module, _DIGITS_SYMBOL, _DIGITS, nul=False)
    zero32 = ir.Constant(ir.IntType(32), 0)

    entry = fn.append_basic_block("entry")
    head = fn.append_basic_block("head")
    pair = fn.append_basic_block("pair")
    last = fn.append_basic_block("last")
    second = fn.append_basic_block("second")
    sign = fn.append_basic_block("sign")
    minus = fn.append_basic_block("minus")
    done = fn.append_basic_block("done")
    b = ir.IRBuilder(entry)

    def const(value: int) -> ir.Constant:
        return ir.Constant(_I64, value)

    def put(index: ir.Value, written: ir.Value) -> None:
        source = b.gep(digits, [zero32, index], inbounds=True)
        target = b.gep(end, [b.neg(written)], inbounds=True)
        b.store(b.load(source), target)

    negative = b.and_(signed, b.icmp_signed("<", bits, const(0)), name="negative")
    magnitude = b.select(negative, b.sub(const(0), bits), bits, name="magnitude")
    b.branch(head)

    b.position_at_end(head)
    rest = b.phi(_I64, name="rest")
    count = b.phi(_I64, name="count")
    rest.add_incoming(magnitude, entry)
    count.add_incoming(const(0), entry)
    b.cbranch(b.icmp_unsigned(">=", rest, const(100)), pair, last)

    b.position_at_end(pair)
    quotient = b.udiv(rest, const(100), name="quotient")
    index = b.shl(b.sub(rest, b.mul(quotient, const(100))), const(1), name="pair_index")
    put(b.add(index, const(1)), b.add(count, const(1)))
    two = b.add(count, const(2), name="two_more")
    put(index, two)
    rest.add_incoming(quotient, pair)
    count.add_incoming(two, pair)
    b.branch(head)

    b.position_at_end(last)
    index = b.shl(rest, const(1), name="last_index")
    one = b.add(count, const(1), name="one_more")
    put(b.add(index, const(1)), one)
    b.cbranch(b.icmp_unsigned(">=", rest, const(10)), second, sign)

    b.position_at_end(second)
    both = b.add(count, const(2), name="both")
    put(index, both)
    b.branch(sign)

    b.position_at_end(sign)
    digits_count = b.phi(_I64, name="digits_count")
    digits_count.add_incoming(one, last)
    digits_count.add_incoming(both, second)
    b.cbranch(negative, minus, done)

    b.position_at_end(minus)
    with_sign = b.add(digits_count, const(1), name="with_sign")
    b.store(ir.Constant(_I8, ord("-")), b.gep(end, [b.neg(with_sign)], inbounds=True))
    b.branch(done)

    b.position_at_end(done)
    total = b.phi(_I64, name="total")
    total.add_incoming(digits_count, sign)
    total.add_incoming(with_sign, minus)
    b.ret(total)
    return fn
