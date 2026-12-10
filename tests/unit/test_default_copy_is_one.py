"""A default body of a perk has one copy maker (#1476).

An implementation that omits a method with a default gets a copy of the default, with
`Self` replaced by the implementing type, in the unit of the perk (PC18).
`materialize_default_methods` (`semantics/generics/default_methods.py`) is the one place
that makes such a copy, for the four shapes: a concrete implementation, a concrete
instance that a late cut reaches, and the copies of a generic-target and of an
array-target template. A second maker would give a second rule for the copy (its unit,
its template identity, its `Self`).

The scan parses each module under `sushi_lang/` and finds:

- each definition of `materialize_default_methods`: one, in `generics/default_methods.py`;
- each call of it: only from the functions in `MAKERS`;
- each call of `register_defaults` (the default slot of the table): only from the
  functions in `REGISTRARS`;
- each call of `perk_default_template_id`: only from the functions in `IDENTITIES`. The
  copy carries the identity of its default, so that a refused default mutes its copies.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
HOME = "semantics/generics/default_methods.py"

#: (module, qualified function) -> why it may call `materialize_default_methods`.
MAKERS = {
    ("semantics/generics/extensions.py", "monomorphize_perk_impl"):
        "the one cut of a template: the early cut and the cut on a miss",
    ("semantics/semantic_analyzer.py", "SemanticAnalyzer._materialize_written_defaults"):
        "a written concrete implementation, and one that a late cut reaches",
    ("semantics/generics/perk_copies.py", "PerkCopies._cut_written_defaults"):
        "a written implementation on an instance that the typecheck pass reaches late",
}

#: (module, qualified function) -> why it may call `register_defaults`.
REGISTRARS = {
    ("semantics/generics/perk_copies.py", "PerkCopies.__call__"):
        "the cut on a miss registers the copy and its defaults together",
    ("semantics/generics/perk_copies.py", "PerkCopies._cut_written_defaults"):
        "the cut on a miss of the defaults of a written implementation",
    ("semantics/semantic_analyzer.py", "SemanticAnalyzer._register_defaults"):
        "the analyzer registers each block that it places",
}

#: (module, qualified function) -> why it may call `perk_default_template_id`.
IDENTITIES = {
    ("semantics/generics/default_methods.py", "_copy"): "the identity that a copy carries",
    ("semantics/shir/lookup.py", "DeclLookup.template_of"):
        "the identity of the default body as written",
    ("semantics/passes/types/templates.py", "check_default_bodies"):
        "the identity that the check at the perk refuses",
}


class _Scan(ast.NodeVisitor):
    def __init__(self, module: str) -> None:
        self.module = module
        self.scope: list[str] = []
        self.defined: list[tuple[str, str]] = []
        self.calls: list[tuple[str, str, str, int]] = []

    def _function(self) -> str:
        return ".".join(self.scope)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if node.name == "materialize_default_methods":
            self.defined.append((self.module, self._function()))
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        name = (func.id if isinstance(func, ast.Name)
                else func.attr if isinstance(func, ast.Attribute) else None)
        if name in ("materialize_default_methods", "register_defaults",
                    "perk_default_template_id"):
            self.calls.append((name, self.module, self._function(), node.lineno))
        self.generic_visit(node)


def _scan() -> _Scan:
    total = _Scan("")
    for path in sorted(ROOT.rglob("*.py")):
        scan = _Scan(path.relative_to(ROOT).as_posix())
        scan.visit(ast.parse(path.read_text(encoding="utf-8")))
        total.defined += scan.defined
        total.calls += scan.calls
    return total


def _callers(name: str) -> set[tuple[str, str]]:
    return {(module, function) for called, module, function, _line in _scan().calls
            if called == name}


def test_one_definition_of_the_maker():
    assert _scan().defined == [(HOME, "")], _scan().defined


def test_only_the_makers_call_the_maker():
    assert _callers("materialize_default_methods") == set(MAKERS)


def test_only_the_registrars_fill_the_default_slot():
    assert _callers("register_defaults") == set(REGISTRARS)


def test_only_the_identities_name_a_default():
    assert _callers("perk_default_template_id") == set(IDENTITIES)
