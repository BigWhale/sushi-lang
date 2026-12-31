"""The parameter that takes a lent iterator: `nom Iterator@(T)` as written.

The one place of the rule. The typecheck pass reads it to stamp the positions of a call
(`TypeckResults.lent_positions_of`), and the borrow pass reads it for the parameter in
the body of the callee. The rule reads the WRITTEN type: a type parameter `T` is no
iterator, also in a copy where `T` is `Iterator@(...)`.

A parameter whose written type binds a type parameter (`type_parameter_sites`) never gets a
value that owns itself and borrows: the call refuses one there (CE2449). So in a copy of a
template such a parameter holds an owned value, also where `T` is an iterator.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence

from sushi_lang.internals.report import Span
from sushi_lang.semantics.hidden_names import written_param_name
from sushi_lang.semantics.param_modes import param_mode
from sushi_lang.semantics.generics.types import GenericTypeRef, TypeParameter
from sushi_lang.semantics.typesys import IteratorType, Type, UnknownType, deref_type


def written_type_of(param: Any) -> Optional[Type]:
    """The type of `param` as the source writes it: `written_ty` on a copy of a
    template, else `ty`."""
    return param.ty if param.written_ty is None else param.written_ty


def holds_lent_iterator(written: object, consumes: bool) -> bool:
    """True when a parameter with the written type `written` and `nom` takes a lent
    iterator: `written` names `Iterator@(...)`, bare or behind a unit alias."""
    return consumes and isinstance(written, IteratorType)


def _lent_iterator_params(params: Sequence[object]) -> tuple[tuple[int, str], ...]:
    return tuple(
        (index, param.name) for index, param in enumerate(params)
        if not getattr(param, "is_variadic", False) and not getattr(param, "is_pack", False)
        and holds_lent_iterator(getattr(param, "ty", None), param_mode(param).consumes))


def lent_iterator_names(params: Sequence[object]) -> tuple[str, ...]:
    """The names of the parameters of `params` (each a `Param` as written) that take a
    lent iterator."""
    return tuple(name for _, name in _lent_iterator_params(params))


def lent_iterator_positions(params: Sequence[object]) -> frozenset[int]:
    """The argument index of each parameter of `params` that takes a lent iterator. The
    receiver is not in `params`, so it is not counted."""
    return frozenset(index for index, _ in _lent_iterator_params(params))


def _written_payload(written: object) -> object:
    """The `Ok` type of a written `Result@(T, E)`; any other type is its own answer."""
    if isinstance(written, GenericTypeRef) and written.base_name == "Result" and written.type_args:
        return written.type_args[0]
    return written


def bound_type_parameter(written: object, *, substituted: bool = False) -> Optional[str]:
    """The name of the type parameter that a value at the written type `written` binds: `T`
    in each mode (plain, `peek`, `poke`, `nom`), and the `Ok` type of a written
    `Result@(T, E)`. None for any other type. With `substituted`, `written` is a type that a
    copy of a template substituted, and a bare name in it is a type parameter."""
    held = _written_payload(deref_type(written))
    kinds = (TypeParameter, UnknownType) if substituted else TypeParameter
    return held.name if isinstance(held, kinds) else None


@dataclass(frozen=True, slots=True)
class TypeParameterSite:
    """A parameter of a callee whose written type binds a type parameter: its argument index
    (`RECEIVER_POSITION` for `self`), its name, its written type, and where it is written."""
    position: int
    name: str
    written: Type
    span: Optional[Span]
    filename: Optional[str]


def type_parameter_sites(params: Sequence[Any],
                         filename: Optional[str]) -> tuple[TypeParameterSite, ...]:
    """Each parameter of `params`, the declarations as written in `filename`, whose written
    type binds a type parameter."""
    found = []
    for index, declared in enumerate(params):
        written = written_type_of(declared)
        if bound_type_parameter(written) is not None:
            found.append(TypeParameterSite(index, written_param_name(declared.name), written,
                                           declared.name_span or declared.type_span, filename))
    return tuple(found)
