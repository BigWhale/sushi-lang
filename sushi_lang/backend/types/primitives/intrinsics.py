"""The declaration of one LLVM intrinsic of a built-in primitive method.

An intrinsic has the fixed signature of LLVM, so its type is not a function type of the
program (`call_signature`). The name gets the suffix of the operand type
(`llvm.smin` with an `i32` gives `llvm.smin.i32`).
"""

from typing import Any, Sequence

import llvmlite.ir as ir


def llvm_intrinsic(codegen: Any, stem: str, answer: ir.Type,
                   params: Sequence[ir.Type]) -> ir.Function:
    """The intrinsic `<stem>.<type of the first parameter>` in the module of `codegen`,
    declared at its first use."""
    name = f"{stem}.{params[0].intrinsic_name}"
    intrinsic = codegen.module.globals.get(name)
    if intrinsic is None:
        intrinsic = ir.Function(codegen.module, ir.FunctionType(answer, list(params)),
                                name=name)
    return intrinsic
