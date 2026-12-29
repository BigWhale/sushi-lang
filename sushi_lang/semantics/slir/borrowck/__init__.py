"""The check of a view, on SLIR (docs/design/ir.md 8.6): the one check of line 3 of the
borrow rule. `touches.py` gives what a statement changes, `liveness.py` where a view can be
read again, `views.py` the faults, and `report.py` the diagnostics."""

#: The codes that the check of a view gives: a change of a live view (CE2412), and a reference
#: beside a live reference of the same storage (CE2403, CE2407). An error with one of these
#: codes does not stop the lowering and the check of the other bodies of the program.
SLIR_CHECK_CODES = frozenset({"CE2412", "CE2403", "CE2407"})


def errors_beyond_the_check(codes: object) -> bool:
    """Whether `codes`, the codes of the errors of a reporter, hold a code that the check of
    a view does not give."""
    return any(code not in SLIR_CHECK_CODES for code in codes)  # type: ignore[attr-defined]
