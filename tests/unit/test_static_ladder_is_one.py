"""One function owns the order of the user-method ladder, the static ladder included (#1499).

A call `Type.name(...)` and the helps of CE2008 ("is a static method") and CE2102 ("is an
instance method here") ask which rung answers: the perk rung first, then the extension
rungs. When the call wrote the order a second time, the help could tell the user
something that the call does not do. `resolve_method` (`passes/types/calls/methods.py`) is
the one function that asks the perk rung and then an extension rung. The arm of a static
call gives it the call-site form of the extension rung.

The scan parses each module of the typecheck pass and finds each function that calls both
a perk rung and an extension rung (`resolve_extension_method` or `resolve_user_method`).
The perk rung has four spellings: `x.perk_impl_table.get_method`, `x.perk_impls.get_method`
(the table of `validator.tables`), `get_method` on a local name that holds one of the
two, and `perk_rung` (the rung with the reach of a written call, #1522).
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
TYPES_PASS = ROOT / "semantics" / "passes" / "types"
LADDER = ("semantics/passes/types/calls/methods.py", "resolve_method")
STATIC_CALL = ("semantics/passes/types/visit/calls.py", "_check_static_of")
EXTENSION_RUNGS = ("resolve_extension_method", "resolve_user_method")


PERK_TABLES = ("perk_impl_table", "perk_impls")


def _names_a_perk_table(value: ast.AST) -> bool:
    return isinstance(value, ast.Attribute) and value.attr in PERK_TABLES


def _perk_table_locals(node: ast.AST) -> set[str]:
    """The local names that the function binds to a perk table (`table = v.perk_impl_table`)."""
    return {target.id for each in ast.walk(node)
            if isinstance(each, ast.Assign) and _names_a_perk_table(each.value)
            for target in each.targets if isinstance(target, ast.Name)}


def _called(node: ast.AST) -> set[str]:
    names = set()
    tables = _perk_table_locals(node)
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        if isinstance(func, ast.Name):
            names.add(func.id)
            if func.id == "perk_rung":
                names.add("perk_impl_table.get_method")
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
            if func.attr == "get_method" and (
                    _names_a_perk_table(func.value)
                    or (isinstance(func.value, ast.Name) and func.value.id in tables)):
                names.add("perk_impl_table.get_method")
    return names


def _functions() -> dict[tuple[str, str], set[str]]:
    found = {}
    for path in sorted(TYPES_PASS.rglob("*.py")):
        module = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found[(module, node.name)] = _called(node)
    return found


def _ladders() -> set[tuple[str, str]]:
    return {key for key, called in _functions().items()
            if "perk_impl_table.get_method" in called
            and any(rung in called for rung in EXTENSION_RUNGS)}


def test_one_function_writes_the_order_of_the_rungs():
    assert _ladders() == {LADDER}, sorted(_ladders())


def test_the_static_call_asks_the_ladder():
    called = _functions()[STATIC_CALL]
    assert "resolve_method" in called, "the static call does not ask the one ladder"
    assert "get_method" not in called, "the static call asks the perk rung itself"
