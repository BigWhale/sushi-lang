"""Gate: each walk of the checks on SLIR (`slir/borrowck/`) has one row for each SLIR
statement class and each SLIR terminator class, and no default.

A walk with no row for a class would read it as "changes nothing, reads nothing, moves
nothing", which is not sound. A class that does nothing in a walk has the row `nothing`,
and a class with no row is an internal error (`rows.row_of`). The tests read Python objects
and Python source with `ast`; they do not run the compiler.
"""
from __future__ import annotations

import ast
import typing
from pathlib import Path

import pytest

from sushi_lang.internals.errors import InternalCompilerError
from sushi_lang.semantics.slir import borrowck
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck import liveness, moves, touches, views
from sushi_lang.semantics.slir.borrowck.rows import row_of

KINDS = {*typing.get_args(st.SlirStatement), *typing.get_args(tm.SlirTerminator)}

#: Each walk: its module, its table and the function that asks the table.
WALKS = {
    "TOUCHES": (touches, "touches"),
    "KILLS": (liveness, "killed_by"),
    "USES": (liveness, "uses"),
    "WRITES_THROUGH": (liveness, "written_through_address"),
    "MOVES": (moves, "through"),
    "FACTS": (views, "_apply"),
    "WRITTEN": (views, "_through_the_view"),
}


@pytest.mark.parametrize("name", WALKS)
def test_one_row_for_each_class(name):
    module, _ = WALKS[name]
    assert set(getattr(module, name)) == KINDS


@pytest.mark.parametrize("name", WALKS)
def test_the_walk_asks_its_table(name):
    module, function = WALKS[name]
    tree = ast.parse(Path(module.__file__).read_text())
    [walk] = [node for node in ast.walk(tree)
              if isinstance(node, ast.FunctionDef) and node.name == function]
    asked = [call.args[0].id for call in ast.walk(walk) if isinstance(call, ast.Call)
             and isinstance(call.func, ast.Name) and call.func.id == "row_of"
             and isinstance(call.args[0], ast.Name)]
    assert set(asked) == {name}


def test_each_table_of_the_checks_is_a_walk_of_this_gate():
    asked = {call.args[0].id
             for path in Path(borrowck.__file__).parent.glob("*.py")
             for call in ast.walk(ast.parse(path.read_text())) if isinstance(call, ast.Call)
             and isinstance(call.func, ast.Name) and call.func.id == "row_of"
             and isinstance(call.args[0], ast.Name)}
    assert asked == set(WALKS)


class _NewKind:
    span = None


@pytest.mark.parametrize("name", WALKS)
def test_a_class_with_no_row_is_an_internal_error(name):
    module, _ = WALKS[name]
    with pytest.raises(InternalCompilerError, match="_NewKind"):
        row_of(getattr(module, name), _NewKind(), name)
