"""A bare name in an extension target is a type or a declared parameter: one rule (#1442).

`reject_undeclared_target_names` in `generics/extension_targets.py` is the one place of
the rule. Each collector path that judges a target (the extension path, the array and
iterator path, the perk-implementation path and its array path) asks it before the
bound check, so no path can make a template out of a misspelled name. A text scan of
`sushi_lang/`: it does not start the compiler.
"""
from __future__ import annotations

import ast
from pathlib import Path

SUSHI_LANG = Path(__file__).resolve().parents[2] / "sushi_lang"
RULE = "reject_undeclared_target_names"
BOUND = "reject_bound_on_type"
HOME = Path("semantics/generics/extension_targets.py")
COLLECTORS = {Path("semantics/passes/collect/functions.py"),
              Path("semantics/passes/collect/perks.py")}


def _modules():
    for path in sorted(SUSHI_LANG.rglob("*.py")):
        yield path.relative_to(SUSHI_LANG), ast.parse(path.read_text(encoding="utf-8"))


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    return [call for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == name]


def test_the_rule_has_one_definition():
    homes = [path for path, tree in _modules() for node in ast.walk(tree)
             if isinstance(node, ast.FunctionDef) and node.name == RULE]
    assert homes == [HOME]


def test_every_target_path_asks_the_rule_before_the_bound_check():
    paths = 0
    offenders = []
    for path, tree in _modules():
        for func in ast.walk(tree):
            if not isinstance(func, ast.FunctionDef) or func.name in (RULE, BOUND):
                continue
            bounds = _calls(func, BOUND)
            if not bounds:
                continue
            paths += 1
            rules = _calls(func, RULE)
            if not rules or min(c.lineno for c in rules) > min(c.lineno for c in bounds):
                offenders.append(f"{path}:{func.lineno} {func.name}")
    assert offenders == [], "these paths do not ask the rule first:\n" + "\n".join(offenders)
    assert paths >= 4, "the extension, element, perk and perk-array paths"


def test_both_collectors_ask_the_rule():
    callers = {path for path, tree in _modules() if _calls(tree, RULE)}
    assert COLLECTORS <= callers
