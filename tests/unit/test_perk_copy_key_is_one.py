"""The key of the copy of a perk template for one type has one derivation.

`perk_copy_key` (`semantics/generics/extension_targets.py`) is the key that the growth rule
reads (CE0151) and that the copy of a method carries as its `instance_key`. Four sites
derived the type part of the key themselves (`perk_type_name(t) or str(t)`, or a name that
the caller had derived), so a fifth site could derive it in another way and the chain of a
copy would break. The key now takes the type, and the helper derives the name. Two sites
make a key: the copy of a written method and the copy of a default (#1524); every other
reader reads the `instance_key` of the copy.

The scan parses each module under `sushi_lang/` and finds each function that calls
`perk_copy_key`. No such function derives the name of the type itself.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
HOME = ("semantics/generics/extension_targets.py", "perk_copy_key")


def _calls(node: ast.AST, name: str) -> bool:
    for each in ast.walk(node):
        if isinstance(each, ast.Call):
            func = each.func
            if (isinstance(func, ast.Name) and func.id == name) or (
                    isinstance(func, ast.Attribute) and func.attr == name):
                return True
    return False


def _functions() -> dict[tuple[str, str], ast.AST]:
    found = {}
    for path in sorted(ROOT.rglob("*.py")):
        module = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found[(module, node.name)] = node
    return found


def test_the_scan_sees_the_sites():
    callers = [key for key, node in _functions().items() if _calls(node, "perk_copy_key")]
    assert len(callers) >= 2, callers


def test_no_site_derives_the_name_of_the_type():
    offenders = sorted(key for key, node in _functions().items()
                       if _calls(node, "perk_copy_key") and _calls(node, "perk_type_name"))
    assert not offenders, offenders


def test_the_key_derives_the_name_of_the_type():
    assert _calls(_functions()[HOME], "perk_type_name")
