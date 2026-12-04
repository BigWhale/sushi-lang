"""The lend of a `List@(T)` as a borrowed `T[]`.

The one place of the rule. A `List@(T)` and a `T[]` have the same layout, so a `List` can
lend its elements as a `T[]` view that owns nothing. The typecheck pass asks
`lends_as_array` at an argument, and `lent_array` at a receiver that no method of the
`List` answers (`resolve_dotted`). It records each lent node
(`TypeckResults.record_list_lend`). SLIR lowering reads that row and makes the whole-list
view. The rule knows nothing of modes: the caller refuses a lend at a `nom` or a `poke`
position, because the callee must not grow or free the `List`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sushi_lang.semantics.generics.list import parse_list_types
from sushi_lang.semantics.type_predicates import is_instance_of
from sushi_lang.semantics.typesys import DynamicArrayType, Type

if TYPE_CHECKING:
    from sushi_lang.semantics.passes.types import TypeValidator

LEND_HELP = ("a `List@(T)` is lent as a `T[]` only at a plain or `peek` parameter or "
             "receiver, because the callee must not grow or free it")


def lent_array(validator: 'TypeValidator', actual: Type) -> Optional[DynamicArrayType]:
    """The `T[]` that a `List@(T)` is lent as, or None when `actual` is no `List`."""
    if not is_instance_of(actual, "List"):
        return None
    element = parse_list_types(actual, validator)
    return None if element is None else DynamicArrayType(element)


def lends_as_array(validator: 'TypeValidator', actual: Type, expected: Type) -> bool:
    """True when `actual` is a `List@(T)` and `expected` is a `T[]` with the same `T`."""
    from sushi_lang.semantics.passes.types.compatibility import types_compatible

    viewed = lent_array(validator, actual)
    return (viewed is not None and isinstance(expected, DynamicArrayType)
            and types_compatible(validator, viewed.base_type, expected.base_type))
