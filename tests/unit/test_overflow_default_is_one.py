"""The default overflow mode has one home: `OverflowMode.DEFAULT` (#1450).

The default was `OverflowMode.TRAP`, written in six places: the CLI, the analyzer, SLIR
lowering (two), the cache and the codegen. A change of the default had to find all six.
Now each place reads `OverflowMode.DEFAULT`, and this scan refuses a member of the mode
(`TRAP` or `WRAP`, with or without `.value`) as a parameter default or as the value of an
assignment anywhere in `sushi_lang/` other than `semantics/overflow_mode.py`. A comparison
and a call argument stay allowed.
"""
from __future__ import annotations

import ast
from pathlib import Path

from sushi_lang.semantics.overflow_mode import OverflowMode

SOURCE_ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
HOME = SOURCE_ROOT / "semantics" / "overflow_mode.py"
MEMBERS = frozenset({"TRAP", "WRAP"})


def _is_member(node: ast.AST | None) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "value":
        node = node.value
    return (isinstance(node, ast.Attribute) and node.attr in MEMBERS
            and isinstance(node.value, ast.Name) and node.value.id == "OverflowMode")


def _defaults(tree: ast.AST) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            values = [*node.args.defaults, *node.args.kw_defaults]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            values = [node.value]
        else:
            continue
        lines += [value.lineno for value in values if _is_member(value)]
    return lines


def test_the_default_is_an_alias_of_one_member():
    assert OverflowMode.DEFAULT in (OverflowMode.TRAP, OverflowMode.WRAP)
    assert [mode.value for mode in OverflowMode] == ["trap", "wrap"]


def test_no_other_place_writes_a_default_mode():
    found = {}
    for path in sorted(SOURCE_ROOT.rglob("*.py")):
        if path == HOME:
            continue
        lines = _defaults(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if lines:
            found[str(path.relative_to(SOURCE_ROOT))] = lines
    assert not found, (
        f"a default overflow mode outside overflow_mode.py: {found}; read "
        f"OverflowMode.DEFAULT")
