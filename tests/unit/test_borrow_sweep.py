"""The rules of the sweep of generated borrow programs, on text only (#1707).

The sweep compiles its programs by hand or on a schedule. This module gates what needs no
compiler: the enumeration, the skip rules, the twin and the verdict.
"""
from __future__ import annotations

import re

import pytest

from tests.borrow_sweep.axes import AXES, PRODUCERS, STORAGES
from tests.borrow_sweep.cells import (
    RULES,
    cell_named,
    cells,
    must_be_legal,
    must_be_refused,
    shows_the_write,
    skip_reason,
)
from tests.borrow_sweep.programs import Programs, programs
from tests.borrow_sweep.run import Bench, Result, summary, unused_known
from tests.borrow_sweep.verdict import (
    FALSE_REFUSAL,
    FINDINGS,
    GENERATOR_FAULT,
    INTERNAL,
    KNOWN,
    KNOWN_CELLS,
    MISSED_REFUSAL,
    OTHER_OUTPUT,
    PASS,
    REFUSAL_CODES,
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


def _refused(*codes: str, extra: str = "", line: int = 1) -> Outcome:
    return Outcome(Compiled(
        2, "".join(f"x.sushi:{line}:1: error [{code}]: no\n" for code in codes) + extra))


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


@pytest.mark.parametrize("name", [
    # Three faults that were found by hand, before the sweep.
    "array.slice.walked_view.iter.i32.rebind_view.before",
    "array.slice.walked_view.iter.i32.reslice_view.before",
    "inline_field.peek_return_of_slice.let.none.string.none.before",
    "own_inline.slice.rebind.none.i32.move.before",
    # One cell or more for each fault that the sweep found.
    "array.slice.iterator_let.iter.i32.rebind_view.before",                      # 1708
    "inline_field.place.walked_place.iter.i32.rebind_owner.before",              # 1710
    "inline_field.slice_of_peek_return.let.none.i32.write.before",               # 1711
    "own_inline.slice.walked_view.iter.i32.write.before",                        # 1711
    "inline_field.peek_return.walked_view.filter.string.rebind_view.before",     # 1712
    "inline_field.peek_return_of_slice.let.none.i32.rebind_owner.before",        # 1713
    "inline_field.place.view_field.none.i32.write.before",                       # 1714
    "array.peek_return.walked_place.filter.i32.none.before",                     # 1715
    "array.slice.walked_view.enumerate.string.rebind_view.before",               # 1716
])
def test_the_product_holds_a_cell_of_each_fault_that_was_found(name):
    assert name in {cell.name for cell in PRODUCT}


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
    "inline_field.place.let.none.string.reslice_view.before",   # a slice is not a fixed array
    "array.slice.walked_view.iter.i32.move.arm",            # the next round moves again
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
    assert "a[2] := mk(9)\n    v[1] := mk(9)" in written.twin
    assert "v[1] := mk(9)" not in written.view


def _shows_9(cell) -> bool:
    """Does the twin read the written element after the write, by its text?"""
    lines = programs(cell).twin.splitlines()
    body = next(at for at, line in enumerate(lines) if line.startswith(("fn work(", "fn main(")))
    main = lines[body:]
    writes = [line.strip() for line in main if re.search(r"\bmk\(9\)", line)]
    at = next(n for n, line in enumerate(main) if line.strip() == writes[-1])
    if cell.walks:
        index = re.fullmatch(r"w\[(\d)\] := mk\(9\)", writes[-1])
        length = 2 if PRODUCERS[cell.producer].sliced else 4
        # The first round made its item before the write.
        return index is not None and 1 <= int(index.group(1)) < length
    return cell.position == "loop" or any(re.search(r"show|look", line) for line in main[at + 1:])


def test_the_twin_shows_each_write_that_the_view_shows():
    shown = [cell for cell in cells(full=True) if shows_the_write(cell)]
    assert {cell.storage for cell in shown} == {
        name for name, storage in STORAGES.items() if "write" in storage.changes}
    assert [cell.name for cell in shown if not _shows_9(cell)] == []


@pytest.mark.parametrize("cell", [
    cell for cell in PRODUCT if cell.change != "none"][::29], ids=lambda cell: cell.name)
def test_the_lines_of_the_change_are_known(cell):
    written = programs(cell)
    lines = written.view.splitlines()
    assert written.changed
    assert all(0 < number <= len(lines) for number in written.changed)
    text = "\n".join(lines[number - 1] for number in sorted(written.changed))
    assert re.search(r":=|push|insert|eat\(nom|destroy|changed\(", text)


def test_a_cell_with_no_change_has_no_changed_line():
    assert programs(_let("none")).changed == frozenset()


def test_a_slice_of_the_view_itself_is_a_rebind():
    written = programs(cell_named("array.slice.walked_view.iter.i32.reslice_view.before"))
    assert "v := v[1..]\n        println(churn())" in written.view
    assert "v := v[1..].clone()" in written.twin


def test_a_move_before_the_read_of_a_walk_leaves_the_loop():
    written = programs(cell_named("array.slice.walked_view.iter.string.move.before"))
    assert "eat(nom a))\n        show(x)\n        break" in written.view


def test_an_entry_is_on_one_line():
    written = programs(cell_named("map.place.walked_view.entries.string.none.before"))
    assert "show_at(x.key, x.value)" in written.view
    assert "show_at(ks[at], w[at])" in written.twin


@pytest.mark.parametrize("cell", PRODUCT[::37], ids=lambda cell: cell.name)
def test_a_program_has_no_hole_and_ends_with_a_newline(cell):
    written = programs(cell)
    assert written.view != written.twin
    for text in (written.view, written.twin):
        assert "$" not in text and "\0" not in text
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
    straight = cell_named("map.place.let.none.string.none.before")
    assert judge(straight, _accepted("a\nb\n"), _accepted("b\na\n")).kind == UNSOUND
    assert judge(_let("none"), _accepted("a\nb\n"), _accepted("b\na\n")).kind == UNSOUND


def test_a_twin_that_does_not_show_the_write_is_a_fault_of_the_generator():
    cell = cell_named("array.slice.let.none.i32.write.before")
    assert judge(cell, _accepted("2\n9\n"), _accepted("2\n9\n")).kind == PASS
    assert judge(cell, _accepted("2\n3\n"), _accepted("2\n3\n")).kind == GENERATOR_FAULT


def test_a_borrow_error_is_a_refusal_or_a_false_refusal():
    assert judge(_let("move"), _refused("CE2412"), None, frozenset({1})).kind == REFUSED
    assert judge(_let("move", "after"), _refused("CE2412"), None).kind == FALSE_REFUSAL
    assert judge(_let("rebind_view"), _refused("CE2412"), None).kind == FALSE_REFUSAL


@pytest.mark.parametrize("change", sorted(REFUSAL_CODES))
def test_a_refusal_is_an_error_of_the_change_on_its_line(change):
    cell = next(cell for cell in PRODUCT if cell.change == change and not must_be_legal(cell))
    line = frozenset({4})
    for code in REFUSAL_CODES[change]:
        assert judge(cell, _refused(code, line=4), None, line).kind == REFUSED
        assert judge(cell, _refused(code, line=5), None, line).kind == FALSE_REFUSAL
        assert judge(cell, _refused(code, "CE2411", line=4), None, line).kind == FALSE_REFUSAL
    assert judge(cell, _refused("CE2411", line=4), None, line).kind == FALSE_REFUSAL


def test_a_write_that_the_next_round_of_a_direct_walk_reads_is_legal():
    walk = "array.place.{}.iter.string.write.loop"
    assert not must_be_refused(cell_named(walk.format("walked_place")))
    assert must_be_refused(cell_named(walk.format("walked_place").replace("loop", "before")))


def test_a_write_of_a_part_that_a_view_of_a_struct_copied_is_refused():
    write = "{}.place.view_field.none.i32.write.{}"
    inline = cell_named(write.format("inline_field", "before"))
    assert must_be_refused(inline) and not must_be_legal(inline)
    assert judge(inline, _accepted("2\n9\n"), _accepted("2\n9\n")).kind == MISSED_REFUSAL
    for name in (write.format("field", "before"), write.format("own_inline", "before"),
                 write.format("inline_field", "after")):
        assert not must_be_refused(cell_named(name))
    assert must_be_legal(cell_named(write.format("field", "before")))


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
    Outcome(Compiled(1, "x.sushi:1:1: warning [CW1001]: no\n", has_binary=False)),
])
def test_an_internal_error_is_a_finding(outcome):
    assert judge(_let("move"), outcome, None).kind == INTERNAL
    assert judge(_let("none"), _accepted(), outcome).kind == INTERNAL


