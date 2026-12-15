"""Built-in bit methods on the unsigned integers: reverse_bits, leading_zeros, trailing_zeros;
and swap_bytes on each integer type.

The rule is in docs/language-reference.md, section "Bit Methods". A count of an all-zero
value is the width, so the intrinsics are called with is_zero_poison = false. `swap_bytes`
is `llvm.bswap`; a one-byte value has nothing to swap and is the answer.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.constants import INT32_BIT_WIDTH
from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method


_UNSIGNED = (BuiltinType.U8, BuiltinType.U16, BuiltinType.U32, BuiltinType.U64)
_SIGNED = (BuiltinType.I8, BuiltinType.I16, BuiltinType.I32, BuiltinType.I64)

_ZERO_IS_DEFINED = ir.Constant(ir.IntType(1), 0)


def _count_to_i32(builder: ir.IRBuilder, count: ir.Value, name: str) -> ir.Value:
    """Bring a count in the receiver's width to the i32 of every count."""
    i32 = ir.IntType(INT32_BIT_WIDTH)
    width = count.type.width
    if width < INT32_BIT_WIDTH:
        return builder.zext(count, i32, name=name)
    if width > INT32_BIT_WIDTH:
        return builder.trunc(count, i32, name=name)
    return count


def _reverse(builder: ir.IRBuilder, value: ir.Value) -> ir.Value:
    return builder.bitreverse(value, name="reverse_bits")


def _leading(builder: ir.IRBuilder, value: ir.Value) -> ir.Value:
    count = builder.ctlz(value, _ZERO_IS_DEFINED, name="ctlz")
    return _count_to_i32(builder, count, "leading_zeros")


def _trailing(builder: ir.IRBuilder, value: ir.Value) -> ir.Value:
    count = builder.cttz(value, _ZERO_IS_DEFINED, name="cttz")
    return _count_to_i32(builder, count, "trailing_zeros")


def _swap_bytes(builder: ir.IRBuilder, value: ir.Value) -> ir.Value:
    if value.type.width == 8:
        return value
    return builder.bswap(value, name="swap_bytes")


_EMITTERS: dict[str, Callable[[ir.IRBuilder, ir.Value], ir.Value]] = {
    "swap_bytes": _swap_bytes,
    "reverse_bits": _reverse,
    "leading_zeros": _leading,
    "trailing_zeros": _trailing,
}


def _bit_method_emitter(method: str) -> Callable[..., ir.Value]:
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                receiver_type: ir.Type) -> ir.Value:
        if args:
            raise_internal_error("CE0023", method=method, expected=0, got=len(args))
        return _EMITTERS[method](require_builder(codegen), receiver_value)

    return emitter


for _prim_type in _UNSIGNED:
    for _name, _returns, _what in (
        ("reverse_bits", _prim_type, "the bits in the reverse order"),
        ("leading_zeros", BuiltinType.I32, "the count of zero bits above the highest one bit"),
        ("trailing_zeros", BuiltinType.I32, "the count of zero bits below the lowest one bit"),
    ):
        register_builtin_method(
            _prim_type,
            BuiltinMethod(
                name=_name,
                return_type=_returns,
                description=f"{_prim_type}: {_what}",
                llvm_emitter=_bit_method_emitter(_name),
            ),
        )

for _prim_type in _SIGNED + _UNSIGNED:
    register_builtin_method(
        _prim_type,
        BuiltinMethod(
            name="swap_bytes",
            return_type=_prim_type,
            description=f"{_prim_type}: the bytes in the reverse order",
            llvm_emitter=_bit_method_emitter("swap_bytes"),
        ),
    )
