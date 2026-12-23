"""The parameter that takes a lent iterator: `nom Iterator@(T)` as written.

The one place of the rule. The typecheck pass reads it to stamp the positions of a call
(`TypeckResults.lent_positions_of`), and the borrow pass reads it for the parameter in
the body of the callee. The rule reads the WRITTEN type: a type parameter `T` is no
iterator, also in a copy where `T` is `Iterator@(...)`.

The parameter of a copy that holds an iterator which its written type does not name is
OPAQUE (`is_opaque_iterator`): its body can keep or store any `T`. The body has no error of
its own for it, so the call answers for a lent iterator there (`opaque_poke_positions`).
A body can keep a clone of an opaque iterator when the type parameter has the bound `Clone`.
A clone borrows what its iterator borrows, so the call refuses a lent iterator there too
(`cloned_params`), and the parameter of the copy holds an owned one (`is_cloned_iterator`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence

from sushi_lang.internals.report import Span
from sushi_lang.semantics.hidden_names import written_param_name
from sushi_lang.semantics.param_modes import ParamMode, param_mode
from sushi_lang.semantics.generics.iterators import answers_an_iterator
from sushi_lang.semantics.generics.types import GenericTypeRef, TypeParameter
from sushi_lang.semantics.typesys import IteratorType, Type, deref_type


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


def is_opaque_iterator(ty: object, written: object) -> bool:
    """Does a parameter of the type `ty` hold an iterator, or a `Result` of one, that its
    written type `written` does not name?"""
    return answers_an_iterator(deref_type(ty)) and not _names_an_iterator(deref_type(written))


def _names_an_iterator(written: object) -> bool:
    return answers_an_iterator(written) or isinstance(_written_payload(written), IteratorType)


def _written_payload(written: object) -> object:
    """The `Ok` type of a written `Result@(T, E)`; any other type is its own answer."""
    if isinstance(written, GenericTypeRef) and written.base_name == "Result" and written.type_args:
        return written.type_args[0]
    return written


def opaque_poke_positions(params: Sequence[object],
                          written: Sequence[Optional[Type]]) -> frozenset[int]:
    """The argument index of each `poke` parameter of `params` that holds an opaque iterator.
    `written` has the written type of each parameter."""
    return frozenset(
        index for index, (param, ty) in enumerate(zip(params, written, strict=True))
        if param_mode(param) is ParamMode.POKE and is_opaque_iterator(param.ty, ty))


@dataclass(frozen=True, slots=True)
class ClonedParam:
    """A parameter of a copy that holds an iterator which the body can clone and keep: its
    argument index, its name, the name of its type parameter, and where it is written."""
    position: int
    name: str
    type_param: str
    span: Optional[Span]
    filename: Optional[str]


def is_cloned_iterator(ty: object, written: object) -> bool:
    """Does a parameter of the type `ty`, that is not `nom`, hold an iterator that the body can
    clone, because its written type is a type parameter `T` with the bound `Clone`, or a
    `Result` of that `T`?"""
    return is_opaque_iterator(ty, written) and _cloned_type_param(written) is not None


def _cloned_type_param(written: object) -> Optional[TypeParameter]:
    """The type parameter of the written type when it has the constraint `Clone`. A perk with
    `Clone` as a superperk is no such constraint: no iterator implements a perk of a program."""
    held = _written_payload(deref_type(written))
    return held if isinstance(held, TypeParameter) and "Clone" in held.constraints else None


def cloned_params(params: Sequence[object], written: Sequence[Any],
                  filename: Optional[str]) -> tuple[ClonedParam, ...]:
    """Each parameter of `params` that is not `nom` and that holds an iterator which the body
    can clone. `written` has the declaration of each one, in `filename`."""
    found = []
    for index, (param, declared) in enumerate(zip(params, written, strict=True)):
        ty = written_type_of(declared)
        if param_mode(param).consumes or not is_cloned_iterator(param.ty, ty):
            continue
        found.append(ClonedParam(index, written_param_name(declared.name),
                                 _cloned_type_param(ty).name,
                                 declared.name_span or declared.type_span, filename))
    return tuple(found)