def test_no_cell_is_legal_and_refused():
    assert not [cell.name for cell in cells(full=True)
                if must_be_legal(cell) and must_be_refused(cell)]


# -- the known cells -----------------------------------------------------------------------

def test_the_broken_verifier_rule_is_in_the_verdict():
    text = "CE0158]: the SLIR of the function 'f' breaks the verifier rule 'a peek return': no"
    outcome = Outcome(Compiled(2, f"x.sushi:1:1: error [{text}\n"
                                  "  = note: this is a bug in the Sushi compiler\n"))
    assert judge(_let("none"), outcome, None).detail == "CE0158, 'a peek return'"


def test_each_known_entry_names_values_of_the_axes_and_holds_a_cell():
    for entry in KNOWN_CELLS:
        for axis, values in entry.cells.items():
            assert set(values) <= set(AXES[axis])
        assert entry.kind in FINDINGS and entry.detail
        assert any(entry.covers(cell) for cell in cells(full=True))


def test_a_cell_has_one_known_entry_for_a_verdict():
    found = {Verdict(entry.kind, entry.detail) for entry in KNOWN_CELLS}
    for cell in cells(full=True):
        for verdict in found:
            assert sum(entry.holds(cell, verdict) for entry in KNOWN_CELLS) <= 1, cell.name


