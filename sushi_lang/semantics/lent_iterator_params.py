"""The parameter that takes a lent iterator: `nom Iterator@(T)` as written.

The one place of the rule. The typecheck pass reads it to stamp the positions of a call
(`TypeckResults.lent_positions_of`), and the borrow pass reads it for the parameter in
the body of the callee. The rule reads the WRITTEN type: a type parameter `T` is no
iterator, also in a copy where `T` is `Iterator@(...)`.
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from sushi_lang.semantics.param_modes import param_mode
from sushi_lang.semantics.typesys import IteratorType, Type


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
