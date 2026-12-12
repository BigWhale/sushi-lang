"""The words of a superperk site are chosen in one place (#1502).

A superperk (`perk Loud: Named`) is a `ConstraintSite` of the kind "perk", beside the
constraints of a type parameter. CE4011 (the use-site rule) and CE3010 (the leak rule)
each wrote their own branch on that kind to choose their words. `ConstraintSite`
(`semantics/ast_walk.py`) holds the words of each rule, and no reader of the sites
compares the kind to "perk".
"""
from __future__ import annotations

import ast
from pathlib import Path

from sushi_lang.semantics.ast_walk import SUPERPERK_KIND, ConstraintSite

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
HOME = "semantics/ast_walk.py"


def _compares_kind_to_perk(tree: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        parts = [node.left, *node.comparators]
        if (any(isinstance(p, ast.Attribute) and p.attr == "kind" for p in parts)
                and any(isinstance(p, ast.Constant) and p.value == "perk" for p in parts)):
            lines.append(node.lineno)
    return lines


def _calls_the_walk(node: ast.AST) -> bool:
    return any(isinstance(each, ast.Call) and isinstance(each.func, ast.Name)
               and each.func.id == "signature_constraints" for each in ast.walk(node))


def _site_readers() -> dict[str, ast.AST]:
    """Each function outside the home that walks the sites (`signature_constraints`)."""
    readers = {}
    for path in sorted(ROOT.rglob("*.py")):
        module = path.relative_to(ROOT).as_posix()
        if module == HOME:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _calls_the_walk(node):
                readers[f"{module}:{node.name}"] = node
    return readers


def test_the_scan_sees_the_two_rules():
    modules = {reader.split(":")[0] for reader in _site_readers()}
    assert {"semantics/visibility.py",
            "semantics/passes/types/public_signatures.py"} <= modules


def test_no_reader_of_the_sites_chooses_the_superperk_words():
    offenders = {reader: lines for reader, tree in _site_readers().items()
                 if (lines := _compares_kind_to_perk(tree))}
    assert not offenders, offenders


def test_the_site_holds_the_words_of_each_rule():
    superperk = ConstraintSite(SUPERPERK_KIND, None, "Named", None)  # type: ignore[arg-type]
    constraint = ConstraintSite("function", None, "Named", None)  # type: ignore[arg-type]
    assert (superperk.use_action, superperk.leak_relation) == (
        "name as a superperk", "extends")
    assert (constraint.use_action, constraint.leak_relation) == (
        "constrain a type parameter with", "constrains a type parameter with")
