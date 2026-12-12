"""The type parameters in scope at a signature position do not include those of a sibling
method (#1510).

`TypeSite.type_param_names` (`semantics/ast_walk.py`) gives the leak rule (CE3009) the
names that it skips. A type parameter of one method of an implementation is not in scope
in a different method, so a sibling method that names a private struct with the same name
still leaks. CE4010 refuses a method type parameter in an implementation today, so no
fixture can show it; this scan reads the source.
"""
from __future__ import annotations

import ast
from pathlib import Path

AST_WALK = Path(__file__).resolve().parents[2] / "sushi_lang" / "semantics" / "ast_walk.py"


def _property() -> ast.FunctionDef:
    tree = ast.parse(AST_WALK.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "TypeSite":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "type_param_names":
                    return item
    raise AssertionError("TypeSite.type_param_names is not in ast_walk.py")


def test_the_scope_reads_no_sibling_method():
    calls = [node for node in ast.walk(_property()) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id == "declared_type_params"]
    assert calls, "type_param_names does not read the one walk of type parameters"
    for call in calls:
        keywords = {kw.arg: kw.value for kw in call.keywords}
        value = keywords.get("methods")
        assert isinstance(value, ast.Constant) and value.value is False, (
            "type_param_names reads the type parameters of every method of the declaration")
