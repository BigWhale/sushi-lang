"""Built-in wrapping methods on the integer types: wrapping_add, wrapping_sub, wrapping_mul,
wrapping_neg.

Each one is one LLVM `add`, `sub` or `mul` with no `nsw` or `nuw` flag; `wrapping_neg` is
`sub 0, x`. That instruction
is two's-complement wrap for a signed and an unsigned type, so the result is the same in
each overflow mode. The rule is in docs/stdlib/system/math.md, section "Integer Overflow".
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.primitives import (
    PRIMITIVE_METHOD_ARITY, PRIMITIVE_METHOD_RETURNS, WRAPPING_METHODS)
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method


_INSTRUCTIONS: dict[str, Callable[..., ir.Value]] = {
    "wrapping_add": lambda b, x, y: b.add(x, y, name="wrapping_add"),
    "wrapping_sub": lambda b, x, y: b.sub(x, y, name="wrapping_sub"),
    "wrapping_mul": lambda b, x, y: b.mul(x, y, name="wrapping_mul"),
    "wrapping_neg": lambda b, x: b.sub(ir.Constant(x.type, 0), x, name="wrapping_neg"),
}


def _wrapping_emitter(method: str) -> Callable[..., ir.Value]:
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        expected = PRIMITIVE_METHOD_ARITY[method]
        if len(args) != expected:
            raise_internal_error("CE0023", method=method, expected=expected, got=len(args))
        return _INSTRUCTIONS[method](require_builder(codegen), receiver_value, *args)

    return emitter


for _name in WRAPPING_METHODS:
    for _prim_type, _returns in PRIMITIVE_METHOD_RETURNS[_name].items():
        register_builtin_method(
            _prim_type,
            BuiltinMethod(
                name=_name,
                return_type=_returns,
                description=f"{_prim_type}: {_name}, the bits that leave the type are lost",
                llvm_emitter=_wrapping_emitter(_name),
            ),
        )
