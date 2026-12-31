"""A module of `slir/borrowck/` names a code through `er.ERR`, and the codes that the checks
name are the codes that the gate of the SLIR stage skips (`SLIR_CHECK_CODES`)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from sushi_lang.semantics.slir import borrowck
from sushi_lang.semantics.slir.borrowck import SLIR_CHECK_CODES

_BORROWCK = Path(borrowck.__file__).parent
_CODE = re.compile(r"C[EW][0-9]{4}")

#: The codes that a module names and that are no error of a check, each with the reason.
_NO_ERROR_OF_A_CHECK: dict[str, str] = {}


def _docstrings(tree: ast.AST) -> set[int]:
    """The string constants that stand alone as a statement."""
    return {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}


def _string_codes(tree: ast.AST) -> list[int]:
    docs = _docstrings(tree)
    return [node.lineno for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in docs and _CODE.search(node.value)]


def _registry_codes(tree: ast.AST) -> set[str]:
    return {node.attr for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and getattr(node.value, "attr", getattr(node.value, "id", None)) == "ERR"}


def _trees() -> dict[str, ast.Module]:
    return {path.name: ast.parse(path.read_text()) for path in sorted(_BORROWCK.glob("*.py"))}


def test_no_module_writes_a_code_as_a_string():
    assert [f"{name}:{line}" for name, tree in _trees().items()
            for line in _string_codes(tree)] == []


def test_the_list_of_the_gate_is_what_the_checks_name():
    named = set().union(*(_registry_codes(tree) for name, tree in _trees().items()
                          if name != "__init__.py"))
    assert set(_NO_ERROR_OF_A_CHECK) <= named
    assert named - set(_NO_ERROR_OF_A_CHECK) == SLIR_CHECK_CODES


def test_the_scans_find_a_code():
    tree = ast.parse('"""CE2412 in a docstring."""\nx = "CE2412"\ny = er.ERR.CE2403.code')
    assert _string_codes(tree) == [2]
    assert _registry_codes(tree) == {"CE2403"}
