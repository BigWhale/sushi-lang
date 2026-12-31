"""The checklist of the borrow matrix covers the language (tests/borrow/matrix/README).

Each form that the borrow check reads has one entry in `COVERAGE`: each member of the
`ShirStmt` and `ShirExpr` unions, each pattern class and each mode of a name of a `match`,
each kind of loop, and each parameter mode. An entry is a list of the list ids of
`ROWS.toml` whose cells hold the form, at least one of them a start (S*) or a change (C*),
or a reason why the form starts no view and makes no change. A new form of the language
fails this test until it has an entry, and an entry fails while one of its list ids has no
cell with a program.

A form that calls a body the user wrote (an operator, an interpolation, a conversion) can
change a unit `var` through that call. The matrix has no cell for such a call; the borrow
check counts its change as the change of a call (`passes/borrow/var_calls.py`), and
`VAR_CHANGE_FIXTURES` names the fixtures that cover it.
"""
from __future__ import annotations

import tomllib
import typing
from enum import Enum
from pathlib import Path
from typing import Union

from sushi_lang.semantics.param_modes import ParamMode
from sushi_lang.semantics.shir import exprs, loop_kind, patterns, stmts

_ROWS = Path(__file__).resolve().parents[1] / "borrow" / "matrix" / "ROWS.toml"

_NO_VIEW_OF_AN_OWNER = "it holds no address of the storage of an owner, and writes none"

#: The form -> the list ids of its cells, or the reason why it starts no view and makes no
#: change. The key is `<group>.<class>` (`<group>.<member>` for a parameter mode).
COVERAGE: dict[str, Union[list[str], str]] = {
    # Statements.
    "stmt.Assign": ["S1", "S2", "S3", "C1", "C2", "C3", "C11"],
    "stmt.Destructure": ["S4"],
    "stmt.ExprStmt": ["C4", "C5", "C7"],
    "stmt.Return": ["E1", "E3", "C6"],
    "stmt.If": ["T5", "S1"],
    "stmt.Loop": ["S6", "T4"],
    "stmt.Match": ["S5", "B2"],
    "stmt.Assert": "its condition and its message are expressions, and each expression has "
                   "its own entry; a move in the message is a move on the statement (C6)",
    "stmt.Break": ["T7", "S6"],
    "stmt.Continue": ["T7", "S6"],
    "stmt.Expand": ["S9", "S12"],
    "stmt.Hole": "a body with a hole failed typecheck, so it does not lower to SLIR, and "
                 "the borrow check reads no part of it",
    # Expressions.
    "expr.Lit": ["S14"],
    "expr.LocalRef": ["P1", "P2", "C6"],
    "expr.ConstRef": ["S14"],
    "expr.StorageRef": ["C9"],
    "expr.GlobalRef": "a function value names code, which no change frees, and "
                      + _NO_VIEW_OF_AN_OWNER,
    "expr.Field": ["L1", "L2", "L3", "L4", "S2"],
    "expr.Index": ["S1", "C2"],
    "expr.Slice": ["S3"],
    "expr.Call": ["S7", "S8", "C4", "C5", "P4"],
    "expr.Unary": "a unary operator has no contract, so it calls no body; it gives a new "
                  "value and reads its operand for the statement only, and "
                  + _NO_VIEW_OF_AN_OWNER,
    "expr.Binary": "an operator gives a new value and reads its operands for the statement "
                   "only (T2 and T3 state the order of the parts), so it starts no view; a "
                   "comparison calls `eq` or `compare`, which can change a unit `var` "
                   "(VAR_CHANGE_FIXTURES)",
    "expr.Cast": "a cast gives a new value and holds no address of the storage of an "
                 "owner, so it starts no view; a declared conversion is a call, which can "
                 "change a unit `var` (VAR_CHANGE_FIXTURES)",
    "expr.Borrow": ["S2", "C3", "C5"],
    "expr.Take": ["C6", "C11"],
    "expr.Try": ["P7", "S6", "C1"],
    "expr.Lambda": ["S15", "C6", "E4"],
    "expr.StructInit": "a construction takes each field as a value, so it starts no view; a "
                      "view in a field is an escape, refused at the field (the cells of E2)",
    "expr.EnumInit": "a construction takes each payload as a value, by the rule that E2 "
                     "states for a struct; a view in a payload is refused at the payload",
    "expr.TupleInit": "a construction takes each part as a value, by the rule that E2 states "
                      "for a struct; a destructure of a tuple is S4",
    "expr.ArrayInit": "a construction takes each element as a value, by the rule that E2 "
                      "states for a struct",
    "expr.Range": "a range is an iterator that owns its state: it holds two plain bounds, "
                  "and " + _NO_VIEW_OF_AN_OWNER,
    "expr.Interp": "an interpolation gives a new string and reads its parts for the "
                   "statement only, so it starts no view; a hole calls `to_str`, which can "
                   "change a unit `var` (VAR_CHANGE_FIXTURES)",
    "expr.Hole": "a body with a hole failed typecheck, so it does not lower to SLIR, and "
                 "the borrow check reads no part of it",
    # Patterns of a `match`.
    "pattern.Wildcard": "it binds no name, so it starts no view; the scrutinee is S5",
    "pattern.Literal": "it compares a plain value and binds no name, so it starts no view",
    "pattern.IntRange": "it compares a plain value and binds no name, so it starts no view",
    "pattern.Variant": ["S5", "P5"],
    "pattern.Tuple": ["S5", "S10"],
    "pattern.Own": ["S13"],
    "pattern.Or": ["S5"],
    # The mode of a name of a `match`.
    "bind.Bare": ["S5"],
    "bind.Ref": ["S2", "S5"],
    "bind.Nom": ["C6"],
    # Loops.
    "loop.While": ["T4", "S1"],
    "loop.CountedRange": "the loop reads its two plain bounds one time, before the first "
                         "round, so " + _NO_VIEW_OF_AN_OWNER,
    "loop.Cursor": ["S6", "B3"],
    "loop.HashMapCursor": ["S10"],
    "loop.Protocol": ["S6", "C10"],
    "loop.IteratorValue": ["P3", "P6", "S6"],
    "loop.Keys": ["S10"],
    "loop.Values": ["S10"],
    "loop.Entries": ["S10"],
    "loop.Pairs": ["S10"],
    # Parameter modes.
    "mode.BORROW": ["S7"],
    "mode.NOM": ["C6"],
    "mode.PEEK": ["S7", "S15"],
    "mode.POKE": ["C5"],
}


