"""The kind of a binding in the borrow pass is ONE enum, with ONE row of columns for each
member. Code outside the table reads a kind only through `row_of`. What an iterator borrows
(`IteratorBorrows`) has one row of `BEHIND` for each member, and no code compares a member."""
from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

from sushi_lang.semantics.passes.borrow import kinds
from sushi_lang.semantics.passes.borrow.kinds import KINDS, BindingKind, IteratorBorrows
from sushi_lang.semantics.passes.borrow.loans import BEHIND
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


def test_the_two_derived_answers_of_each_row():
    owns = {kind for kind, row in KINDS.items() if row.owns_value_and_borrows}
    views = {kind for kind, row in KINDS.items() if row.views_owner_storage}
    assert owns == {BindingKind.LENT_ITERATOR, BindingKind.LENT_PARAM}
    assert views == owns | {BindingKind.LET_VIEW}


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


def test_each_member_of_iterator_borrows_has_a_row():
    assert set(BEHIND) == set(IteratorBorrows)


def _names_a_member(side: ast.AST) -> bool:
    return any(isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
               and node.value.id == IteratorBorrows.__name__ for node in ast.walk(side))


def test_no_code_outside_the_enum_compares_a_member_of_iterator_borrows():
    """A comparison gives a new member the answer of another member with no error."""
    found = []
    for path in sorted(_BORROW.glob("*.py")):
        if path.name == "kinds.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            sides = ((node.left, *node.comparators) if isinstance(node, ast.Compare)
                     else (node.pattern,) if isinstance(node, ast.match_case) else ())
            if any(map(_names_a_member, sides)):
                found.append(f"{path.name}:{getattr(node, 'lineno', sides[0].lineno)}")
    assert found == []
