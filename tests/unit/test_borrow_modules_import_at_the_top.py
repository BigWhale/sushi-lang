"""A module of the borrow pass imports at its top. An import in a function body hides a cycle
between two modules, so each one that stays is a real recursion between two questions, and
`RECURSIONS` names it."""
from __future__ import annotations

import ast
from pathlib import Path

from sushi_lang.semantics.passes import borrow

_BORROW = Path(borrow.__file__).parent

#: Each import in a function body: the module, the function, and the module that it imports.
RECURSIONS = {
    # The owner walk asks whether a `??` spends a local, and a consuming use asks for loans.
    ("loans.py", "read_walk", ".consume"),
    # A call of an iterator takes its operands, and a consuming use can take an iterator.
    ("iterators.py", "settle_iterator_call", ".consume"),
    ("iterators.py", "take_lent_iterator", ".consume"),
    ("iterators.py", "hold_owners_for_the_call", ".borrows"),
    ("takes.py", "field_take", ".consume"),
    ("takes.py", "take", ".consume"),
    ("borrowed_returns.py", "check_borrowed_return", ".consume"),
    # A walk checks its body, which is a block of statements.
    ("walks.py", "check_direct_walk", ".statements"),
    ("walks.py", "check_value_walk", ".statements"),
    ("frame_escapes.py", "_binder", ".statements"),
    # `frame_storage` reads `borrows`, which walks an operand through `arms`, and a call of
    # `arms` asks `borrowed_returns` to settle the iterators that it takes.
    ("borrowed_returns.py", "_reject_view_of_the_frame", ".frame_escapes"),
    ("borrowed_returns.py", "_reject_view_of_the_frame", ".frame_storage"),
}


def _imported(node: ast.Import | ast.ImportFrom) -> list[str]:
    """The modules that `node` imports. `from . import x` imports the module `.x`."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if node.module is None:
        return ["." * node.level + alias.name for alias in node.names]
    return ["." * node.level + node.module]


def _imports_in_functions(tree: ast.AST) -> set[tuple[str, str]]:
    return {(function.name, module) for function in ast.walk(tree)
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
            for node in ast.walk(function) if isinstance(node, (ast.Import, ast.ImportFrom))
            for module in _imported(node)}


def test_each_import_in_a_function_is_a_named_recursion():
    found = {(path.name, function, module) for path in sorted(_BORROW.glob("*.py"))
             for function, module in _imports_in_functions(ast.parse(path.read_text()))}
    assert found == RECURSIONS


def test_no_import_comes_after_the_code():
    """`E402` is the lint rule of an import that is not at the top of its module."""
    assert [path.name for path in sorted(_BORROW.glob("*.py"))
            if "E402" in path.read_text()] == []


def test_the_scan_finds_each_form():
    assert _imports_in_functions(ast.parse(
        "import a\ndef f():\n    import b\n    from .c import d\n    from . import e\n")) == {
            ("f", "b"), ("f", ".c"), ("f", ".e")}