_TESTS = Path(__file__).resolve().parents[1]

#: The form that calls a body the user wrote -> the fixtures where that call changes a unit
#: `var` under a live view of it.
VAR_CHANGE_FIXTURES: dict[str, list[str]] = {
    "expr.Binary": ["var/changed_by_a_call/test_err_var_call_of_an_operator.sushi",
                    "var/changed_by_a_call/test_err_var_call_in_an_operand.sushi"],
    "expr.Interp": ["var/changed_by_a_call/test_err_var_call_of_an_operator.sushi"],
    "expr.Cast": ["var/changed_by_a_call/test_err_var_call_of_a_conversion_cast.sushi"],
    "expr.Try": ["var/changed_by_a_call/test_err_var_call_of_an_operator.sushi"],
}


def _union(alias: object) -> tuple[type, ...]:
    return typing.get_args(alias)


def _forms() -> set[str]:
    forms = {f"stmt.{cls.__name__}" for cls in _union(stmts.ShirStmt)}
    forms |= {f"expr.{cls.__name__}" for cls in _union(exprs.ShirExpr)}
    forms |= {f"pattern.{cls.__name__}" for cls in _union(patterns.ShirPattern)}
    forms |= {f"bind.{cls.__name__}" for cls in _union(patterns.BindMode)}
    forms |= {f"loop.{cls.__name__}" for cls in _union(loop_kind.LoopKind)}
    forms |= {f"loop.{cls.__name__}" for cls in _union(loop_kind.HashMapView)}
    forms |= {f"mode.{member.name}" for member in ParamMode}
    return forms


def _list_ids() -> set[str]:
    """The list ids of the cells that hold a program: a cell whose two programs are empty
    proves nothing."""
    rows = tomllib.loads(_ROWS.read_text(encoding="utf-8"))
    return {list_id for cell in rows["cell"] if cell["error"] or cell["success"]
            for list_id in cell["lists"]}


def test_the_forms_are_read_from_the_language():
    """The unions and the enum are not empty: the walk below reads real classes."""
    assert all(isinstance(cls, type) for cls in _union(stmts.ShirStmt))
    assert issubclass(ParamMode, Enum)
    assert len(_forms()) > 40


def test_each_form_has_an_entry():
    forms = _forms()
    missing = sorted(forms - COVERAGE.keys())
    unknown = sorted(COVERAGE.keys() - forms)
    assert not missing, f"forms with no row of the matrix and no reason: {missing}"
    assert not unknown, f"entries for no form of the language: {unknown}"


def test_each_list_id_has_a_cell():
    cells = _list_ids()
    for form, entry in COVERAGE.items():
        if isinstance(entry, str):
            assert entry.strip(), f"{form}: the reason is empty"
            continue
        assert entry, f"{form}: no list id and no reason"
        absent = [list_id for list_id in entry if list_id not in cells]
        assert not absent, f"{form}: the list ids {absent} have no cell in ROWS.toml"
        assert any(list_id[0] in "SC" for list_id in entry), (
            f"{form}: no start (S*) and no change (C*) list id")


def test_each_call_of_a_user_body_names_its_fixtures():
    """A reason that says a form can change a unit `var` names fixtures that exist."""
    for form, entry in COVERAGE.items():
        if isinstance(entry, str) and "unit `var`" in entry:
            assert VAR_CHANGE_FIXTURES.get(form), f"{form}: no fixture for the change"
    for form, paths in VAR_CHANGE_FIXTURES.items():
        assert form in COVERAGE, f"{form}: no form of the language"
        missing = [path for path in paths if not (_TESTS / path).is_file()]
        assert not missing, f"{form}: the fixtures {missing} do not exist"


def test_each_also_program_is_an_error_program_that_exists():
    """A program that `also` names is an error program of the matrix, and it exists."""
    rows = tomllib.loads(_ROWS.read_text(encoding="utf-8"))
    matrix = _ROWS.parent
    for cell in rows["cell"]:
        for path in cell.get("also", []):
            assert Path(path).name.startswith("test_err_mx_"), f"{cell['id']}: {path}"
            assert (matrix / path).is_file(), f"{cell['id']}: {path} does not exist"
