"""What a use does (`MoveFault.how`) is a member of `Use`. A comparison with a string is a
branch that a wrong spelling turns off with no error."""
from __future__ import annotations

import ast
import typing
from pathlib import Path

from sushi_lang.semantics.slir.borrowck import moves
from sushi_lang.semantics.slir.borrowck.moves import MoveFault, Use

_BORROWCK = Path(moves.__file__).parent


def _reads_how(side: ast.AST) -> bool:
    return isinstance(side, ast.Attribute) and side.attr == "how"


def _holds_a_string(side: ast.AST) -> bool:
    return any(isinstance(node, ast.Constant) and isinstance(node.value, str)
               for node in ast.walk(side))


def _string_comparisons(tree: ast.AST) -> list[int]:
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Compare)
            and any(map(_reads_how, (node.left, *node.comparators)))
            and any(map(_holds_a_string, (node.left, *node.comparators)))]


def test_how_has_the_type_use():
    assert typing.get_type_hints(MoveFault)["how"] is Use


def test_no_code_compares_how_with_a_string():
    assert [f"{path.name}:{line}" for path in sorted(_BORROWCK.glob("*.py"))
            for line in _string_comparisons(ast.parse(path.read_text()))] == []


def test_the_scan_finds_a_string():
    assert _string_comparisons(ast.parse(
        "a.how == 'read'\n'read' != a.how\na.how in ('read', 'taken')\na.how is Use.READ")) == [
            1, 2, 3]
