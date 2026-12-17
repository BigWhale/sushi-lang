"""Built-in saturating methods on the integers: saturating_add, saturating_sub,
saturating_mul, and on the signed integers saturating_neg and saturating_abs.

Each one is one LLVM intrinsic at the call: `llvm.{s,u}add.sat`, `llvm.{s,u}sub.sat`, and
`llvm.{s,u}mul.fix.sat` with the scale 0. `saturating_neg` is `llvm.ssub.sat` of 0 and the
value, and `saturating_abs` selects it for a negative value. A result out of the range of
the type gives the nearest bound, in each overflow mode. The rule is in
docs/stdlib/system/math.md.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.constants import INT32_BIT_WIDTH
from sushi_lang.backend.types.primitives.intrinsics import llvm_intrinsic
from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.primitives import (
    PRIMITIVE_METHOD_RETURNS, SATURATING_METHODS, SATURATING_SIGNED_METHODS)
from sushi_lang.semantics.type_predicates import is_unsigned_int
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method

_SCALE = ir.Constant(ir.IntType(INT32_BIT_WIDTH), 0)


def _emitter(prim_type: BuiltinType, method: str) -> Callable[..., ir.Value]:
    sign = "u" if is_unsigned_int(prim_type) else "s"
    operation = method.removeprefix("saturating_")

    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        if len(args) != 1:
            raise_internal_error("CE0023", method=method, expected=1, got=len(args))
        ty = receiver_value.type
        operands = [receiver_value, args[0]]
        if operation == "mul":
            stem, params = f"llvm.{sign}mul.fix.sat", [ty, ty, _SCALE.type]
            operands.append(_SCALE)
        else:
            stem, params = f"llvm.{sign}{operation}.sat", [ty, ty]
        intrinsic = llvm_intrinsic(codegen, stem, ty, params)
        return require_builder(codegen).call(intrinsic, operands, name=method)

    return emitter


def _signed_emitter(method: str) -> Callable[..., ir.Value]:
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        if args:
            raise_internal_error("CE0023", method=method, expected=0, got=len(args))
        ty = receiver_value.type
        zero = ir.Constant(ty, 0)
        builder = require_builder(codegen)
        intrinsic = llvm_intrinsic(codegen, "llvm.ssub.sat", ty, [ty, ty])
        negated = builder.call(intrinsic, [zero, receiver_value], name="saturating_neg")
        if method == "saturating_neg":
            return negated
        negative = builder.icmp_signed("<", receiver_value, zero)
        return builder.select(negative, negated, receiver_value, name=method)

    return emitter


def _register(name: str, emitter: Callable[[BuiltinType], Callable[..., ir.Value]]) -> None:
    for prim_type, returns in PRIMITIVE_METHOD_RETURNS[name].items():
        register_builtin_method(
            prim_type,
            BuiltinMethod(
                name=name,
                return_type=returns,
                description=f"{prim_type}: {name}, a result out of range gives the bound",
                llvm_emitter=emitter(prim_type),
            ),
        )


for _name in SATURATING_METHODS:
    _register(_name, lambda prim_type, name=_name: _emitter(prim_type, name))
for _name in SATURATING_SIGNED_METHODS:
    _register(_name, lambda _prim_type, name=_name: _signed_emitter(name))
