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
from sushi_lang.backend.types.hash_utils import FNV1A_OFFSET_BASIS, emit_fnv1a_combine
from sushi_lang.backend.memory.allocas import entry_alloca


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
            return _emit_string_hash_fnv1a(codegen, receiver_value)

        elif prim_type == BuiltinType.CHAR:
            # The hash of the UTF-8 bytes, so a char hashes as its one-character string.
            data, count = emit_char_utf8(codegen, receiver_value)
            return _emit_string_hash_fnv1a(codegen, string_value(builder, data, count, owned=0))

        else:
            raise_internal_error("CE0076", type=prim_type)

    return emitter


def _emit_string_hash_fnv1a(codegen: Any, string_value: ir.Value) -> ir.Value:
    """Emit LLVM IR for FNV-1a string hashing algorithm."""
    builder = require_builder(codegen)
    builder = codegen.builder
    u64 = ir.IntType(INT64_BIT_WIDTH)

    string_ptr = builder.extract_value(string_value, 0, name="str_ptr")
    str_len_u64 = string_size_i64(builder, string_value, name="str_len")

    hash_value = entry_alloca(builder, u64, name="hash")
    offset_basis = ir.Constant(u64, FNV1A_OFFSET_BASIS)
    builder.store(offset_basis, hash_value)

    counter = entry_alloca(builder, u64, name="counter")
    zero_u64 = ir.Constant(u64, 0)
    builder.store(zero_u64, counter)

    loop_header = builder.append_basic_block(name="hash_loop_header")
    loop_body = builder.append_basic_block(name="hash_loop_body")
    loop_exit = builder.append_basic_block(name="hash_loop_exit")

    builder.branch(loop_header)

    builder.position_at_end(loop_header)
    current_counter = builder.load(counter)
    cond = builder.icmp_unsigned('<', current_counter, str_len_u64)
    builder.cbranch(cond, loop_body, loop_exit)

    builder.position_at_end(loop_body)

    byte_ptr = builder.gep(string_ptr, [current_counter], inbounds=True)
    byte = builder.load(byte_ptr)
    byte_u64 = builder.zext(byte, u64)

    current_hash = builder.load(hash_value)
    new_hash = emit_fnv1a_combine(codegen, current_hash, byte_u64)
    builder.store(new_hash, hash_value)

    one_u64 = ir.Constant(u64, 1)
    next_counter = builder.add(current_counter, one_u64)
    builder.store(next_counter, counter)

    builder.branch(loop_header)

    builder.position_at_end(loop_exit)
    final_hash = builder.load(hash_value)
    return final_hash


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
