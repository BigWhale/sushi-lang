"""One helper gives the base key of the perk templates that can cover a type (#1500).

A `T[]` is covered by the templates of the array base key (`extend@(T) T[] with P`), and an
instance of a generic type by the templates of its generic base. `providing_perk` read only
the generic base while `_template_method` read the array base key first, so the two
answered the question "which template gives this type the method?" in two ways.
`template_base` (`semantics/generics/perk_copies.py`) is the one helper: it gives the key
and the type arguments.

The scan parses each module under `sushi_lang/` and finds each function that reads the
perk templates of a key (`.templates(...)`). Such a function must not read the key of a
type itself, in any spelling: no `generic_base`, no `generic_base_of`, no
`element_base_key`, no `ARRAY_BASE_KEY` and no `ITERATOR_BASE_KEY`.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
HOME = ("semantics/generics/perk_copies.py", "template_base")
TABLE_READERS = {
    ("semantics/passes/collect/perks.py", "providing_perk"),
    ("semantics/passes/collect/perks.py", "_template_method"),
}


KEY_SPELLINGS = frozenset({
    "generic_base", "generic_base_of", "element_base_key", "ARRAY_BASE_KEY",
    "ITERATOR_BASE_KEY",
})


def _reads_a_key(node: ast.AST) -> bool:
    for each in ast.walk(node):
        if isinstance(each, ast.Attribute) and each.attr in KEY_SPELLINGS:
            return True
        if isinstance(each, ast.Constant) and each.value in KEY_SPELLINGS:
            return True
        if isinstance(each, ast.Name) and each.id in KEY_SPELLINGS:
            return True
    return False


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


def test_no_reader_of_the_templates_reads_the_key_itself():
    offenders = sorted(key for key, node in _functions().items()
                       if _calls(node, "templates") and _reads_a_key(node))
    assert not offenders, offenders


def test_the_table_readers_ask_the_one_helper():
    functions = _functions()
    missing = sorted(key for key in TABLE_READERS
                     if not _calls(functions[key], "template_base"))
    assert not missing, missing


def test_the_helper_reads_the_element_base_key():
    assert _calls(_functions()[HOME], "element_base_key"), (
        "the helper does not give the array base key")
