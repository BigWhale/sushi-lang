"""Built-in floor division methods on the integers: div_floor, rem_floor.

Each one is instructions at the call. On an unsigned type they are one `udiv` or `urem`. On
a signed type the truncated quotient and remainder come from `emit_wrapping_division`; when
the remainder is not 0 and its sign is not the sign of the divisor, the quotient goes down
by 1 and the remainder goes up by the divisor. The checks of a divisor of 0 and of the
smallest value over -1 are the ones of `/` and `%`, before the call
(`semantics/slir/lower_division.py`). The rule is in docs/stdlib/system/math.md.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.expressions.operators import emit_wrapping_division
from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.primitives import (
    FLOOR_DIVISION_METHODS, PRIMITIVE_METHOD_RETURNS)
from sushi_lang.semantics.operators import DIV_OP, REM_OP
from sushi_lang.semantics.type_predicates import is_unsigned_int
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method


def _emitter(prim_type: BuiltinType, method: str) -> Callable[..., ir.Value]:
    unsigned = is_unsigned_int(prim_type)
    quotient = method == "div_floor"

    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        if len(args) != 1:
            raise_internal_error("CE0023", method=method, expected=1, got=len(args))
        builder = require_builder(codegen)
        left, divisor = receiver_value, args[0]
        if unsigned:
            operation = builder.udiv if quotient else builder.urem
            return operation(left, divisor, name=method)
        zero = ir.Constant(left.type, 0)
        rest = emit_wrapping_division(codegen, REM_OP, left, divisor)
        signs_differ = builder.icmp_signed("<", builder.xor(rest, divisor), zero)
        adjust = builder.and_(builder.icmp_signed("!=", rest, zero), signs_differ)
        if quotient:
            truncated = emit_wrapping_division(codegen, DIV_OP, left, divisor)
            return builder.sub(truncated, builder.zext(adjust, left.type), name=method)
        return builder.add(rest, builder.select(adjust, divisor, zero), name=method)

    return emitter


_DESCRIPTIONS = {
    "div_floor": "the quotient, rounded toward negative infinity",
    "rem_floor": "the remainder of div_floor, with the sign of the divisor",
}

for _name in FLOOR_DIVISION_METHODS:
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
