"""What a view of a value reads is ONE function, `loans_of`, in
`sushi_lang/semantics/passes/borrow/loans.py`: one arm for each SHIR expression class
(`LOAN_ARMS`). Each place where a view starts gives the answer of `loans_of` to
`record_loans`, and builds no owner set by itself.

The tests read Python objects and Python source with `ast`. They do not run the compiler.
"""
from __future__ import annotations

import ast
import typing
from pathlib import Path

from sushi_lang.semantics.passes.borrow import kinds
from sushi_lang.semantics.shir import exprs

_BORROW = Path(kinds.__file__).parent

#: The functions that answered "what does this value read" before `loans_of`.
_OLD_NAMES = {
    "borrow_owner", "owner_walk", "field_path", "place_under_owner",
    "value_owners", "view_owners", "owners_of_owner", "owners_of_root", "held_places",
    "places_through",
    "lent_owners", "_read_owners", "_viewed_owners", "_owners_behind", "owners_through",
    "read_owners", "copied_owners", "_reads_the_storage_of", "_views_one_of",
    "_producer_owners", "_text_owners", "_owners_of_each",
    "call_owners",
    "view_owners_of_value", "_view_owners_of",
}


def _modules() -> list[tuple[str, ast.Module]]:
    return [(path.name, ast.parse(path.read_text(), filename=str(path)))
            for path in sorted(_BORROW.glob("*.py"))]


def _functions(tree: ast.AST) -> list[ast.FunctionDef]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    return [call for call in ast.walk(node) if isinstance(call, ast.Call) and (
        isinstance(call.func, ast.Name) and call.func.id == name
        or isinstance(call.func, ast.Attribute) and call.func.attr == name)]


def test_one_arm_per_expr_class():
    from sushi_lang.semantics.passes.borrow.loans import LOAN_ARMS
    assert set(LOAN_ARMS) == set(typing.get_args(exprs.ShirExpr))


def _bound_from_loans_of(function: ast.FunctionDef) -> set[str]:
    """The names that `function` binds from an expression with a call of `loans_of`: a
    name, or an item of a name (`found[local] = ...`)."""
    bound = set()
    for node in ast.walk(function):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None \
                and _calls(node.value, "loans_of"):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Subscript):
                    target = target.value
                if isinstance(target, ast.Name):
                    bound.add(target.id)
    return bound


def _names_a_bound_value(loans: ast.expr, bound: set[str]) -> bool:
    """`name`, `name[...]` or `name.get(...)` of a bound name."""
    if isinstance(loans, ast.Subscript):
        loans = loans.value
    elif (isinstance(loans, ast.Call) and isinstance(loans.func, ast.Attribute)
            and loans.func.attr == "get"):
        loans = loans.func.value
    return isinstance(loans, ast.Name) and loans.id in bound


def test_record_loans_takes_only_loans_of():
    """The `loans` argument of each `record_loans` call holds a call of `loans_of`, or is a
    value that the same function, or a function around it, binds from one."""
    found = []
    for name, tree in _modules():
        if name == "state.py":
            continue
        enclosing: dict[ast.FunctionDef, set[str]] = {}
        for outer in _functions(tree):
            names = _bound_from_loans_of(outer)
            for inner in _functions(outer):
                enclosing.setdefault(inner, set()).update(names)
        for function in _functions(tree):
            own = {call for call in _calls(function, "record_loans")
                   if isinstance(call.func, ast.Name)}
            for inner in _functions(function):
                if inner is not function:
                    own -= set(_calls(inner, "record_loans"))
            for call in own:
                loans = call.args[2] if len(call.args) > 2 else None
                if loans is not None and (
                        _calls(loans, "loans_of")
                        or _names_a_bound_value(loans, enclosing.get(function, set()))):
                    continue
                found.append(f"{name}:{call.lineno}")
    assert found == []


def test_old_owner_functions_are_gone():
    """None of the old names is defined in the pass, but as a private arm in `loans.py`."""
    found = []
    for name, tree in _modules():
        for function in _functions(tree):
            if function.name not in _OLD_NAMES and function.name.lstrip("_") not in _OLD_NAMES:
                continue
            if name == "loans.py" and function.name.startswith("_"):
                continue
            found.append(f"{name}:{function.name}")
    assert found == []


def test_record_owners_is_gone():
    found = [f"{name}:{node.lineno}" for name, tree in _modules() for node in ast.walk(tree)
             if isinstance(node, ast.Name) and node.id == "record_owners"
             or isinstance(node, ast.FunctionDef) and node.name == "record_owners"]
    assert found == []
