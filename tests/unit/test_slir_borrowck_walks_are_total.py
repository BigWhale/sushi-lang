"""Gate: each walk of the checks on SLIR (`slir/borrowck/`) and the dataflow of the verifier
(`verify_flow.Flow`) have one row for each SLIR statement class and each SLIR terminator
class, and no default. `successors` has one row for each terminator class, and `operands_of`,
`written_place` and the locals that a statement names (`verify_flow._named`) one row for each
statement class.

A walk with no row for a class would read it as "changes nothing, reads nothing, moves
nothing", which is not sound. A class that does nothing in a walk has the row `nothing`,
and a class with no row is an internal error (`rows.row_of`). The tests read Python objects
and Python source with `ast`; they do not run the compiler.
"""
from __future__ import annotations

import ast
import typing
from pathlib import Path
from types import SimpleNamespace

import pytest

from sushi_lang.internals.errors import InternalCompilerError
from sushi_lang.semantics import slir
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir import liveness, verify_flow, verify_loans, verify_regions
from sushi_lang.semantics.slir.borrowck import (
    destroys, moves, provenance, storage, summary, touches, views)
from sushi_lang.semantics.slir.ids import BlockId
from sushi_lang.semantics.slir.rows import row_of

STATEMENTS = set(typing.get_args(st.SlirStatement))
TERMINATORS = set(typing.get_args(tm.SlirTerminator))

#: Each walk: its table, its module and the function that asks the table.
WALKS = {
    "TOUCHES": (touches, "touches"),
    "KILLS": (liveness, "killed_by"),
    "USES": (liveness, "uses"),
    "WRITES_THROUGH": (liveness, "written_through_address"),
    "MOVES": (moves, "through"),
    "CALLS": (destroys, "call_of"),
    "ASKS": (summary, "_question"),
    "FACTS": (views, "_apply"),
    "POINTS": (storage, "_points"),
    "GIVES": (storage, "_given"),
    "STEPS": (provenance, "step"),
    "PROVENANCE": (provenance, "given"),
    "ITERATORS": (provenance, "_of_an_aggregate"),
    "WRITTEN": (views, "_through_the_view"),
    "FLOW": (verify_flow, "through"),
    "SUCCESSORS": (tm, "successors"),
    "OPERANDS": (st, "operands_of"),
    "WRITES": (st, "written_place"),
    "NAMES": (verify_flow, "_named"),
    "USED": (verify_regions, "_uses"),
    "LOANS": (verify_loans, "check_loans"),
    "SOURCES": (verify_loans, "sources"),
}

#: The classes that a walk gets, where it does not get a statement and a terminator.
KINDS = {"SUCCESSORS": TERMINATORS, "OPERANDS": STATEMENTS, "WRITES": STATEMENTS,
         "NAMES": STATEMENTS,
         "SOURCES": set(typing.get_args(r.Rvalue)) | set(typing.get_args(st.SlirCallee)),
         "GIVES": set(typing.get_args(r.Rvalue)) | set(typing.get_args(st.SlirCallee)),
         "PROVENANCE": set(typing.get_args(r.Rvalue)) | set(typing.get_args(st.SlirCallee)),
         "ITERATORS": set(typing.get_args(r.IterSource)),
         "ASKS": set(typing.get_args(st.SlirCallee)) | {r.IterNew}}


@pytest.mark.parametrize("name", WALKS)
def test_one_row_for_each_class(name):
    module, _ = WALKS[name]
    assert set(getattr(module, name)) == KINDS.get(name, STATEMENTS | TERMINATORS)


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


def test_each_table_of_slir_is_a_walk_of_this_gate():
    asked = {call.args[0].id
             for path in Path(slir.__file__).parent.rglob("*.py")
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


def _flow(statements, terminator):
    block = SimpleNamespace(statements=statements, terminator=terminator)
    return verify_flow.Flow(check=None).through(block, {})


def _live(statements, terminator):
    block = SimpleNamespace(id=BlockId(0), statements=statements, terminator=terminator)
    check = SimpleNamespace(function=SimpleNamespace(blocks=(block,), locals=()), blocks={block.id: block})
    return verify_flow._live_plain(check, frozenset())


@pytest.mark.parametrize("ask", [
    lambda: verify_flow.successors(_NewKind()),
    lambda: st.operands_of(_NewKind()),
    lambda: _flow([_NewKind()], tm.Unreachable(None)),
    lambda: _flow([], _NewKind()),
    lambda: st.written_place(_NewKind()),
    lambda: list(verify_flow._named(_NewKind())),
    lambda: _live([_NewKind()], tm.Unreachable(None)),
    lambda: _live([], _NewKind()),
    lambda: list(verify_regions._uses(_NewKind())),
    lambda: verify_regions._written(_NewKind()),
], ids=["successors", "operands_of", "flow of a statement", "flow of a terminator",
        "written_place", "the names of a statement", "the live locals before a statement",
        "the live locals before a terminator", "the uses of an address local",
        "the local that a statement writes"])
def test_a_shared_helper_has_no_default(ask):
    with pytest.raises(InternalCompilerError, match="_NewKind"):
        ask()
