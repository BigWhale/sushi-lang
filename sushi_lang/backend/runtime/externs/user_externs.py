"""Declaration of user-declared foreign functions (FFI `unsafe external` blocks)."""
from __future__ import annotations
from typing import TYPE_CHECKING

import llvmlite.binding as llvm
from llvmlite import ir

from sushi_lang.sushi_stdlib.src.libc_declarations import declare_extern
from sushi_lang.semantics.never_return import returned_value
from sushi_lang.semantics.ffi_boundary import is_byte_buffer, nullable_payload
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.internals.diagnostics import SushiError

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen
    from sushi_lang.semantics.passes.collect.externals import ExternalSig, ExternalTable


def _abi_param_type(codegen: 'LLVMCodegen', ty) -> ir.Type:
    """Lower a parameter type to its C-ABI LLVM type."""
    if (ty == BuiltinType.STRING or nullable_payload(ty) is not None
            or is_byte_buffer(ty)):
        return ir.PointerType(codegen.i8)
    return codegen.types.ll_type(ty)


def _abi_return_type(codegen: 'LLVMCodegen', ty) -> ir.Type:
    """Lower a return type to its C-ABI LLVM type. A `!` return is `void`."""
    ty = returned_value(ty)
    if ty is None:
        return ir.VoidType()
    if isinstance(ty, BuiltinType) and ty == BuiltinType.BLANK:
        return ir.VoidType()
    if ty == BuiltinType.STRING or nullable_payload(ty) is not None:
        return ir.PointerType(codegen.i8)
    return codegen.types.ll_type(ty)


def declare_user_externs(codegen: 'LLVMCodegen', external_table: 'ExternalTable') -> None:
    """Declare every foreign function in the external table."""
    if not hasattr(codegen, 'external_funcs'):
        codegen.external_funcs = {}
    if not hasattr(codegen, 'external_sigs'):
        codegen.external_sigs = {}

    if external_table is None:
        return

    # Keyed by the unit, the namespace and the name: two units may each bind one alias
    # (#1314).
    for (unit, namespace), decls in external_table.by_namespace.items():
        for name, sig in decls.items():
            llvm_fn = _declare_one(codegen, sig)
            codegen.external_funcs[(unit, namespace, name)] = llvm_fn
            codegen.external_sigs[(unit, namespace, name)] = sig

    codegen.external_vars = {}
    for (unit, namespace), variables in external_table.variables.items():
        for name, var in variables.items():
            codegen.external_vars[(unit, namespace, name)] = (
                _declare_variable(codegen, var), var)


def _declare_variable(codegen: 'LLVMCodegen', var) -> ir.Value:
    """Declare a C global variable (#1090): no initializer, so `external`.

    When the module already holds the symbol with another type (the compiler declares
    the stdio handles), the read goes through a bitcast to this declaration's type
    (#1099).
    """
    ty = _abi_return_type(codegen, var.ty)
    existing = codegen.module.globals.get(var.link_name)
    if existing is None:
        return ir.GlobalVariable(codegen.module, ty, name=var.link_name)
    if isinstance(existing, ir.GlobalVariable) and existing.value_type == ty:
        return existing
    return existing.bitcast(ty.as_pointer())


def _declare_one(codegen: 'LLVMCodegen', sig: 'ExternalSig'):
    """The callee of a single foreign signature, with the type of this declaration."""
    ret_ll = _abi_return_type(codegen, sig.ret_type)
    param_lls = [_abi_param_type(codegen, ty) for ty in sig.param_types]
    if sig.link_name.startswith("llvm."):
        _check_intrinsic(codegen, sig, ret_ll, param_lls)
    return declare_extern(codegen.module, sig.link_name, ret_ll, param_lls,
                          var_arg=getattr(sig, "is_variadic", False))


def _check_intrinsic(codegen: 'LLVMCodegen', sig: 'ExternalSig', ret_ll: ir.Type,
                     param_lls: list[ir.Type]) -> None:
    """LLVM checks the signature of an intrinsic at a call, not at its declaration, so
    a probe module calls it once and LLVM verifies the probe (CE5020, #1543)."""
    probe = ir.Module(context=codegen.module.context)
    fn_ty = ir.FunctionType(ret_ll, param_lls,
                            var_arg=getattr(sig, "is_variadic", False))
    callee = ir.Function(probe, fn_ty, name=sig.link_name)
    caller = ir.Function(probe, ir.FunctionType(ir.VoidType(), []), name="probe")
    builder = ir.IRBuilder(caller.append_basic_block())
    builder.call(callee, [ir.Constant(ty, None) for ty in param_lls])
    builder.ret_void()
    try:
        llvm.parse_assembly(str(probe)).verify()
    except RuntimeError as exc:
        reason = str(exc).splitlines()[0].rstrip("!")
        raise SushiError("CE5020", span=sig.loc or sig.name_span, filename=sig.filename,
                         name=sig.name, symbol=sig.link_name, reason=reason) from None
