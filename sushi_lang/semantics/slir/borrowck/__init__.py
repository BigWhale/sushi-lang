"""The check of a view, on SLIR (docs/design/ir.md 8.6): the one check of line 3 of the
borrow rule. `touches.py` gives what a statement changes, `liveness.py` where a view can be
read again, `views.py` the faults, and `report.py` the diagnostics."""

#: The codes that the check of a view gives. A body of the borrow pass whose only errors have
#: these codes still lowers and is checked, and so does each other body of the program.
SLIR_CHECK_CODES = frozenset({"CE2412"})


def errors_beyond_the_check(codes: object) -> bool:
    """Whether `codes`, the codes of the errors of a reporter, hold a code that the check of
    a view does not give."""
    return any(code not in SLIR_CHECK_CODES for code in codes)  # type: ignore[attr-defined]
