"""The kind of a binding in the borrow pass is ONE enum, with ONE row of columns for each
member. Code outside the table reads a kind only through `row_of`."""
from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

from sushi_lang.semantics.passes.borrow import kinds
from sushi_lang.semantics.passes.borrow.kinds import KINDS, BindingKind
from sushi_lang.semantics.passes.borrow.state import BorrowState

_BORROW = Path(kinds.__file__).parent

_OLD_FLAGS = {
    "is_borrowed_binding", "is_let_borrow", "is_let_reference", "is_borrow_param",
    "is_capture", "is_method_receiver", "is_lent_iterator", "views_lent",
    "dies_with_the_loop",
}


def test_every_kind_has_a_full_row():
    assert set(KINDS) == set(BindingKind)
    for kind, row in KINDS.items():
        for column in dataclasses.fields(row):
            assert getattr(row, column.name) is not None, f"{kind.name}.{column.name}"


def test_no_flag_field_left():
    fields = {column.name for column in dataclasses.fields(BorrowState)}
    assert fields & _OLD_FLAGS == set()
    assert BorrowState(name="x").kind is BindingKind.OWNED


def _reads_a_kind(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "kind"


def test_kind_is_read_only_through_the_table():
    """A `Compare` with `.kind` on a side decides a question outside the table."""
    found = []
    for path in sorted(_BORROW.glob("*.py")):
        if path.name in ("kinds.py", "state.py"):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare) and any(
                    _reads_a_kind(side) for side in (node.left, *node.comparators)):
                found.append(f"{path.name}:{node.lineno}")
    assert found == []
