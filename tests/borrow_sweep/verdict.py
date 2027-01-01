"""The verdict on the outcomes of a cell, and the list of the known cells."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .axes import STORAGES, STRAIGHT, TABLE, VIEW_CHANGES, WALKS, WRITTEN_VALUE
from .cells import Cell, must_be_legal, must_be_refused, shows_the_write

PASS = "pass"
REFUSED = "refused"
KNOWN = "known"
UNSOUND = "unsound"
INTERNAL = "internal error"
FALSE_REFUSAL = "false refusal"
MISSED_REFUSAL = "missed refusal"
GENERATOR_FAULT = "generator fault"

VERDICTS = (PASS, REFUSED, KNOWN, UNSOUND, MISSED_REFUSAL, INTERNAL, FALSE_REFUSAL,
            GENERATOR_FAULT)
FINDINGS = (UNSOUND, MISSED_REFUSAL, INTERNAL, FALSE_REFUSAL)
RED = (*FINDINGS, GENERATOR_FAULT)

# The family of the borrow errors. A wrong piece of the generator can have such an error too,
# but then the cell with no change, or the one with the change after the last read, has the same
# error, and each of those must be legal. Each other code says that the program is not Sushi.
BORROW_FAMILY = "CE24"

# For each change of an owner, the codes of a correct refusal. An error with another code, or one
# that is not on a line of the change, says nothing about the change. CE2412 is a change under a
# view that is read later. A `poke` of the owner beside a live reference is CE2407, and a move of
# the owner in the call that borrows it is CE2401. A change of the view local is always legal.
_BY_REFERENCE = frozenset({"CE2412", "CE2407"})
REFUSAL_CODES: dict[str, frozenset[str]] = {
    "write": _BY_REFERENCE,
    "push": _BY_REFERENCE,
    "rebind_owner": _BY_REFERENCE,
    "move": frozenset({"CE2412", "CE2401"}),
    "destroy": _BY_REFERENCE,
}

OTHER_OUTPUT = "the output is not the output of the twin"
NO_ERROR = "no error for a change of storage that the view reads later"

_CODE = re.compile(r"error \[(CE\d{4})\]")
_LOCATED = re.compile(r":(\d+):\d+: error \[CE\d{4}\]")
_BROKEN_RULE = re.compile(r"breaks the verifier rule '([^']+)'")
_COMPILER_BUG = ("this is a bug in the Sushi compiler", "Traceback (most recent call last)")
_REPORT = re.compile(r"SUSHI_LEAKCHECK: leaked=(\d+) blocks=\d+ double_frees=(\d+) "
                     r"over_freed=(\d+).* guard=(\d)")


@dataclass(frozen=True)
class Compiled:
    exit: int                     # the exit code; -1 is a time-out
    stderr: str = ""
    has_binary: bool = True       # False: an exit code of success, and no program

    @property
    def accepted(self) -> bool:
        return self.exit in (0, 1) and self.has_binary           # 1 is a warning

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(sorted(set(_CODE.findall(self.stderr))))

    @property
    def error_lines(self) -> frozenset[int]:
        return frozenset(map(int, _LOCATED.findall(self.stderr)))

    @property
    def internal_detail(self) -> str:
        """The codes, and the name of each verifier rule that the compiler broke."""
        rules = sorted(set(_BROKEN_RULE.findall(self.stderr)))
        found = ", ".join([*self.codes, *(f"'{rule}'" for rule in rules)])
        if not found:
            found = f"exit {self.exit}"
        return found if self.has_binary else f"{found} with no binary"

    @property
    def is_internal_error(self) -> bool:
        return (not self.has_binary or any(mark in self.stderr for mark in _COMPILER_BUG)
                or (not self.accepted and not self.codes))


@dataclass(frozen=True)
class Ran:
    exit: int | None              # None is a time-out; a negative value is a signal
    stdout: str = ""
    stderr: str = ""

    @property
    def fault(self) -> str:
        """What is wrong with the run itself, or the empty text."""
        if self.exit is None:
            return "the run did not end"
        if self.exit < 0:
            return f"the run was stopped by signal {-self.exit} in the guard mode"
        if self.exit != 0:
            return f"the run ended with exit code {self.exit}"
        report = _REPORT.search(self.stderr)
        if report is None or report.group(4) != "1":
            return "the interposer gave no report of the guard mode"
        leaked, double_frees, over_freed = (int(report.group(n)) for n in (1, 2, 3))
        if leaked or double_frees or over_freed:
            return (f"the run leaked {leaked} bytes, freed {double_frees} block(s) two times "
                    f"and freed {over_freed} bytes too many")
        return ""


@dataclass(frozen=True)
class Outcome:
    """One program of a cell: its compilation, and its run when it was accepted."""
    compiled: Compiled
    ran: Ran | None = None


@dataclass(frozen=True)
class Verdict:
    kind: str
    detail: str = ""
    issue: int | None = None

    @property
    def red(self) -> bool:
        return self.kind in RED


def same_output(cell: Cell, view: str, twin: str) -> bool:
    """A walk of a map has another order from run to run, so the order is no difference."""
    if cell.walks and STORAGES[cell.storage].shape == TABLE:
        return sorted(view.splitlines()) == sorted(twin.splitlines())
    return view == twin


def judge_refusal(cell: Cell, compiled: Compiled, changed: frozenset[int]) -> Verdict:
    """The verdict on a program that the compiler did not accept."""
    if compiled.is_internal_error:
        return Verdict(INTERNAL, compiled.internal_detail)
    codes = ", ".join(compiled.codes)
    if not all(code.startswith(BORROW_FAMILY) for code in compiled.codes):
        return Verdict(GENERATOR_FAULT, f"the program is not valid: {codes}")
    if must_be_legal(cell) or not REFUSAL_CODES[cell.change].issuperset(compiled.codes):
        return Verdict(FALSE_REFUSAL, codes)
    if not changed & compiled.error_lines:
        return Verdict(FALSE_REFUSAL, f"{codes} is not on a line of the change")
    return Verdict(REFUSED, codes)


def judge(cell: Cell, view: Outcome, twin: Outcome | None,
          changed: frozenset[int] = frozenset()) -> Verdict:
    """The verdict of the oracle, before the list of the known cells. `changed` holds the lines of
    the change in the program."""
    if view.ran is None:
        return judge_refusal(cell, view.compiled, changed)
    if twin is None or twin.ran is None:
        if twin is not None and twin.compiled.is_internal_error:
            return Verdict(INTERNAL, "in the twin: " + twin.compiled.internal_detail)
        codes = ", ".join(twin.compiled.codes) if twin is not None else "no twin"
        return Verdict(GENERATOR_FAULT, f"the twin is not valid: {codes}")
    if view.ran.fault:
        return Verdict(UNSOUND, view.ran.fault)
    if twin.ran.fault:
        return Verdict(UNSOUND, "in the twin: " + twin.ran.fault)
    if shows_the_write(cell) and not any(
            line.endswith(WRITTEN_VALUE) for line in twin.ran.stdout.splitlines()):
        return Verdict(GENERATOR_FAULT, "the twin does not show the written value")
    if not same_output(cell, view.ran.stdout, twin.ran.stdout):
        return Verdict(UNSOUND, OTHER_OUTPUT)
    if must_be_refused(cell):
        return Verdict(MISSED_REFUSAL, NO_ERROR)
    return Verdict(PASS)


@dataclass(frozen=True)
class Known:
    """A fault that has an open issue. REMOVE the entry when the fix is merged.

    An entry names one verdict, with its whole detail: another fault in the same cells is red.
    """
    issue: int
    kind: str
    detail: str
    cells: dict[str, tuple[str, ...]]

    def covers(self, cell: Cell) -> bool:
        return all(getattr(cell, axis) in values for axis, values in self.cells.items())

    def holds(self, cell: Cell, verdict: Verdict) -> bool:
        return (verdict.kind, verdict.detail) == (self.kind, self.detail) and self.covers(cell)

    def found(self) -> Verdict:
        return Verdict(KNOWN, f"{self.kind}: {self.detail}", self.issue)


_ROUNDS = ("before", "arm", "loop")

_INLINE = ("inline_field", "own_inline")
# An argument is read by its call. Each other binding is read by a later statement.
_LATER_READ = tuple(binding for binding in (*STRAIGHT, *WALKS) if binding != "argument")
_ANSWERS = ("peek_return", "slice_of_peek_return")       # the two that call `pick`

KNOWN_CELLS: tuple[Known, ...] = (
    # A `peek` return of a fixed array of a struct that owns is an internal error. The second
    # value of a rebind is such an answer also where the first view is a place.
    Known(1693, INTERNAL, "CE0158, 'a peek return'", {
        "storage": ("fixed", *_INLINE), "producer": _ANSWERS, "element": ("struct",)}),
    Known(1693, INTERNAL, "CE0158, 'a peek return'", {
        "storage": _INLINE, "producer": ("place",), "element": ("struct",),
        "change": ("rebind_view",)}),
    # The same, in a program that has the error of #1715 too.
    Known(1693, INTERNAL, "CE0158, CE2411, 'a peek return'", {
        "storage": ("fixed", *_INLINE), "producer": _ANSWERS, "binding": ("walked_place",),
        "iterator": ("enumerate",), "element": ("struct",)}),
    # The same, beside the correct refusal of a change in the call that reads the view.
    Known(1693, INTERNAL, "CE0158, CE2407, 'a peek return'", {
        "storage": ("fixed", *_INLINE), "producer": _ANSWERS, "binding": ("argument",),
        "element": ("struct",), "change": ("write", "rebind_owner", "destroy"),
        "position": ("before",)}),
    Known(1693, INTERNAL, "CE0158, CE2401, 'a peek return'", {
        "storage": ("fixed", *_INLINE), "producer": _ANSWERS, "binding": ("argument",),
        "element": ("struct",), "change": ("move",), "position": ("before",)}),

    # A rebind of the view local that an iterator in a `let` walks is refused.
    Known(1708, FALSE_REFUSAL, "CE2412", {
        "binding": ("iterator_let",), "change": VIEW_CHANGES, "position": _ROUNDS}),

    # A walk of an inline fixed array has no loan, so a write of the whole array is accepted. An
    # item that owns has a loan, so there the fault is in the next round only.
    Known(1710, UNSOUND, OTHER_OUTPUT, {
        "storage": ("fixed", *_INLINE), "producer": ("place",), "binding": ("walked_place",),
        "iterator": ("iter",), "element": ("i32",), "change": ("rebind_owner",), "position": _ROUNDS}),
    Known(1710, UNSOUND, OTHER_OUTPUT, {
        "storage": ("fixed", *_INLINE), "producer": ("place",), "binding": ("walked_place",),
        "iterator": ("iter",), "element": ("string", "struct"), "change": ("rebind_owner",), "position": ("loop",)}),
    # The walk of an answer out of an `Own` has no loan also. It reads a copy.
    Known(1710, MISSED_REFUSAL, NO_ERROR, {
        "storage": ("own_inline",), "producer": _ANSWERS, "binding": ("walked_place",),
        "element": ("i32",), "change": ("rebind_owner",), "position": _ROUNDS}),

    # A view of the answer of a `peek` call over a plain fixed array reads a copy, and does not
    # show a later write of an element. A slice out of an `Own` of such an array is the same form:
    # `get` is the call.
    Known(1711, UNSOUND, OTHER_OUTPUT, {
        "storage": _INLINE, "producer": _ANSWERS, "binding": _LATER_READ, "element": ("i32",),
        "change": ("write",), "position": _ROUNDS}),
    Known(1711, UNSOUND, OTHER_OUTPUT, {
        "storage": ("own_inline",), "producer": ("slice", "slice_called_bound"),
        "binding": ("let", "rebind", "walked_view", "iterator_let"), "element": ("i32",), "change": ("write",), "position": _ROUNDS}),

    # A walk through an adapter reads the rebound view when the view is an inline array. With
    # `enumerate`, a rebind before the read has the error of #1716. After the fix of #1712 in the
    # lowering, expect a pass or `false refusal: CE2412` here: give such a cell to #1716.
    Known(1712, UNSOUND, OTHER_OUTPUT, {
        "storage": _INLINE, "producer": ("place", "peek_return"), "binding": ("walked_view",),
        "iterator": ("filter",), "element": ("string",), "change": ("rebind_view",),
        "position": _ROUNDS}),
    Known(1712, UNSOUND, OTHER_OUTPUT, {
        "storage": _INLINE, "producer": ("place", "peek_return"), "binding": ("walked_view",),
        "iterator": ("enumerate",), "element": ("string",), "change": ("rebind_view",),
        "position": ("loop",)}),

    # The loan of the answer of a `peek` call is on the whole owner, and a write of a whole inline
    # array is accepted as the write of a plain part of it.
    Known(1713, UNSOUND, OTHER_OUTPUT, {
        "storage": ("inline_field",), "producer": ("peek_return_of_slice",),
        "binding": _LATER_READ, "element": ("i32",), "change": ("rebind_owner",), "position": _ROUNDS}),
    Known(1713, MISSED_REFUSAL, NO_ERROR, {
        "storage": ("inline_field",), "producer": _ANSWERS, "binding": _LATER_READ,
        "element": ("i32",), "change": ("rebind_owner",), "position": _ROUNDS}),

    # A `let` of a struct place copies its plain inline parts.
    Known(1714, UNSOUND, OTHER_OUTPUT, {
        "storage": ("inline_field",), "binding": ("view_field",), "element": ("i32",),
        "change": ("write",), "position": _ROUNDS}),
    Known(1714, MISSED_REFUSAL, NO_ERROR, {
        "storage": ("inline_field",), "binding": ("view_field",), "element": ("i32",),
        "change": ("rebind_owner",), "position": _ROUNDS}),

    # An adapter on the iterator of the answer of a `peek` call is refused. An answer that is a
    # plain fixed array is a copy, and is not refused.
    Known(1715, FALSE_REFUSAL, "CE2411", {
        "producer": ("peek_return_of_slice", "slice_of_peek_return"),
        "binding": ("walked_place",), "iterator": ("filter", "enumerate")}),
    Known(1715, FALSE_REFUSAL, "CE2411", {
        "storage": tuple(name for name in STORAGES if name not in _INLINE),
        "producer": ("peek_return",), "binding": ("walked_place",),
        "iterator": ("filter", "enumerate")}),
    Known(1715, FALSE_REFUSAL, "CE2411", {
        "storage": _INLINE, "producer": ("peek_return",), "binding": ("walked_place",),
        "iterator": ("filter", "enumerate"), "element": ("string", "struct")}),

    # A rebind of a view that `enumerate` walks is refused when the elements own.
    Known(1716, FALSE_REFUSAL, "CE2412", {
        "binding": ("walked_view",), "iterator": ("enumerate",), "element": ("string", "struct"),
        "change": VIEW_CHANGES, "position": ("before", "arm")}),
)


def with_known(cell: Cell, verdict: Verdict, known: tuple[Known, ...] = KNOWN_CELLS) -> Verdict:
    for entry in known:
        if entry.holds(cell, verdict):
            return entry.found()
    return verdict
