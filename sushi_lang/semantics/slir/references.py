"""The symbols that one SLIR function refers to: the callee of each direct call, each
function value, each unit `var` and the `next` function of each iterator.

The walk goes through each SLIR node of the function, and through the functions that
lowering cut from its lambdas. It does not go into a type or a span.
"""
from __future__ import annotations

from dataclasses import fields

from sushi_lang.semantics.slir.constants import FnRef
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.places import Global
from sushi_lang.semantics.slir.rvalues import IterNew
from sushi_lang.semantics.slir.statements import Direct

_PACKAGE = "sushi_lang.semantics.slir."


# A field that holds no symbol: the walk does not go into it.
_NO_SYMBOL = frozenset({"locals", "span", "loc", "ty", "params", "entry", "environment"})


_FIELDS: dict[type, tuple[str, ...]] = {}


def _node_fields(cls: type) -> tuple[str, ...]:
    """The fields of a SLIR node class that can hold a symbol, or none for a class outside
    SLIR."""
    known = _FIELDS.get(cls)
    if known is None:
        known = ()
        if cls.__module__.startswith(_PACKAGE) and hasattr(cls, "__dataclass_fields__"):
            known = tuple(f.name for f in fields(cls) if f.name not in _NO_SYMBOL)
        _FIELDS[cls] = known
    return known


def referenced_symbols(function: SlirFunction) -> frozenset[str]:
    """Each symbol that `function` refers to, its own symbol not included."""
    found: set[str] = set()
    stack: list[object] = [function]
    while stack:
        node = stack.pop()
        if isinstance(node, tuple):
            stack.extend(node)
            continue
        if isinstance(node, (Direct, FnRef, Global)):
            found.add(node.symbol)
        elif isinstance(node, IterNew):
            found.add(node.next_symbol)
        stack.extend(getattr(node, name) for name in _node_fields(type(node)))
    found.discard(function.symbol)
    return frozenset(found)
