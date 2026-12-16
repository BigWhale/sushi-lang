"""Built-in rotate methods on the integers: rotate_left, rotate_right.

Each one is one funnel shift at the call, with the value as both operands: `llvm.fshl` for
rotate_left and `llvm.fshr` for rotate_right. `LLVMUtils.cast_to_int_width` brings the
`u32` count to the width of the value; the low bits keep the count modulo the width, because
the width is a power of two. The intrinsic takes the count modulo the width, so the count of
the width gives the value unchanged. The rule is in docs/stdlib/system/math.md.
"""

from typing import Any, Callable, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.types.primitives.intrinsics import llvm_intrinsic
from sushi_lang.backend.utils import require_builder
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.generics.primitives import PRIMITIVE_METHOD_RETURNS, ROTATE_METHODS
from sushi_lang.sushi_stdlib.src.common import BuiltinMethod, register_builtin_method

_STEMS = {"rotate_left": "llvm.fshl", "rotate_right": "llvm.fshr"}


def _emitter(method: str) -> Callable[..., ir.Value]:
    def emitter(codegen: Any, args: Sequence[ir.Value], receiver_value: ir.Value,
                _receiver_type: ir.Type) -> ir.Value:
        if len(args) != 1:
            raise_internal_error("CE0023", method=method, expected=1, got=len(args))
        ty = receiver_value.type
        count = codegen.utils.cast_to_int_width(args[0], ty)
        intrinsic = llvm_intrinsic(codegen, _STEMS[method], ty, [ty, ty, ty])
        return require_builder(codegen).call(intrinsic, [receiver_value, receiver_value, count],
                                             name=method)

    return emitter


_DESCRIPTIONS = {
    "rotate_left": "the bits moved to the left, the high bits in at the right",
    "rotate_right": "the bits moved to the right, the low bits in at the left",
}

for _name in ROTATE_METHODS:
    for _prim_type, _returns in PRIMITIVE_METHOD_RETURNS[_name].items():
        register_builtin_method(
            _prim_type,
            BuiltinMethod(
                name=_name,
                return_type=_returns,
                description=f"{_prim_type}: {_DESCRIPTIONS[_name]}",
                llvm_emitter=_emitter(_name),
            ),
        )
