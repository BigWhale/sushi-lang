"""The call of a C function of an `unsafe external` block (docs/design/ir.md 7.6).

A call names the C function behind the alias of its block (`libc.snprintf`). The callee row
is `Extern`, with the link name of the declaration. Each declared argument goes through the
one argument check at its declared type, and has the convention of its declared mode: a
`poke u8[]` is `Inout`. A `nom` marker is not compared with the mode, because C takes
nothing from Sushi. Each value of the variadic tail is `Guaranteed`, and a value that C
cannot hold as itself is CE5005. The call yields the declared return type, with no channel.
The reference of the target answers the function type of the declared parameters.

`errno()` is an intrinsic with no argument that answers an `i32`. A unit that declares no
`unsafe external` block cannot call it (CE5014).

A method of a `ptr` is a `Builtin` callee of the `foreign_ptr` family: the byte offset is an
index position (any integer type, docs/adr/0001), each other argument is at the type of its
row, and the call answers the type of its row (`load_ptr` answers the interned `Maybe@(ptr)`).
Any other method of a `ptr` is CE5011. An extern variable behind the alias of its block
(`libc.optind`) answers its declared type, and its global row is its link name. A write of
one is CE5016.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Mapping, Optional

from sushi_lang.internals import errors as er
from sushi_lang.semantics.ffi_boundary import (
    ERRNO_FUNCTION, FIND_LAST_BYTES_FUNCTION, STRING_FROM_VALID_BYTES_FUNCTION,
    STRING_REPAIRED_FUNCTION, is_c_abi_scalar, unit_declares_external_block)
from sushi_lang.semantics.foreign_memory import CHECKED_STRING, FOREIGN_PTR_METHODS, MAYBE_PTR
from sushi_lang.semantics.generics.maybe import ensure_maybe_type_in_table
from sushi_lang.semantics.generics.results import ensure_result_type_in_table
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.method_effects import FOREIGN_PTR_FAMILY
from sushi_lang.semantics.param_modes import ParamMode, mode_of_type
from sushi_lang.semantics.passes.types import visit
from sushi_lang.semantics.passes.types.arguments import (
    Parameters, argument_span, check_arguments, marked_type, record_reads,
    reject_misplaced_spread)
from sushi_lang.semantics.passes.types.arrays import check_index_operand, reject_non_index
from sushi_lang.semantics.passes.types.method_registry import METHOD_TYPE_REGISTRY
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin, Extern, Intrinsic
from sushi_lang.semantics.never_return import never_returns, returned_value
from sushi_lang.semantics.shir.typeck import ResolvedCall
from sushi_lang.semantics.typesys import (
    BuiltinType, DynamicArrayType, ForeignPtrType, FunctionType, Type)

if TYPE_CHECKING:
    from sushi_lang.semantics.passes.collect.externals import ExternalSig, ExternalVarSig
    from sushi_lang.semantics.passes.types import TypeValidator


@dataclass(frozen=True)
class ErrnoFunction:
    """What a bare call of `errno` names when no function of the scope takes the name."""


ERRNO = ErrnoFunction()


@dataclass(frozen=True)
class StdlibIntrinsic:
    """What a bare call of a stdlib-only intrinsic names in a bundled stdlib unit: its row
    of `STDLIB_INTRINSICS`."""
    name: str


def check_extern_call(validator: TypeValidator, node: e.Call, ref: e.GlobalRef,
                      sig: ExternalSig) -> Optional[Type]:
    written = validator.decl_name(ref.decl)
    answers = validator.body_answers()
    answers.record_callee(node.shir_id, ResolvedCall(Extern(ref.decl, sig.link_name),
                                                     unit=sig.unit_name,
                                                     never_returns=never_returns(sig)))
    params = list(sig.param_types)
    modes = tuple(mode_of_type(ty) for ty in params)
    ret = returned_value(sig.ret_type) or BuiltinType.BLANK
    visit.answer(validator, ref, FunctionType(param_types=tuple(params), ok_type=ret,
                                              err_type=None, param_modes=modes))
    declared = Parameters(node.shir_id, modes, [f"#{index + 1}" for index in range(len(params))])
    check_arguments(validator, written, params, node.args, ref.loc,
                    mismatch_code=er.ERR.CE2006, arity_code=er.ERR.CE2009, declared=declared,
                    minimum_arity=sig.is_variadic, compares_nom=False)
    if sig.is_variadic:
        record_reads(validator, node.shir_id, [
            index for index, arg in enumerate(node.args[len(params):], start=len(params))
            if _check_tail_value(validator, written, arg)])
    return ret


def _check_tail_value(validator: TypeValidator, written: str, arg: e.Arg) -> bool:
    """One value of the variadic tail: a number, a `bool`, a `string` or a `ptr` (CE5005
    for a value that C cannot hold as itself). True when the value fits."""
    if reject_misplaced_spread(validator, arg):
        return False
    ty = marked_type(arg, visit.check_expr(validator, arg.value))
    if ty is None:
        return False
    if not is_c_abi_scalar(ty):
        er.emit(validator.reporter, er.ERR.CE5005, arg.value.loc, type=display_type(ty),
                name=written)
        return False
    return True


def check_errno_call(validator: TypeValidator, node: e.Call, ref: e.GlobalRef) -> Type:
    """`errno()`: the `Intrinsic` callee, no argument (CE2009), and a unit that declares an
    `unsafe external` block (CE5014)."""
    validator.body_answers().record_callee(node.shir_id, ResolvedCall(Intrinsic(ERRNO_FUNCTION)))
    visit.answer(validator, ref, FunctionType(param_types=(), ok_type=BuiltinType.I32,
                                              err_type=None, param_modes=()))
    if not check_arguments(validator, ERRNO_FUNCTION, (), node.args, ref.loc,
                           mismatch_code=er.ERR.CE2006, arity_code=er.ERR.CE2009,
                           stop_on_arity=True):
        return BuiltinType.I32
    if not unit_declares_external_block(validator.external_table,
                                        validator.current_unit_name):
        er.emit(validator.reporter, er.ERR.CE5014, ref.loc)
    return BuiltinType.I32


_BYTES = DynamicArrayType(base_type=BuiltinType.U8)


def _intrinsic_call(validator: TypeValidator, node: e.Call, ref: e.GlobalRef, name: str,
                    returns: Type, *rows: tuple[str, Type, ParamMode]) -> Type:
    """A stdlib-only intrinsic with one row (a label, a type and a mode) for each parameter,
    and no channel: the `Intrinsic` callee and the one argument check."""
    validator.body_answers().record_callee(node.shir_id, ResolvedCall(Intrinsic(name)))
    labels, params, modes = zip(*rows, strict=True)
    visit.answer(validator, ref, FunctionType(param_types=params, ok_type=returns,
                                              err_type=None, param_modes=modes))
    check_arguments(validator, name, params, node.args, ref.loc,
                    mismatch_code=er.ERR.CE2006, arity_code=er.ERR.CE2009,
                    declared=Parameters(node.shir_id, modes, list(labels)),
                    stop_on_arity=True)
    for index, ty in enumerate(params):
        validator.body_answers().record_display(node.shir_id, index, ty)
    return returns


def check_string_repaired_call(validator: TypeValidator, node: e.Call,
                               ref: e.GlobalRef) -> Type:
    """`__sushi_string_repaired(nom b)`. The backend repairs the bytes through the one
    repair seam, `emit_utf8_repair`."""
    return _intrinsic_call(validator, node, ref, STRING_REPAIRED_FUNCTION,
                           BuiltinType.STRING, ("bytes", _BYTES, ParamMode.NOM))


def check_string_from_valid_bytes_call(validator: TypeValidator, node: e.Call,
                                       ref: e.GlobalRef) -> Type:
    """`__sushi_string_from_valid_bytes(nom b, is_ascii)`. The string takes the buffer with
    no check; the caller knows that the bytes are valid UTF-8."""
    return _intrinsic_call(validator, node, ref, STRING_FROM_VALID_BYTES_FUNCTION,
                           BuiltinType.STRING, ("bytes", _BYTES, ParamMode.NOM),
                           ("is_ascii", BuiltinType.BOOL, ParamMode.BORROW))


def check_find_last_bytes_call(validator: TypeValidator, node: e.Call,
                               ref: e.GlobalRef) -> Type:
    """`__sushi_find_last_bytes(hay, needle)`: two `u8[]` that the call only reads, and the
    byte offset of the last match, or -1, as an `i64`."""
    return _intrinsic_call(validator, node, ref, FIND_LAST_BYTES_FUNCTION, BuiltinType.I64,
                           ("hay", _BYTES, ParamMode.BORROW),
                           ("needle", _BYTES, ParamMode.BORROW))


#: One row for each stdlib-only intrinsic, by its name. Only a unit that may use the stdlib
#: internals (`MarkerGate.stdlib`) resolves a call of one.
STDLIB_INTRINSICS: Mapping[str, Callable[[TypeValidator, e.Call, e.GlobalRef], Type]] = \
    MappingProxyType({
        STRING_REPAIRED_FUNCTION: check_string_repaired_call,
        STRING_FROM_VALID_BYTES_FUNCTION: check_string_from_valid_bytes_call,
        FIND_LAST_BYTES_FUNCTION: check_find_last_bytes_call,
    })


def check_foreign_ptr_call(validator: TypeValidator, node: e.Call, target: e.Dotted,
                           receiver: Type) -> Optional[Type]:
    """`p.m(args)` on a `ptr`: the `Builtin` callee of the family, the offset as an index
    position, each other argument at the type of its row (CE2009 for a count, CE2006 for a
    type), and the answer of its row. A method that the family does not hold is CE5011."""
    row = FOREIGN_PTR_METHODS.get(target.name)
    if row is None:
        er.emit(validator.reporter, er.ERR.CE5011, node.loc, method=target.name)
        return None
    family = METHOD_TYPE_REGISTRY.family(FOREIGN_PTR_FAMILY)
    validator.body_answers().record_callee(
        node.shir_id, ResolvedCall(Builtin(target.recv, family.callee(target.name))))
    modes = family.modes.of(target.name, len(node.args)) or ()
    declared = Parameters(node.shir_id, modes, [f"#{i}" for i in range(1, len(modes) + 1)])
    check_arguments(validator, f"{display_type(receiver)}.{target.name}", row.params,
                    node.args, node.loc, mismatch_code=er.ERR.CE2006,
                    arity_code=er.ERR.CE2009, declared=declared,
                    typed=_offset_typed(validator, node.args, row.params[0]))
    if row.returns == MAYBE_PTR:
        return ensure_maybe_type_in_table(validator.enum_table, ForeignPtrType(),
                                          struct_table=validator.struct_table.by_name)
    if row.returns == CHECKED_STRING:
        return ensure_result_type_in_table(validator.enum_table, BuiltinType.STRING,
                                           validator.enum_table.by_name.get("Utf8Error"),
                                           struct_table=validator.struct_table.by_name)
    assert not isinstance(row.returns, str)
    return row.returns


def _offset_typed(validator: TypeValidator, args: list[e.Arg],
                  offset: Type) -> dict[int, Optional[Type]]:
    """The offset, the first argument, through the one rule of an index position. An
    accepted offset answers the offset type of the row, so the argument check gives it its
    convention; a refused one answers None, and the refusal is already reported."""
    if not args or args[0].bloom:
        return {}
    arg = args[0]
    got = marked_type(arg, check_index_operand(validator, arg.value))
    refused = got is None or reject_non_index(validator, arg.value, got, argument=1,
                                              span=argument_span(arg))
    return {0: None if refused else offset}


def check_extern_variable(validator: TypeValidator, node: e.GlobalRef,
                          var: ExternalVarSig) -> Optional[Type]:
    """A read of a C global: its declared type, and the global row of its link name."""
    if var.ty is None:
        return None
    validator.body_answers().record_global(node.shir_id, var.link_name)
    return var.ty


def reject_extern_variable_write(validator: TypeValidator, target: e.ShirExpr) -> bool:
    """CE5016 for a write of a C global, at the target. True when it reported."""
    if not isinstance(target, e.GlobalRef):
        return False
    written = validator.decl_name(target.decl)
    alias, dot, name = written.rpartition(".")
    binding = validator.namespaces.lookup(alias, name) if dot else None
    if binding is None or binding.kind != "extern variable":
        return False
    er.emit(validator.reporter, er.ERR.CE5016, target.loc, name=written)
    return True
