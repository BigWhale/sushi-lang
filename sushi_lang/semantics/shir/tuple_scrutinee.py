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
from sushi_lang.semantics.shir.ids import ShirId
from sushi_lang.semantics.shir.walk import walk
from sushi_lang.semantics.typesys import BorrowMode

Part = Union[e.ShirExpr, tuple['Part', ...]]
"""A part of an in-place tuple literal: a leaf, which is a root of its own, or a nested
tuple literal that builds no tuple, as the tuple of its own parts."""

Item = Union[p.ShirPattern, p.PatBinding]


def in_place_parts(match: s.Match) -> tuple[Part, ...]:
    """The parts of the tuple literal that `match` reads: a tuple literal builds no tuple,
    for Copy parts and Move parts alike, at each depth. Empty for any other scrutinee."""
    scrutinee = match.scrutinee
    return _parts(scrutinee) if isinstance(scrutinee, e.TupleInit) else ()


def _parts(literal: e.TupleInit) -> tuple[Part, ...]:
    return tuple(_parts(part) if isinstance(part, e.TupleInit) else part
                 for part in literal.parts)


def whole_binders(match: s.Match) -> list[tuple[p.PatBinding, e.TupleInit]]:
    """Each binder of `match` at a position whose part of the scrutinee is a nested tuple
    literal, with that literal. No tuple exists there, so such a binder is CE2445."""
    found: list[tuple[p.PatBinding, e.TupleInit]] = []
    if isinstance(match.scrutinee, e.TupleInit):
        for arm in match.arms:
            _whole(match.scrutinee, arm.pattern, found, top=True)
    return found


def _whole(literal: e.TupleInit, item: Item,
           found: list[tuple[p.PatBinding, e.TupleInit]], *, top: bool) -> None:
    for alt in item.alternatives if isinstance(item, p.Or) else [item]:
        if isinstance(alt, p.PatBinding) and not top:
            if not any(seen.local == alt.local for seen, _literal in found):
                found.append((alt, literal))
        elif isinstance(alt, p.Tuple):
            for part, element in zip(literal.parts, alt.elements, strict=False):
                if isinstance(part, e.TupleInit):
                    _whole(part, element, found, top=False)
        elif isinstance(alt, p.Or):
            _whole(literal, alt, found, top=top)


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


def written_leaves(match: s.Match) -> frozenset[ShirId]:
    """The leaves of the tuple literal of `match` that a `poke` binder of an arm points into.
    The match reads such a leaf where it is, also when its type is plain. It reads any other
    plain leaf at its position."""
    parts = in_place_parts(match)
    return frozenset(leaf.shir_id for arm in match.arms
                     for leaf, items in leaf_items(parts, arm.pattern)
                     if any(_holds_a_poke(item) for item, _holder in items))


def _holds_a_poke(item: Item) -> bool:
    return any(isinstance(node, p.PatBinding) and isinstance(node.by, s.Ref)
               and node.by.mode is BorrowMode.POKE for _path, node in walk(item, ""))


def _collect(part: Part, item: Item, found: dict[int, list[tuple[Item, Span]]],
             holder: Optional[Span]) -> None:
    if not isinstance(part, tuple):
        if holder is not None:
            found.setdefault(id(part), []).append((item, holder))
        return
    for alt in item.alternatives if isinstance(item, p.Or) else [item]:
        if isinstance(alt, p.Tuple):
            for inner, element in zip(part, alt.elements, strict=False):
                _collect(inner, element, found, alt.loc)
        elif isinstance(alt, p.Or):
            _collect(part, alt, found, holder)


def in_place_literals(match: s.Match) -> list[e.TupleInit]:
    """The tuple literals of the scrutinee of `match` that build no tuple: the scrutinee
    and each nested literal that `in_place_parts` reads as the tuple of its parts."""
    scrutinee = match.scrutinee
    if not isinstance(scrutinee, e.TupleInit):
        return []
    return list(_literals(scrutinee, _parts(scrutinee)))


def _literals(literal: e.TupleInit, parts: tuple[Part, ...]):
    yield literal
    for expr, part in zip(literal.parts, parts, strict=True):
        if isinstance(part, tuple) and isinstance(expr, e.TupleInit):
            yield from _literals(expr, part)
