"""The ladders of a method call: what does `X.Y(args)` name? (#753)

The question has one answer and one arm order. Two ladders drifted apart before: they
copied a different number of stamps back from the temporary node they resolved the callee
on, and every stamp in the gap has a miscompile behind it -- a lost `poke self` receiver
(#326, #327), a `nom` parameter made inert, a call bound to the copy cut for another type.

The typecheck pass reads SHIR, where lowering already answered a namespace call, a static
and an enum constructor. `resolve_dotted` is its ladder of a method call: a built-in
family, a perk implementation, an extension method, and last the lend of a `List@(T)`
receiver as a `T[]` (docs/design/ir.md 7.3). It writes no stamp: the pass writes the
answer as rows of `TypeckResults`.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, Optional

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.opaque import holds_opaque
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.list_lend import LEND_HELP, lent_array
from sushi_lang.semantics.method_effects import receiver_convention
from sushi_lang.semantics.param_modes import Convention, receiver_mode
from sushi_lang.semantics.statics import INTEGER_BOUND_STATICS
from sushi_lang.semantics.type_predicates import BUILTIN_INTEGER_TYPES
from sushi_lang.semantics.typesys import BuiltinType, DynamicArrayType, Type
from .methods import (AMBIGUOUS, RESOLUTION_REPORTED, declaration_was_refused,
                      explain_unpromised_method, extension_answering, perk_rung,
                      resolve_method)
from ..call_facts import declaring_units
from ..method_registry import METHOD_TYPE_REGISTRY, MethodFamily

if TYPE_CHECKING:
    from sushi_lang.semantics.passes.types import TypeValidator


class MethodRung(Enum):
    """Which rung of the SHIR ladder answered a method call."""

    FAMILY = auto()
    PERK = auto()
    EXTENSION = auto()
    UNANSWERED = auto()
    # A rung refused the call and reported it (a perk method that the unit cannot reach).
    REPORTED = auto()


@dataclass(frozen=True)
class MethodAnswer:
    """The rung that answered a method call, and the family when a family answered.

    `lent` is the `T[]` that a `List@(T)` receiver is lent as, when the lend rung answered.
    `lend_refused` says that a `T[]` method of the name exists but writes or takes its
    receiver, so the `List` is not lent to it.
    """

    rung: MethodRung
    family: Optional[MethodFamily] = None
    lent: Optional[DynamicArrayType] = None
    lend_refused: bool = False


def resolve_dotted(validator: 'TypeValidator', receiver_type: Type, name: str,
                   site: Span) -> MethodAnswer:
    """The rung that answers the method `name` on a receiver of `receiver_type`.

    The family of the table first: its claim puts a perk implementation before a family
    that yields to it (`MethodFamily.claims`). Then a perk implementation that the unit
    reaches (`perk_rung`; a refusal is reported and answers REPORTED), then an
    extension method of the name in any unit. Last, a `List@(T)` receiver that no
    extension of its own answers is lent as a `T[]` (`_lend_rung`), and else nothing. An
    extension of the `List` that the calling unit cannot see is no answer. Two that it can
    see are an answer, so the extension rungs report CE3023.
    """
    family = METHOD_TYPE_REGISTRY.claim(receiver_type, name, validator)
    if family is not None:
        return MethodAnswer(MethodRung.FAMILY, family)
    perk = perk_rung(validator, receiver_type, name, site=site)
    if perk is RESOLUTION_REPORTED:
        return MethodAnswer(MethodRung.REPORTED)
    if perk is not None:
        return MethodAnswer(MethodRung.PERK)
    extension = bool(declaring_units(validator, name))
    lent = lent_array(validator, receiver_type)
    if extension and _extension_answers(validator, receiver_type, lent, name, site):
        return MethodAnswer(MethodRung.EXTENSION)
    if lent is not None:
        lend = _lend_rung(validator, lent, name, site)
        if lend is not None:
            return lend
    return MethodAnswer(MethodRung.EXTENSION if extension else MethodRung.UNANSWERED)


def _extension_answers(validator: 'TypeValidator', receiver_type: Type,
                       lent: Optional[DynamicArrayType], name: str, site: Span) -> bool:
    """Whether the extension rungs answer a receiver that an extension of the name exists
    for. A receiver that is not lent goes to them. A `List@(T)` goes to them only when an
    extension of the `List` that the unit can see answers; two such extensions answer, so
    the extension rungs report CE3023."""
    if lent is None:
        return True
    return extension_answering(validator, receiver_type, name, site, AMBIGUOUS) is not None


def _lend_rung(validator: 'TypeValidator', lent: DynamicArrayType, name: str,
               site: Span) -> Optional[MethodAnswer]:
    """The family rung and the extension rung on the `T[]` that a `List@(T)` is lent as.
    The answer stands only when the method reads its receiver (a plain or a `peek` self).
    Two visible `T[]` extensions answer, so the extension rungs report CE3023 on the `T[]`.
    None when no `T[]` method of the name exists."""
    family = METHOD_TYPE_REGISTRY.claim(lent, name, validator)
    if family is not None:
        return _kept(receiver_convention(family.callee(name)),
                     MethodAnswer(MethodRung.FAMILY, family, lent))
    method = extension_answering(validator, lent, name, site, AMBIGUOUS, lent_receiver=True)
    if method is None or method is RESOLUTION_REPORTED:
        return None
    if method is AMBIGUOUS:
        return MethodAnswer(MethodRung.EXTENSION, lent=lent)
    return _kept(receiver_mode(method.self_mode).convention,
                 MethodAnswer(MethodRung.EXTENSION, lent=lent))


def _kept(convention: Convention, answer: MethodAnswer) -> MethodAnswer:
    """The answer of the lend rung, or a refusal when the method writes or takes `self`."""
    if convention.read_only:
        return answer
    return MethodAnswer(MethodRung.UNANSWERED, lend_refused=True)


def reject_unknown_method(validator: 'TypeValidator', receiver_type: Type, name: str,
                          loc: Span, *, lend_refused: bool = False) -> None:
    """CE2008 for a method that no rung answers. When the collect pass refused an extension
    or a perk implementation of this name on this type, it reported that fault: the call
    reports nothing, and the body holds that error (`refused_before`). A `T[]` method that
    a `List@(T)` is not lent to is CE2134, with the help of the lend. A static of the name
    on a concrete type gets the help that names the call on the type."""
    if declaration_was_refused(validator, receiver_type, name):
        validator.refused_before = True
        return
    lent = lent_array(validator, receiver_type) if lend_refused else None
    if lent is not None:
        er.emit_with(validator.reporter, er.ERR.CE2134, loc,
                     method=f"{display_type(lent)}.{name}",
                     type=display_type(receiver_type)).help(LEND_HELP).emit()
        return
    diag = er.emit_with(validator.reporter, er.ERR.CE2008, loc,
                        name=f"{display_type(receiver_type)}.{name}")
    explain_unpromised_method(validator, diag, receiver_type, name)
    if not holds_opaque(receiver_type) and resolve_method(
            validator, receiver_type, name, report=False,
            static=True) not in (None, RESOLUTION_REPORTED):
        diag.help(f"'{name}' is a static method: call it as "
                  f"'{display_type(receiver_type)}.{name}(...)'")
    diag.emit()


def _names_an_enum(validator: 'TypeValidator', name: str) -> bool:
    """Whether a bare receiver name reaches an enum declaration rather than a local."""
    if name in validator.variable_types:
        return False
    return (name in validator.enum_table.by_name
            or name in validator.generic_enum_table.by_name)


@dataclass(frozen=True)
class PrimitiveStatic:
    """A static on a primitive type name: its parameters, and what it answers. With an
    `error`, the call answers `Result@(returns, error)`; `error` names a predefined enum.
    With `maybe`, the call answers `Maybe@(returns)`."""
    params: tuple[Type, ...]
    param_names: tuple[str, ...]
    returns: Type
    consumes: bool = False
    error: Optional[str] = None
    maybe: bool = False


#: The statics a primitive type name holds, by (type name, method). The backend emits
#: each through its row of `INTRINSICS` (`backend/slir/intrinsics.py`).
PRIMITIVE_STATICS: dict[tuple[str, str], PrimitiveStatic] = {
    ("f64", "from_bits"): PrimitiveStatic((BuiltinType.U64,), ("bits",), BuiltinType.F64),
    ("f32", "from_bits"): PrimitiveStatic((BuiltinType.U32,), ("bits",), BuiltinType.F32),
    # The array's buffer BECOMES the string's, with no copy (#1091), when it is UTF-8.
    ("string", "from_bytes"): PrimitiveStatic((DynamicArrayType(BuiltinType.U8),), ("bytes",),
                                              BuiltinType.STRING, consumes=True,
                                              error="Utf8Error"),
    # A surrogate and a value above U+10FFFF are no char: None.
    ("char", "from_u32"): PrimitiveStatic((BuiltinType.U32,), ("value",), BuiltinType.CHAR,
                                          maybe=True),
    **{(ty.value, name): PrimitiveStatic((), (), ty)
       for ty in sorted(BUILTIN_INTEGER_TYPES, key=str) for name in INTEGER_BOUND_STATICS},
}

