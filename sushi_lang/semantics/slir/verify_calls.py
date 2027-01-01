"""The checks of a call in the SLIR verifier (docs/design/ir.md 8.13).

A call writes a place that is no view, reads each operand, and gives no copy of an owning
value other than a `string` to an `Owned` argument. The conventions of a `Direct` callee
are its declared parameters (`declared_params`), and the conventions of a static of a
built-in container are the answer of `argument_conventions`. A call of a built-in method
has a receiver operand. The receiver of a method of a container family with a receiver
rule, or of `Result` or `Maybe`, has the convention of `receiver_convention`, and each
argument the convention of `argument_conventions`, or of the mode of its row. The call of
the concat peephole (`concat_in_place`) has an `Inout` receiver and one `Guaranteed`
argument.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import (
    RECEIVER_POSITION, BorrowedReturn, borrowed_return_of, source_positions)
from sushi_lang.semantics.conversions import CONVERSION_METHOD
from sushi_lang.semantics.generics.name_mangling import extension_symbol
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.param_modes import (
    Convention, declared_modes, mode_of_type, receiver_mode)
from sushi_lang.semantics.generics.maybe import MAYBE_METHOD_MODES
from sushi_lang.semantics.generics.results import RESULT_METHOD_MODES
from sushi_lang.semantics.method_effects import (
    CONCAT_IN_PLACE, MAYBE_FAMILY, RESULT_FAMILY, RULED_EFFECT_FAMILIES, STRING_FAMILY,
    steps_a_cursor, answers_address, gets_a_slot,
    argument_conventions, receiver_convention,
)
from sushi_lang.semantics.param_modes import BuiltinModes
from sushi_lang.semantics.shir.callee import BuiltinMethod, Intrinsic
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.printer import show
from sushi_lang.semantics.slir.verify_rules import (
    CONVENTIONS, OWNED_COPY, RECEIVER_OPERAND, TYPED_PLACES)
from sushi_lang.semantics.slir.verify_values import copies_with_no_transfer, indirect_conventions
from sushi_lang.semantics.statics import CONTAINER_STATIC_FAMILIES
from sushi_lang.semantics.typesys import EnumType, PointerType, owns_resource
from sushi_lang.semantics.unit_symbols import function_symbol

if TYPE_CHECKING:
    from sushi_lang.semantics.passes.collect.externals import ExternalTable
    from sushi_lang.semantics.passes.collect.functions import (
        ExtensionMethod, ExtensionTable, FuncSig, FunctionTable)
    from sushi_lang.semantics.passes.collect.perks import PerkImplementationTable
    from sushi_lang.semantics.slir.verify import Check
    from sushi_lang.semantics.tables import SymbolTables


@dataclass(frozen=True, slots=True)
class DeclaredParams:
    """The convention of each declared parameter of a direct callee. The tail of a `var_arg`
    extern declares no parameter, so the rule reads the declared prefix alone."""
    conventions: tuple[Convention, ...]
    var_arg: bool = False
    #: The record of a `peek` return, and the name of each parameter but the receiver.
    borrowed: Optional[BorrowedReturn] = field(default=None, compare=False)
    names: tuple[str, ...] = field(default=(), compare=False)

    @staticmethod
    def of(decl: Any, receiver: tuple[Convention, ...] = ()) -> DeclaredParams:
        """The parameters of the declaration or the signature `decl`, the receiver first."""
        return DeclaredParams(
            receiver + tuple(mode.convention for mode in declared_modes(decl.params)),
            borrowed=borrowed_return_of(decl),
            names=tuple(param.name for param in decl.params))

    def sources(self, tables: SymbolTables) -> tuple[int, ...]:
        """The positions in `Call.args` of the sources of a `peek` return; empty for an owned
        answer."""
        offset = len(self.conventions) - len(self.names)
        return tuple(0 if at == RECEIVER_POSITION else at + offset
                     for at in source_positions(self.borrowed, self.names, tables) or ())


#: The declared parameters of a `Direct` callee, or None when the build declares none.
DeclaredLookup: TypeAlias = Callable[[st.Direct], Optional[DeclaredParams]]


def _perk_params(perk_impls: Optional[PerkImplementationTable], symbol: str,
                 name: str) -> Optional[DeclaredParams]:
    """The method `name` of the perk implementation whose perk symbol is `symbol`: the
    receiver of an instance method first. A static has no receiver (#1475)."""
    entry = None if perk_impls is None else perk_impls.method_by_symbol(name, symbol)
    if entry is None:
        return None
    method = entry.method
    receiver = () if method.is_static else (receiver_mode(method.self_mode).convention,)
    return DeclaredParams.of(method, receiver)


def function_of(funcs: FunctionTable, symbol: str, name: str) -> Optional[FuncSig]:
    """The free function `name` whose symbol is `symbol`: of the unit of that symbol, or of
    the flat view (a declaration with no unit). Each row has one symbol: the symbol of its
    name in its unit."""
    rows: list[tuple[Optional[str], Optional[FuncSig]]] = [
        (unit, own.get(name)) for unit, own in funcs.by_unit.items()]
    rows.append((None, funcs.by_name.get(name)))
    for unit, sig in rows:
        if sig is None or (unit is None and sig.unit_name is not None):
            continue
        if symbol == function_symbol(name, unit):
            return sig
    return None


def extension_of(extensions: ExtensionTable, symbol: str,
                 method: str) -> Optional[ExtensionMethod]:
    """The extension method or static `method` whose symbol is `symbol`."""
    return extensions.by_symbol(method, symbol)


def declared_params(funcs: FunctionTable, extensions: ExtensionTable,
                    callee: st.Direct, *,
                    externals: Optional[ExternalTable] = None,
                    perk_impls: Optional[PerkImplementationTable] = None,
                    ) -> Optional[DeclaredParams]:
    """The declared parameters of the function that `callee` names. A free function is the
    function of its name in the unit whose symbol is the symbol of the callee; the name of a
    pack instance has a dot too. A declaration with no unit is in the flat view. A method or a static has the written name `<type>.<method>`:
    it is the extension of that name whose symbol is the symbol of the callee, else the method of
    the perk implementation of that symbol, and an instance method has its receiver first. A
    conversion `<source>.as` has one `Owned` parameter. A C function is the declaration of `externals`
    whose link name is the symbol of the callee: each parameter has the convention of its
    declared mode, and a variadic one has `var_arg`."""
    sig = function_of(funcs, callee.symbol, callee.name)
    if sig is not None:
        return DeclaredParams.of(sig)
    owner, dot, method = callee.name.rpartition(".")
    if dot and method == CONVERSION_METHOD:
        return _conversion_params(owner, callee.symbol)
    if dot:
        record = extension_of(extensions, callee.symbol, method)
        if record is not None:
            receiver = () if record.is_static else (receiver_mode(record.self_mode).convention,)
            return DeclaredParams.of(record, receiver)
        return _perk_params(perk_impls, callee.symbol, method)
    extern = None if externals is None else externals.by_link_name(
        callee.symbol, callee.name, callee.block)
    if extern is not None:
        return DeclaredParams(tuple(mode_of_type(ty).convention for ty in extern.param_types),
                              var_arg=extern.is_variadic)
    return None


def _conversion_params(owner: str, symbol: str) -> Optional[DeclaredParams]:
    """A conversion of the source `owner` (`<source>.as`): one `Owned` parameter, the
    `nom self` of its body. Its symbol is the symbol of `as` on that source with the target
    after it. `as` is a reserved word, so no other method has the name."""
    prefix = extension_symbol(owner, CONVERSION_METHOD)
    return DeclaredParams((Convention.OWNED,)) if symbol.startswith(f"{prefix}__") else None


def check_call(check: Check, stmt: st.Call) -> None:
    check.place(stmt.dest, stmt.span)
    check.not_a_view(stmt.dest, stmt.span)
    callee = stmt.callee
    if isinstance(callee, st.Indirect):
        check.operand(callee.operand, stmt.span)
    for operand, convention in stmt.args:
        check.operand(operand, stmt.span)
        if convention.consumes and isinstance(operand, p.Copy):
            _owned_copy(check, operand, stmt.span)
    if isinstance(callee, st.Direct):
        _conventions_of(check, stmt, callee)
    elif isinstance(callee, st.Indirect):
        indirect_conventions(check, stmt, callee)
    elif isinstance(callee, st.Builtin) and isinstance(callee.method, Intrinsic):
        _static_conventions(check, stmt, callee.method.name)
    elif isinstance(callee, st.Builtin) and isinstance(callee.method, BuiltinMethod):
        if not stmt.args:
            check.fail(RECEIVER_OPERAND, f"the call of {callee.method.family}."
                                         f"{callee.method.name} has no receiver", stmt.span)
        _method_conventions(check, stmt, callee.method)


def _owned_copy(check: Check, operand: p.Copy, span: Span) -> None:
    """An `Owned` argument takes a copy of a plain value alone. A `string` is the one
    owning type that may come as a copy: one bound from a literal owns no heap, and
    `borrow` adopts it (ir.md 7.9)."""
    ty = check.operand_type(operand, span)
    if ty is None or copies_with_no_transfer(ty):
        return
    if owns_resource(ty, check.drops):
        check.fail(OWNED_COPY, f"{show(operand)} has the type {display_type(ty)}, which "
                               f"owns", span)


def _conventions_of(check: Check, stmt: st.Call, callee: st.Direct) -> None:
    """The conventions of a `Direct` callee are the conventions of its declaration. In a
    check-only function a callee on a type parameter (`@T.flush`), a method of a generic
    target and a generic function have no declaration in the tables, because no copy of
    them is made for the template: the typecheck pass judged the call against the template
    signature, and the rule does not apply."""
    declared = check.declared(callee)
    if declared is None and check.function.check_only:
        return
    if declared is None:
        check.fail(CONVENTIONS, f"the callee @{callee.name} has no declaration", stmt.span)
    wanted, given = declared.conventions, tuple(c for _, c in stmt.args)
    if len(given) < len(wanted) or (len(given) > len(wanted) and not declared.var_arg):
        check.fail(CONVENTIONS, f"the call of @{callee.name} has {len(given)} arguments, "
                                f"and @{callee.name} declares {len(wanted)}", stmt.span)
    for index, (have, want) in enumerate(zip(given[:len(wanted)], wanted, strict=True)):
        if have is not want:
            check.fail(CONVENTIONS, f"argument {index} of @{callee.name} is @{have.value}, "
                                    f"and its parameter is @{want.value}", stmt.span)


def _static_conventions(check: Check, stmt: st.Call, name: str) -> None:
    """A static of a built-in container (`Own.alloc`): each argument has the convention
    that `argument_conventions` gives it. Any other intrinsic has no rule here."""
    owner, _, method = name.partition(".")
    family = CONTAINER_STATIC_FAMILIES.get(owner)
    if family is None:
        return
    wanted = argument_conventions(family, method, len(stmt.args))
    for index, ((_, have), want) in enumerate(zip(stmt.args, wanted, strict=True)):
        if have is not want:
            check.fail(CONVENTIONS, f"argument {index} of {name} is @{have.value}, and the "
                                    f"static takes it @{want.value}", stmt.span)


#: The table of the parameter modes of each family of `Result` and `Maybe` methods.
WRAPPER_MODES: dict[str, BuiltinModes] = {
    MAYBE_FAMILY: MAYBE_METHOD_MODES,
    RESULT_FAMILY: RESULT_METHOD_MODES,
}


def _writes_an_address(check: Check, stmt: st.Call, method: BuiltinMethod, name: str) -> None:
    """The destination of an `address_of` row: `Maybe` of a pointer for a get-out of
    `SLOT_GET_OUTS`, else a pointer."""
    ty = check.operand_type(p.Copy(stmt.dest), stmt.span)
    what = "pointer"
    if gets_a_slot(method):
        what = "Maybe of a pointer"
        some = ty.get_variant("Some") if isinstance(ty, EnumType) else None
        ty = some.associated_types[0] if some is not None and some.associated_types else None
    if not isinstance(ty, PointerType):
        check.fail(TYPED_PLACES, f"{name} answers an address, and {show(stmt.dest)} is no "
                                 f"{what}", stmt.span)


def _method_conventions(check: Check, stmt: st.Call, method: BuiltinMethod) -> None:
    """A method of a container family with a receiver rule (`RULED_EFFECT_FAMILIES`): the
    receiver has the convention of `receiver_convention`, and each argument the convention
    of `argument_conventions`. A method of `Result` or `Maybe` (`WRAPPER_MODES`): the
    receiver has the convention of `receiver_convention`, and each argument the convention
    of the mode of its row. `concat_in_place` of the string family: the receiver has the
    convention of `receiver_convention`, and its one argument is `Guaranteed`. A
    `cursor_next` row of the map family: the map is `InGuaranteed`, and the cursor is
    `Inout`. An `address_of` row of a container family has the conventions of its method,
    and it writes a pointer; the row of a get-out of a slot has an `InGuaranteed` receiver,
    and it writes `Maybe` of a pointer. Any other family has no rule here."""
    count = len(stmt.args) - 1
    name = f"{method.family}.{method.name}"
    arguments: tuple[Convention, ...]
    if steps_a_cursor(method):
        if count != 1:
            check.fail(CONVENTIONS, f"the call of {name} has {count} arguments, and it "
                                    f"takes 1", stmt.span)
        arguments = (Convention.INOUT,)
    elif method.family in RULED_EFFECT_FAMILIES:
        arguments = argument_conventions(method.family, method.name, count)
        if answers_address(method):
            _writes_an_address(check, stmt, method, name)
    elif method.family in WRAPPER_MODES:
        modes = WRAPPER_MODES[method.family].of(method.name, count) or ()
        arguments = tuple(mode.convention for mode in modes)
    elif method.family == STRING_FAMILY and method.name == CONCAT_IN_PLACE:
        if count != 1:
            check.fail(CONVENTIONS, f"the call of {name} has {count} arguments, and it "
                                    f"takes 1", stmt.span)
        arguments = (Convention.GUARANTEED,)
    else:
        return
    wanted = (receiver_convention(method),) + arguments
    for index, ((_, have), want) in enumerate(zip(stmt.args, wanted, strict=True)):
        if have is not want:
            what = "the receiver" if index == 0 else f"argument {index - 1}"
            check.fail(CONVENTIONS, f"{what} of {name} is @{have.value}, and the method takes "
                                    f"it @{want.value}", stmt.span)
