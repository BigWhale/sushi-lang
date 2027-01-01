"""The rules of the sweep of generated borrow programs, on text only (#1707).

The sweep compiles its programs by hand or on a schedule. This module gates what needs no
compiler: the enumeration, the skip rules, the twin and the verdict.
"""
from __future__ import annotations

import pytest

from tests.borrow_sweep.axes import AXES, PRODUCERS
from tests.borrow_sweep.cells import (
    RULES,
    cell_named,
    cells,
    must_be_legal,
    must_be_refused,
    skip_reason,
)
from tests.borrow_sweep.programs import programs
from tests.borrow_sweep.run import Result, summary
from tests.borrow_sweep.verdict import (
    FALSE_REFUSAL,
    GENERATOR_FAULT,
    INTERNAL,
    KNOWN,
    KNOWN_CELLS,
    MISSED_REFUSAL,
    PASS,
    REFUSED,
    UNSOUND,
    Compiled,
    Known,
    Outcome,
    Ran,
    Verdict,
    judge,
    with_known,
)

PRODUCT = list(cells())

LET = "array.slice.let.none.string.{change}.{position}"
CLEAN = "SUSHI_LEAKCHECK: leaked=0 blocks=0 double_frees=0 over_freed=0 open_fds=0 guard=1"


def _accepted(stdout: str = "7\n", exit: int | None = 0, stderr: str = CLEAN) -> Outcome:
    return Outcome(Compiled(0), Ran(exit, stdout, stderr))


def _refused(*codes: str, extra: str = "") -> Outcome:
    return Outcome(Compiled(2, "".join(f"x.sushi:1:1: error [{code}]: no\n" for code in codes) + extra))


def _let(change: str, position: str = "before"):
    return cell_named(LET.format(change=change, position=position))


# -- the enumeration ------------------------------------------------------------------

def test_the_enumeration_gives_the_same_names_in_the_same_order():
    assert [cell.name for cell in cells()] == [cell.name for cell in PRODUCT]


def test_a_name_states_one_cell():
    assert len({cell.name for cell in PRODUCT}) == len(PRODUCT)
    assert all(cell_named(cell.name) == cell for cell in PRODUCT)


@pytest.mark.parametrize("axis", AXES)
def test_each_value_of_an_axis_is_in_a_cell(axis):
    assert {getattr(cell, axis) for cell in PRODUCT} == set(AXES[axis])


def test_only_keeps_the_named_values_and_the_order():
    only = {"storage": ("own", "map"), "change": ("move",)}
    assert list(cells(only)) == [cell for cell in PRODUCT
                                 if cell.storage in only["storage"] and cell.change == "move"]


def test_the_full_product_holds_the_product_in_its_order():
    wanted = set(PRODUCT)
    assert [cell for cell in cells(full=True) if cell in wanted] == PRODUCT


# -- the skip rules --------------------------------------------------------------------

def test_the_product_obeys_each_rule():
    for rule in RULES:
        assert not any(rule.skips(*(getattr(cell, axis) for axis in rule.axes))
                       for cell in PRODUCT), rule.reason


def test_each_rule_has_a_reason_of_its_own():
    assert len({rule.reason for rule in RULES}) == len(RULES)


@pytest.mark.parametrize("name", [
    "fixed.slice.let.none.i32.push.before",                 # a fixed array has no push
    "unit_variable.slice.let.none.i32.move.before",         # a unit variable is not moved
    "map.slice.let.none.i32.none.before",                   # a map has no slice
    "array.slice.let.iter.i32.none.before",                 # a let has no iterator
    "array.slice.walked_view.keys.i32.none.before",         # an array has no keys
    "array.slice.let.none.i32.write.exit",                  # an exit is an exit of a walk
    "inline_field.place.let.none.i32.write.before",         # the let is a copy
])
def test_a_cell_with_no_meaning_is_skipped(name):
    with pytest.raises(ValueError, match="the product skips this cell"):
        cell_named(name)


@pytest.mark.parametrize("name", ["array.slice", "nowhere.slice.let.none.i32.none.before"])
def test_a_wrong_name_is_refused(name):
    with pytest.raises(ValueError):
        cell_named(name)


def test_a_cell_that_only_the_full_product_holds_has_a_name():
    thinned = next(cell for cell in cells(full=True) if cell not in set(PRODUCT))
    assert skip_reason(thinned) is None
    assert cell_named(thinned.name) == thinned


# -- the programs ------------------------------------------------------------------------

@pytest.mark.parametrize("producer", PRODUCERS)
def test_the_twin_clones_each_producer(producer):
    written = programs(cell_named(f"field.{producer}.let.none.string.rebind_view.before"))
    bound = [line.strip() for line in written.view.splitlines()
             if line.strip().startswith(("let string[] v = ", "v := "))]
    assert len(bound) == 2
    twin = [line.strip() for line in written.twin.splitlines()]
    assert all(line + ".clone()" in twin for line in bound)
    assert ".clone()" not in written.view


def test_the_twin_of_a_walk_walks_copies():
    written = programs(cell_named("array.slice.walked_view.iter.string.rebind_view.before"))
    assert "foreach(x in v.iter()):" in written.view
    assert "foreach(at in 0..w.len()):" in written.twin
    assert "w.push(copy(x))" in written.twin


