"""The walk that finds the `var`s that a body can change knows each node of a body (#1608).

The summary may never miss a change. `READERS` holds the nodes that add a change or a call,
and `PASSED_THROUGH` the nodes that add nothing themselves. A new node must join one of the
two sets.
"""
from __future__ import annotations

import typing

from sushi_lang.semantics import ast as a
from sushi_lang.semantics.method_effects import METHOD_EFFECTS
from sushi_lang.semantics.passes.var_change_facts import PASSED_THROUGH, READERS

#: The parts of a body that are no statement and no expression.
PARTS = {a.Block, a.MatchArm, a.ArrayElement}


def _body_nodes() -> set[type]:
    statements = {cls for cls in vars(a).values()
                  if isinstance(cls, type) and issubclass(cls, a.Stmt) and cls is not a.Stmt}
    return statements | set(typing.get_args(a.Expr)) | PARTS


def test_each_node_of_a_body_is_in_one_set():
    assert _body_nodes() == set(READERS) | PASSED_THROUGH
    assert not set(READERS) & PASSED_THROUGH


def test_each_method_that_drops_or_gives_a_held_value_changes_its_receiver():
    wrong = [name for name, effect in METHOD_EFFECTS.items()
             if (effect.drops_held or effect.gives_held) and not effect.mutates]
    assert wrong == []
