"""Built-in hash extension methods for primitive types."""

from typing import Any, Sequence
from sushi_lang.semantics.typesys import BuiltinType
import llvmlite.ir as ir
from sushi_lang.backend.string_chars import emit_char_utf8
from sushi_lang.backend.string_layout import string_size_i64, string_value
from sushi_lang.backend.constants import INT32_BIT_WIDTH, INT64_BIT_WIDTH
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.backend.utils import require_builder
from sushi_lang.sushi_stdlib.src.common import register_builtin_method, BuiltinMethod
from sushi_lang.backend.types.value_hash import reject_hash_arguments
from sushi_lang.backend.types.hash_utils import (
    STRING_HASH_K0, STRING_HASH_K1, STRING_HASH_SEED)


FXHASH_MULTIPLIER = 0x517cc1b727220a95  # FxHash prime for 64-bit mixing


def _emit_generic_hash(prim_type: BuiltinType) -> Any:
    """Create a hash() emitter function for the given primitive type."""
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
               receiver_type: ir.Type) -> ir.Value:
        """Generic hash() emitter created by factory."""
        reject_hash_arguments(args)

        builder = require_builder(codegen)
        builder = codegen.builder
        u64 = ir.IntType(INT64_BIT_WIDTH)

        if prim_type in [BuiltinType.I8, BuiltinType.I16, BuiltinType.U8, BuiltinType.U16]:
            return builder.zext(receiver_value, u64)

        elif prim_type in [BuiltinType.I32, BuiltinType.I64, BuiltinType.U32, BuiltinType.U64]:
            if receiver_value.type.width < 64:
                value_u64 = builder.zext(receiver_value, u64)
            elif receiver_value.type.width > 64:
                value_u64 = builder.trunc(receiver_value, u64)
            else:
                value_u64 = receiver_value

            multiplier = ir.Constant(u64, FXHASH_MULTIPLIER)
            return builder.mul(value_u64, multiplier)

        elif prim_type in [BuiltinType.F32, BuiltinType.F64]:
            if prim_type == BuiltinType.F32:
                u32 = ir.IntType(INT32_BIT_WIDTH)
                bits_u32 = builder.bitcast(receiver_value, u32)

                zero_f32 = ir.Constant(ir.FloatType(), 0.0)
                is_zero = builder.fcmp_ordered('==', receiver_value, zero_f32)
                zero_bits = ir.Constant(u32, 0)
                normalized_bits = builder.select(is_zero, zero_bits, bits_u32)
                # Every NaN hashes alike: a key equality treats all NaNs as one value.
                is_nan = builder.fcmp_unordered('uno', receiver_value, receiver_value)
                normalized_bits = builder.select(is_nan, ir.Constant(u32, 0x7FC00000),
                                                 normalized_bits)

                bits_u64 = builder.zext(normalized_bits, u64)
            else:  # f64
                bits_u64 = builder.bitcast(receiver_value, u64)

                zero_f64 = ir.Constant(ir.DoubleType(), 0.0)
                is_zero = builder.fcmp_ordered('==', receiver_value, zero_f64)
                zero_bits = ir.Constant(u64, 0)
                bits_u64 = builder.select(is_zero, zero_bits, bits_u64)
                is_nan = builder.fcmp_unordered('uno', receiver_value, receiver_value)
                bits_u64 = builder.select(is_nan, ir.Constant(u64, 0x7FF8000000000000),
                                          bits_u64)

            multiplier = ir.Constant(u64, FXHASH_MULTIPLIER)
            return builder.mul(bits_u64, multiplier)

        elif prim_type == BuiltinType.BOOL:
            return builder.zext(receiver_value, u64)

        elif prim_type == BuiltinType.STRING:
            return _emit_string_hash(codegen, receiver_value)

        elif prim_type == BuiltinType.CHAR:
            # The hash of the UTF-8 bytes, so a char hashes as its one-character string.
            data, count = emit_char_utf8(codegen, receiver_value)
            return _emit_string_hash(codegen, string_value(builder, data, count, owned=0))

        else:
            raise_internal_error("CE0076", type=prim_type)

    return emitter


_STRING_HASH_FN_NAME = "__sushi_string_hash"


def _emit_string_hash(codegen: Any, value: ir.Value) -> ir.Value:
    """The hash of a string value: a call of the one string hash function of the module."""
    builder = require_builder(codegen)
    data = builder.extract_value(value, 0, name="str_ptr")
    size = string_size_i64(builder, value, name="str_len")
    return builder.call(_get_or_emit_string_hash(codegen), [data, size], name="str_hash")


def _get_or_emit_string_hash(codegen: Any) -> ir.Function:
    """Get or emit `i64 __sushi_string_hash(i8* data, i64 size)`.

    The shape is wyhash with the seed 0 and one lane. The loads are little-endian and have
    the alignment 1. No load reads a byte before `data` or at `data + size` or after it:
    0 bytes read nothing; 1-3 bytes read the first, the middle and the last byte; 4-16 bytes
    read four 4-byte words that can overlap; more than 16 bytes read 16 bytes for each step,
    and the last 16 bytes of the string, which can overlap the last step.
    """
    from sushi_lang.backend.functions.signature import call_signature
    module = codegen.module
    existing = module.globals.get(_STRING_HASH_FN_NAME)
    if isinstance(existing, ir.Function):
        return existing

    i8 = ir.IntType(8)
    u64 = ir.IntType(INT64_BIT_WIDTH)
    fn = ir.Function(module, call_signature(u64, [i8.as_pointer(), u64]).function_type,
                     name=_STRING_HASH_FN_NAME)
    fn.linkage = "internal"
    fn.attributes.add("nounwind")
    data, size = fn.args
    data.name, size.name = "data", "size"
    saved = codegen.builder
    try:
        _emit_string_hash_body(codegen, fn)
    finally:
        codegen.builder = saved
    return fn


