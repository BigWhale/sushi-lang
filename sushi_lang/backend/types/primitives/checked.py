"""Built-in checked methods on the integers: checked_add, checked_sub, checked_mul,
checked_neg.

Each one is one `llvm.{s,u}{add,sub,mul}.with.overflow` intrinsic at the call, and the
overflow bit selects `Maybe.None()` or `Maybe.Some` of the result. `checked_neg` is
`0 - x` through `llvm.ssub.with.overflow` on a signed type; on an unsigned type only 0
has a negation. The answer is the same in each overflow mode. The rule is in
docs/stdlib/system/math.md.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.primitives import (
    CHECKED_METHODS, PRIMITIVE_METHOD_ARITY, PRIMITIVE_METHOD_RETURNS)
from sushi_lang.semantics.type_predicates import is_unsigned_int
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method


def _maybe(codegen: Any, prim_type: BuiltinType, value: ir.Value, overflow: ir.Value,
           method: str) -> ir.Value:
    from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some
    some = emit_maybe_some(codegen, prim_type, value)
    none = emit_maybe_none(codegen, prim_type)
    return require_builder(codegen).select(overflow, none, some, name=method)


def _emitter(prim_type: BuiltinType, method: str) -> Callable[..., ir.Value]:
    unsigned = is_unsigned_int(prim_type)
    sign = "u" if unsigned else "s"
    operation = method.removeprefix("checked_")

    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        expected = PRIMITIVE_METHOD_ARITY[method]
        if len(args) != expected:
            raise_internal_error("CE0023", method=method, expected=expected, got=len(args))
        builder = require_builder(codegen)
        zero = ir.Constant(receiver_value.type, 0)
        if operation == "neg" and unsigned:
            nonzero = builder.icmp_unsigned("!=", receiver_value, zero)
            return _maybe(codegen, prim_type, zero, nonzero, method)
        if operation == "neg":
            operation_fn, operands = builder.ssub_with_overflow, (zero, receiver_value)
        else:
            operation_fn = getattr(builder, f"{sign}{operation}_with_overflow")
            operands = (receiver_value, args[0])
        pair = operation_fn(*operands, name=f"{method}_pair")
        value = builder.extract_value(pair, 0, name=f"{method}_value")
        overflow = builder.extract_value(pair, 1, name=f"{method}_overflow")
        return _maybe(codegen, prim_type, value, overflow, method)

    return emitter


for _name in CHECKED_METHODS:
    for _prim_type, _returns in PRIMITIVE_METHOD_RETURNS[_name].items():
        register_builtin_method(
            _prim_type,
            BuiltinMethod(
                name=_name,
                return_type=_returns,
                description=f"{_prim_type}: {_name}, a result out of range gives None",
                llvm_emitter=_emitter(_prim_type, _name),
            ),
        )
