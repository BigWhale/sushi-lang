"""Built-in order methods on the numbers: min, max and clamp (the integers and the floats).

Each one is an LLVM intrinsic at the call: `llvm.smin`/`smax` for a signed integer,
`llvm.umin`/`umax` for an unsigned integer, `llvm.minnum`/`maxnum` for a float (a NaN on
one side gives the other value). `clamp(lo, hi)` orders its bounds first, so the bounds
in the wrong order give the same result. A float `clamp` is compares and selects, and a
NaN value or a NaN bound gives NaN. The rules are in docs/stdlib/system/math.md.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.types.primitives.intrinsics import llvm_intrinsic
from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.primitives import (
    MINMAX_METHODS, PRIMITIVE_METHOD_ARITY, PRIMITIVE_METHOD_RETURNS)
from sushi_lang.semantics.type_predicates import is_unsigned_int
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method

_FLOATS = (BuiltinType.F32, BuiltinType.F64)


def _intrinsic_stem(prim_type: BuiltinType, method: str) -> str:
    if prim_type in _FLOATS:
        return f"llvm.{method}num"
    return f"llvm.{'u' if is_unsigned_int(prim_type) else 's'}{method}"


def emit_order(codegen: Any, prim_type: BuiltinType, method: str, a: ir.Value,
               b: ir.Value) -> ir.Value:
    """`a.min(b)` or `a.max(b)` of `prim_type`, as one intrinsic call."""
    intrinsic = llvm_intrinsic(codegen, _intrinsic_stem(prim_type, method), a.type,
                               [a.type, a.type])
    return require_builder(codegen).call(intrinsic, [a, b], name=method)


def _emit_clamp(codegen: Any, prim_type: BuiltinType, x: ir.Value, lo: ir.Value,
                hi: ir.Value) -> ir.Value:
    low = emit_order(codegen, prim_type, "min", lo, hi)
    high = emit_order(codegen, prim_type, "max", lo, hi)
    if prim_type in _FLOATS:
        return _emit_float_clamp(codegen, x, lo, hi, low, high)
    return emit_order(codegen, prim_type, "min",
                      emit_order(codegen, prim_type, "max", x, low), high)


def _emit_float_clamp(codegen: Any, x: ir.Value, lo: ir.Value, hi: ir.Value,
                      low: ir.Value, high: ir.Value) -> ir.Value:
    """An ordered compare is false for a NaN `x`, so `x` stays. A NaN bound gives
    `lo + hi`, which is NaN."""
    builder = require_builder(codegen)
    above = builder.select(builder.fcmp_ordered("<", x, low), low, x, name="clamp_low")
    within = builder.select(builder.fcmp_ordered(">", above, high), high, above,
                            name="clamp_high")
    unordered = builder.fcmp_unordered("uno", lo, hi, name="clamp_nan_bound")
    return builder.select(unordered, builder.fadd(lo, hi), within, name="clamp")


def _emitter(prim_type: BuiltinType, method: str) -> Callable[..., ir.Value]:
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        expected = PRIMITIVE_METHOD_ARITY[method]
        if len(args) != expected:
            raise_internal_error("CE0023", method=method, expected=expected, got=len(args))
        if method == "clamp":
            return _emit_clamp(codegen, prim_type, receiver_value, *args)
        return emit_order(codegen, prim_type, method, receiver_value, *args)

    return emitter


_DESCRIPTIONS = {
    "min": "the smaller of the value and the argument",
    "max": "the larger of the value and the argument",
    "clamp": "the value, limited to the range of the two bounds",
}

for _name in (*MINMAX_METHODS, "clamp"):
    for _prim_type, _returns in PRIMITIVE_METHOD_RETURNS[_name].items():
        register_builtin_method(
            _prim_type,
            BuiltinMethod(
                name=_name,
                return_type=_returns,
                description=f"{_prim_type}: {_DESCRIPTIONS[_name]}",
                llvm_emitter=_emitter(_prim_type, _name),
            ),
        )