def _emit_string_hash_body(codegen: Any, fn: ir.Function) -> None:
    """The body of the string hash function; `codegen.builder` is its builder meanwhile."""
    from sushi_lang.backend.expressions.casts import cast_int_to_int
    i32 = ir.IntType(32)
    u64 = ir.IntType(INT64_BIT_WIDTH)
    data, size = fn.args

    def k(value: int) -> ir.Constant:
        return ir.Constant(u64, value)

    entry = fn.append_basic_block("entry")
    short = fn.append_basic_block("short")
    words = fn.append_basic_block("words")
    tiny = fn.append_basic_block("tiny")
    some_bytes = fn.append_basic_block("some_bytes")
    long_loop = fn.append_basic_block("long_loop")
    long_step = fn.append_basic_block("long_step")
    long_tail = fn.append_basic_block("long_tail")
    finish = fn.append_basic_block("finish")
    b = codegen.builder = ir.IRBuilder(entry)

    def load(offset: ir.Value, width: ir.IntType) -> ir.Value:
        at = b.bitcast(b.gep(data, [offset], inbounds=True), width.as_pointer())
        word = b.load(at, align=1)
        return word if width == u64 else b.zext(word, u64)

    def byte(offset: ir.Value) -> ir.Value:
        return b.zext(b.load(b.gep(data, [offset], inbounds=True)), u64)

    def mum(x: ir.Value, y: ir.Value) -> tuple[ir.Value, ir.Value]:
        i128 = ir.IntType(128)
        product = b.mul(b.zext(x, i128), b.zext(y, i128))
        high = b.lshr(product, ir.Constant(i128, 64))
        return cast_int_to_int(codegen, product, u64), cast_int_to_int(codegen, high, u64)

    def mix(x: ir.Value, y: ir.Value) -> ir.Value:
        low, high = mum(x, y)
        return b.xor(low, high)

    seed0 = k(STRING_HASH_SEED)
    zero = k(0)
    b.cbranch(b.icmp_unsigned("<=", size, k(16)), short, long_loop)

    b.position_at_end(short)
    b.cbranch(b.icmp_unsigned(">=", size, k(4)), words, tiny)

    b.position_at_end(words)
    step = b.shl(b.lshr(size, k(3)), k(2))
    last = b.sub(size, k(4))
    words_a = b.or_(b.shl(load(zero, i32), k(32)), load(step, i32))
    words_b = b.or_(b.shl(load(last, i32), k(32)), load(b.sub(last, step), i32))
    b.branch(finish)

    b.position_at_end(tiny)
    b.cbranch(b.icmp_unsigned("==", size, zero), finish, some_bytes)

    b.position_at_end(some_bytes)
    bytes_a = b.or_(b.or_(b.shl(byte(zero), k(16)), b.shl(byte(b.lshr(size, k(1))), k(8))),
                    byte(b.sub(size, k(1))))
    b.branch(finish)

    b.position_at_end(long_loop)
    offset = b.phi(u64, name="offset")
    remaining = b.phi(u64, name="remaining")
    seed = b.phi(u64, name="seed")
    offset.add_incoming(zero, entry)
    remaining.add_incoming(size, entry)
    seed.add_incoming(seed0, entry)
    b.cbranch(b.icmp_unsigned(">", remaining, k(16)), long_step, long_tail)

    b.position_at_end(long_step)
    next_seed = mix(b.xor(load(offset, u64), k(STRING_HASH_K1)),
                    b.xor(load(b.add(offset, k(8)), u64), seed))
    offset.add_incoming(b.add(offset, k(16)), long_step)
    remaining.add_incoming(b.sub(remaining, k(16)), long_step)
    seed.add_incoming(next_seed, long_step)
    b.branch(long_loop)

    b.position_at_end(long_tail)
    end = b.add(offset, remaining)
    tail_a = load(b.sub(end, k(16)), u64)
    tail_b = load(b.sub(end, k(8)), u64)
    b.branch(finish)

    b.position_at_end(finish)
    a = b.phi(u64, name="a")
    c = b.phi(u64, name="b")
    s = b.phi(u64, name="s")
    for block, a_in, b_in, s_in in ((words, words_a, words_b, seed0),
                                    (tiny, zero, zero, seed0),
                                    (some_bytes, bytes_a, zero, seed0),
                                    (long_tail, tail_a, tail_b, seed)):
        a.add_incoming(a_in, block)
        c.add_incoming(b_in, block)
        s.add_incoming(s_in, block)
    low, high = mum(b.xor(a, k(STRING_HASH_K1)), b.xor(c, s))
    b.ret(mix(b.xor(b.xor(low, k(STRING_HASH_K0)), size), b.xor(high, k(STRING_HASH_K1))))


primitive_types = [
    BuiltinType.I8, BuiltinType.I16, BuiltinType.I32, BuiltinType.I64,
    BuiltinType.U8, BuiltinType.U16, BuiltinType.U32, BuiltinType.U64,
    BuiltinType.F32, BuiltinType.F64, BuiltinType.BOOL, BuiltinType.CHAR, BuiltinType.STRING
]

hash_emitters = {prim_type: _emit_generic_hash(prim_type) for prim_type in primitive_types}

for prim_type in primitive_types:
    register_builtin_method(
        prim_type,
        BuiltinMethod(
            name="hash",
            return_type=BuiltinType.U64,
            description=f"Compute hash value for {prim_type}",
            llvm_emitter=hash_emitters[prim_type],
        )
    )
