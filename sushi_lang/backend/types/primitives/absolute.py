"""Built-in `abs` on the signed integers and the floats.

On an integer it is `select(x < 0, 0 - x, x)`, and `0 - x` is the unary minus of the
operator emitter, so the overflow mode rule is the rule of the operator: the smallest value
stops the program with RE2032 under `--overflow=trap`, and stays the same under
`--overflow=wrap`. On a float it is one `llvm.fabs`, so -0.0 gives 0.0 and a NaN stays
NaN. The rule is in docs/stdlib/system/math.md.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.types.primitives.intrinsics import llvm_intrinsic
from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.primitives import PRIMITIVE_METHOD_ARITY, PRIMITIVE_METHOD_RETURNS
from sushi_lang.semantics.operators import NEG_OP
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method

_FLOATS = (BuiltinType.F32, BuiltinType.F64)


def _emitter(prim_type: BuiltinType) -> Callable[..., ir.Value]:
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        from sushi_lang.backend.expressions.operators import emit_unary_value
        expected = PRIMITIVE_METHOD_ARITY["abs"]
        if len(args) != expected:
            raise_internal_error("CE0023", method="abs", expected=expected, got=len(args))
        builder = require_builder(codegen)
        if prim_type in _FLOATS:
            fabs = llvm_intrinsic(codegen, "llvm.fabs", receiver_value.type,
                                  [receiver_value.type])
            return builder.call(fabs, [receiver_value], name="abs")
        negated = emit_unary_value(codegen, NEG_OP, receiver_value, False, prim_type,
                                   checked=True)
        negative = builder.icmp_signed("<", receiver_value,
                                       ir.Constant(receiver_value.type, 0))
        return builder.select(negative, negated, receiver_value, name="abs")

    return emitter


for _prim_type, _returns in PRIMITIVE_METHOD_RETURNS["abs"].items():
    register_builtin_method(
        _prim_type,
        BuiltinMethod(
            name="abs",
            return_type=_returns,
            description=f"{_prim_type}: the value without its sign",
            llvm_emitter=_emitter(_prim_type),
        ),
    )