def test_a_known_entry_holds_its_cells_and_its_verdict_only():
    entry = Known(1, UNSOUND, "x", {"storage": ("array",), "change": ("move",)})
    found = with_known(_let("move"), Verdict(UNSOUND, "x"), (entry,))
    assert (found.kind, found.issue, found.red) == (KNOWN, 1, False)
    assert with_known(_let("move"), Verdict(INTERNAL, "x"), (entry,)).red
    assert with_known(_let("move"), Verdict(UNSOUND, "x, y"), (entry,)).red
    assert with_known(_let("push"), Verdict(UNSOUND, "x"), (entry,)).red


def test_a_stop_by_a_signal_is_never_known():
    crash = judge(_let("none"), _accepted(exit=-11), _accepted())
    assert not any(with_known(cell, crash).kind == KNOWN for cell in PRODUCT)


def test_an_entry_that_no_cell_shows_is_named():
    cell = _let("move")
    seen = Known(1, UNSOUND, OTHER_OUTPUT, {"change": ("move",)})
    unseen = Known(1, MISSED_REFUSAL, "x", {"change": ("move",)})
    result = Result(cell, programs(cell), _accepted(), _accepted(), seen.found())
    elsewhere = Known(1, MISSED_REFUSAL, "x", {"change": ("push",)})
    assert unused_known([result], (seen, unseen, elsewhere)) == [unseen]


# -- the run --------------------------------------------------------------------------------

def test_an_exception_in_a_cell_is_a_verdict_of_the_cell(tmp_path, monkeypatch):
    def broken(self, text, source):
        raise FileNotFoundError("no program")

    monkeypatch.setattr(Bench, "outcome", broken)
    found = list(Bench(tmp_path, tmp_path, tmp_path).results([_let("none"), _let("move")], 1))
    assert [result.cell for result in found] == [_let("none"), _let("move")]
    assert {result.verdict.kind for result in found} == {GENERATOR_FAULT}
    assert "FileNotFoundError: no program" in summary(found, whole=True)


def test_a_compilation_with_no_binary_is_not_run(tmp_path, monkeypatch):
    monkeypatch.setattr(Bench, "compile",
                        lambda self, source, binary: Compiled(1, "", has_binary=False))
    [found] = Bench(tmp_path, tmp_path, tmp_path).results([_let("none")], 1)
    assert found.verdict == Verdict(INTERNAL, "exit 1 with no binary")


def test_the_summary_of_a_part_says_that_it_is_a_part():
    cell = _let("none")
    done = Result(cell, Programs("", ""), _accepted(), _accepted(), Verdict(PASS))
    assert "NOT COMPLETE: 1 of 2 cells" in summary([done], whole=True, planned=2)
    assert "NOT COMPLETE" not in summary([done], whole=True, planned=1)


def test_the_summary_gives_a_finding_in_full():
    cell = _let("none")
    written = programs(cell)
    bad = Result(cell, written, _accepted("8\n"), _accepted("7\n"), Verdict(UNSOUND, "why"))
    text = summary([bad], whole=False)
    assert cell.name in text and written.view in text and written.twin in text
    assert "1 cells: 0 pass" in text and "1 unsound" in text
