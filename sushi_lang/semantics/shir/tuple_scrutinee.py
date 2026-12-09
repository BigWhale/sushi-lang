"""The parts of a tuple literal that a `match` reads in place (ruling 3 of
docs/design/tuples.md, docs/design/ir.md 8.9).

A tuple literal builds no tuple at any depth, so the roots are the LEAVES of the literal.
The `borrow` pass gives each leaf a root of its own, SLIR lowering reads each leaf where it
is, and the `typecheck` pass and the ownership check read the same leaves. All of them read
this one rule, so they agree on the root of each binder.
"""
from __future__ import annotations

from typing import Optional, Union

from sushi_lang.internals.report import Span
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import patterns as p
from sushi_lang.semantics.shir import stmts as s

Part = Union[e.ShirExpr, tuple['Part', ...]]
"""A part of an in-place tuple literal: a leaf, which is a root of its own, or a nested
tuple literal that builds no tuple, as the tuple of its own parts."""

Item = Union[p.ShirPattern, p.PatBinding]


def in_place_parts(match: s.Match) -> tuple[Part, ...]:
    """The parts of the tuple literal that `match` reads: a tuple literal builds no tuple,
    for Copy parts and Move parts alike, at each depth. A nested tuple literal that an arm
    binds whole is a leaf: the binder needs a tuple, so the match builds that part as a
    temporary. Empty for any other scrutinee."""
    scrutinee = match.scrutinee
    if not isinstance(scrutinee, e.TupleInit):
        return ()
    return _parts(scrutinee, [arm.pattern for arm in match.arms])


def _parts(literal: e.TupleInit, items: list[Item]) -> tuple[Part, ...]:
    """The parts of `literal`, given the items of the patterns at its position."""
    parts: list[Part] = []
    for index, part in enumerate(literal.parts):
        inner = _elements_at(items, index)
        if isinstance(part, e.TupleInit) and not _binds_whole(inner):
            parts.append(_parts(part, inner))
        else:
            parts.append(part)
    return tuple(parts)


def _elements_at(items: list[Item], index: int) -> list[Item]:
    """The items at element `index` of each tuple pattern among `items` and their
    alternatives of `|`."""
    found: list[Item] = []
    for item in items:
        for alt in item.alternatives if isinstance(item, p.Or) else [item]:
            if isinstance(alt, p.Tuple) and index < len(alt.elements):
                found.append(alt.elements[index])
            elif isinstance(alt, p.Or):
                found += _elements_at([alt], index)
    return found


def _binds_whole(items: list[Item]) -> bool:
    """Does one of `items`, or an alternative of it, bind its position whole?"""
    return any(isinstance(alt, p.PatBinding)
               for item in items
               for alt in (item.alternatives if isinstance(item, p.Or) else [item]))


def leaf_items(parts: tuple[Part, ...], pattern: Item
               ) -> list[tuple[e.ShirExpr, list[tuple[Item, Span]]]]:
    """Each leaf of `parts`, in source order, with the items of `pattern` at its path: one
    for each alternative of `|` that has a tuple pattern there, each with the span of the
    tuple pattern that holds it. `_` at a nested part gives its leaves no item, and so does
    an item of the wrong shape, which the typecheck pass reports."""
    found: dict[int, list[tuple[Item, Span]]] = {}
    _collect(parts, pattern, found, None)
    return [(leaf, found.get(id(leaf), [])) for leaf in leaves(parts)]


def _leaves(part: Part):
    if isinstance(part, tuple):
        for inner in part:
            yield from _leaves(inner)
    else:
        yield part


def leaves(parts: tuple[Part, ...]) -> list[e.ShirExpr]:
    """The leaves of `parts`, in source order: the roots that the match reads."""
    return list(_leaves(parts))


def _collect(part: Part, item: Item, found: dict[int, list[tuple[Item, Span]]],
             holder: Optional[Span]) -> None:
    if not isinstance(part, tuple):
        if holder is not None:
            found.setdefault(id(part), []).append((item, holder))
        return
    for alt in item.alternatives if isinstance(item, p.Or) else [item]:
        if isinstance(alt, p.Tuple):
            for inner, element in zip(part, alt.elements):
                _collect(inner, element, found, alt.loc)
        elif isinstance(alt, p.Or):
            _collect(part, alt, found, holder)


def in_place_literals(match: s.Match) -> list[e.TupleInit]:
    """The tuple literals of the scrutinee of `match` that build no tuple: the scrutinee
    and each nested literal that `in_place_parts` reads as the tuple of its parts."""
    parts = in_place_parts(match)
    return list(_literals(match.scrutinee, parts)) if parts else []


def _literals(literal: e.TupleInit, parts: tuple[Part, ...]):
    yield literal
    for expr, part in zip(literal.parts, parts, strict=True):
        if isinstance(part, tuple):
            yield from _literals(expr, part)
