"""The parts of a tuple literal that a `match` reads in place (ruling 3 of
docs/design/tuples.md, docs/design/ir.md 8.9).

The `borrow` pass gives each of these parts a root of its own, and SLIR lowering reads each
of them where it is. The two read this one rule, so they agree on the root of each binder.
"""
from __future__ import annotations

from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s


def in_place_parts(match: s.Match) -> tuple[e.ShirExpr, ...]:
    """The parts of the tuple literal that `match` reads: a tuple literal builds no tuple,
    for Copy parts and Move parts alike. Empty for any other scrutinee."""
    scrutinee = match.scrutinee
    return tuple(scrutinee.parts) if isinstance(scrutinee, e.TupleInit) else ()
