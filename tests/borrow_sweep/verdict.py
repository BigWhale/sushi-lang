"""The verdict on the outcomes of a cell, and the list of the known cells."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .axes import STORAGES, TABLE
from .cells import Cell, must_be_legal, must_be_refused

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

_CODE = re.compile(r"error \[(CE\d{4})\]")
_COMPILER_BUG = ("this is a bug in the Sushi compiler", "Traceback (most recent call last)")
_REPORT = re.compile(r"SUSHI_LEAKCHECK: leaked=(\d+) blocks=\d+ double_frees=(\d+) "
                     r"over_freed=(\d+).* guard=(\d)")


@dataclass(frozen=True)
class Compiled:
    exit: int                     # the exit code; -1 is a time-out
    stderr: str = ""

    @property
    def accepted(self) -> bool:
        return self.exit in (0, 1)           # 1 is a warning

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(sorted(set(_CODE.findall(self.stderr))))

    @property
    def is_internal_error(self) -> bool:
        return (any(mark in self.stderr for mark in _COMPILER_BUG)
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
    """The order of the entries of a map changes from run to run, so it is no difference."""
    if STORAGES[cell.storage].shape == TABLE:
        return sorted(view.splitlines()) == sorted(twin.splitlines())
    return view == twin


def judge_refusal(cell: Cell, compiled: Compiled) -> Verdict:
    """The verdict on a program that the compiler did not accept."""
    if compiled.is_internal_error:
        return Verdict(INTERNAL, ", ".join(compiled.codes) or f"exit {compiled.exit}")
    codes = ", ".join(compiled.codes)
    if not all(code.startswith(BORROW_FAMILY) for code in compiled.codes):
        return Verdict(GENERATOR_FAULT, f"the program is not valid: {codes}")
    return Verdict(FALSE_REFUSAL if must_be_legal(cell) else REFUSED, codes)


def judge(cell: Cell, view: Outcome, twin: Outcome | None) -> Verdict:
    """The verdict of the oracle, before the list of the known cells."""
    if view.ran is None:
        return judge_refusal(cell, view.compiled)
    if twin is None or twin.ran is None:
        if twin is not None and twin.compiled.is_internal_error:
            return Verdict(INTERNAL, "in the twin: " + ", ".join(twin.compiled.codes))
        codes = ", ".join(twin.compiled.codes) if twin is not None else "no twin"
        return Verdict(GENERATOR_FAULT, f"the twin is not valid: {codes}")
    if view.ran.fault:
        return Verdict(UNSOUND, view.ran.fault)
    if twin.ran.fault:
        return Verdict(UNSOUND, "in the twin: " + twin.ran.fault)
    if not same_output(cell, view.ran.stdout, twin.ran.stdout):
        return Verdict(UNSOUND, "the output is not the output of the twin")
    if must_be_refused(cell):
        return Verdict(MISSED_REFUSAL, "no error for a change of storage that the view reads later")
    return Verdict(PASS)


@dataclass(frozen=True)
class Known:
    """A fault that has an open issue. REMOVE the entry when the fix is merged."""
    issue: int
    kinds: tuple[str, ...]
    cells: dict[str, tuple[str, ...]]
    code: str = ""                # a code that the detail of the verdict must name

    def holds(self, cell: Cell, verdict: Verdict) -> bool:
        return verdict.kind in self.kinds and self.code in verdict.detail and all(
            getattr(cell, axis) in values for axis, values in self.cells.items())


_ROUNDS = ("before", "arm", "loop")

KNOWN_CELLS: tuple[Known, ...] = (
    # A `peek` return of a fixed array of a struct that owns is an internal error.
    Known(1693, (INTERNAL,), {"storage": ("fixed", "inline_field", "own_inline"),
                              "producer": ("peek_return", "slice_of_peek_return"),
                              "element": ("struct",)}, code="CE0158"),
    # A rebind of the view local that an iterator in a `let` walks is refused.
    Known(1708, (FALSE_REFUSAL,), {"binding": ("iterator_let",), "change": ("rebind_view",),
                                   "position": _ROUNDS}, code="CE2412"),
    # A walk of an inline fixed array has no loan, so a write of the whole array is accepted.
    Known(1710, (UNSOUND, MISSED_REFUSAL), {
        "storage": ("fixed", "inline_field", "own_inline"), "producer": ("place",),
        "binding": ("walked_place",), "change": ("rebind_owner",), "position": _ROUNDS}),
    # A view of the answer of a `peek` call over a plain fixed array reads a copy, and does not
    # show a later write of an element. A slice out of an `Own` of such an array is the same form:
    # `get` is the call.
    Known(1711, (UNSOUND,), {
        "storage": ("inline_field", "own_inline"), "element": ("i32",),
        "producer": ("peek_return", "slice_of_peek_return"),
        "change": ("write",), "position": _ROUNDS}),
    Known(1711, (UNSOUND,), {
        "storage": ("own_inline",), "element": ("i32",),
        "producer": ("slice", "slice_called_bound"), "binding": ("let", "rebind", "walked_view",
                                                                "walked_place", "peek_item",
                                                                "iterator_let"),
        "change": ("write",), "position": _ROUNDS}),
)


def with_known(cell: Cell, verdict: Verdict, known: tuple[Known, ...] = KNOWN_CELLS) -> Verdict:
    for entry in known:
        if entry.holds(cell, verdict):
            return Verdict(KNOWN, f"{verdict.kind}: {verdict.detail}", entry.issue)
    return verdict
