"""Intrinsic LLVM IR Functions for String Operations"""

import llvmlite.ir as ir

from sushi_lang.sushi_stdlib.src.libc_declarations import declare_extern

_i8 = ir.IntType(8)
_i32 = ir.IntType(32)


def declare_isspace_intrinsic(module: ir.Module) -> ir.Function:
    """Declare the ASCII isspace intrinsic function."""
    return declare_extern(module, "llvm_isspace", _i8, [_i32])