def test_the_twin_writes_its_copy_where_the_owner_is_written():
    written = programs(cell_named("array.slice.let.none.i32.write.before"))
    assert "a[1] := mk(9)\n    v[0] := mk(9)" in written.twin
    assert "v[0] := mk(9)" not in written.view


@pytest.mark.parametrize("cell", PRODUCT[::37], ids=lambda cell: cell.name)
def test_a_program_has_no_hole_and_ends_with_a_newline(cell):
    written = programs(cell)
    assert written.view != written.twin
    for text in (written.view, written.twin):
        assert "$" not in text
        assert text.count("fn main() i32:") == 1
        assert text.endswith("\n")


# -- the verdict --------------------------------------------------------------------------

def test_the_same_output_is_a_pass():
    assert judge(_let("none"), _accepted(), _accepted()).kind == PASS


def test_another_output_is_unsound():
    assert judge(_let("none"), _accepted("8\n"), _accepted("7\n")).kind == UNSOUND


@pytest.mark.parametrize("outcome", [
    _accepted(exit=-11),
    _accepted(exit=None),
    _accepted(exit=1),
    _accepted(stderr=""),
    _accepted(stderr=CLEAN.replace("guard=1", "guard=0")),
    _accepted(stderr=CLEAN.replace("double_frees=0", "double_frees=1")),
    _accepted(stderr=CLEAN.replace("leaked=0", "leaked=16")),
])
def test_a_run_that_is_not_clean_is_unsound(outcome):
    assert judge(_let("none"), outcome, _accepted()).kind == UNSOUND
    assert judge(_let("none"), _accepted(), outcome).kind == UNSOUND


def test_the_order_of_a_map_is_no_difference():
    cell = cell_named("map.place.walked_view.values.string.none.before")
    assert judge(cell, _accepted("a\nb\n"), _accepted("b\na\n")).kind == PASS
    assert judge(cell, _accepted("a\na\n"), _accepted("b\na\n")).kind == UNSOUND
    assert judge(_let("none"), _accepted("a\nb\n"), _accepted("b\na\n")).kind == UNSOUND


def test_a_borrow_error_is_a_refusal_or_a_false_refusal():
    assert judge(_let("move"), _refused("CE2412"), None).kind == REFUSED
    assert judge(_let("move", "after"), _refused("CE2412"), None).kind == FALSE_REFUSAL
    assert judge(_let("rebind_view"), _refused("CE2412"), None).kind == FALSE_REFUSAL


def test_a_write_that_the_next_round_of_a_direct_walk_reads_is_legal():
    walk = "array.place.{}.iter.string.write.loop"
    assert not must_be_refused(cell_named(walk.format("walked_place")))
    assert must_be_refused(cell_named(walk.format("walked_place").replace("loop", "before")))


def test_an_accepted_change_of_freed_storage_is_a_missed_refusal():
    assert judge(_let("move"), _accepted(), _accepted()).kind == MISSED_REFUSAL


def test_an_error_of_another_family_is_a_fault_of_the_generator():
    assert judge(_let("move"), _refused("CE2002"), None).kind == GENERATOR_FAULT
    assert judge(_let("move"), _refused("CE2412", "CE2002"), None).kind == GENERATOR_FAULT
    assert judge(_let("none"), _accepted(), _refused("CE2412")).kind == GENERATOR_FAULT


@pytest.mark.parametrize("outcome", [
    _refused("CE0158", extra="  = note: this is a bug in the Sushi compiler, not in your program\n"),
    _refused(extra="Traceback (most recent call last):\n"),
    Outcome(Compiled(-1, "the compiler did not end")),
    Outcome(Compiled(-11)),
])
def test_an_internal_error_is_a_finding(outcome):
    assert judge(_let("move"), outcome, None).kind == INTERNAL
    assert judge(_let("none"), _accepted(), outcome).kind == INTERNAL


def test_no_cell_is_legal_and_refused():
    assert not [cell.name for cell in cells(full=True)
                if must_be_legal(cell) and must_be_refused(cell)]


# -- the known cells -----------------------------------------------------------------------

def test_each_known_entry_names_values_of_the_axes_and_holds_a_cell():
    for entry in KNOWN_CELLS:
        for axis, values in entry.cells.items():
            assert set(values) <= set(AXES[axis])
        assert any(entry.holds(cell, Verdict(entry.kinds[0], entry.code)) for cell in PRODUCT)


def test_a_known_entry_holds_its_cells_and_its_verdict_only():
    known = (Known(1, (UNSOUND,), {"storage": ("array",), "change": ("move",)}, code="x"),)
    found = with_known(_let("move"), Verdict(UNSOUND, "x"), known)
    assert (found.kind, found.issue, found.red) == (KNOWN, 1, False)
    assert with_known(_let("move"), Verdict(INTERNAL, "x"), known).red
    assert with_known(_let("move"), Verdict(UNSOUND, "y"), known).red
    assert with_known(_let("push"), Verdict(UNSOUND, "x"), known).red


def test_the_summary_gives_a_finding_in_full():
    cell = _let("none")
    written = programs(cell)
    bad = Result(cell, written, _accepted("8\n"), _accepted("7\n"), Verdict(UNSOUND, "why"))
    text = summary([bad], whole=False)
    assert cell.name in text and written.view in text and written.twin in text
    assert "1 cells: 0 pass" in text and "1 unsound" in text
