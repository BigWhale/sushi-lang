"""The check of a view and the check of a move, on SLIR (docs/design/ir.md 8.6, 8.13): the
one check of line 3 of the borrow rule, and the one check of a use after a move.
`touches.py` gives what a statement changes, `liveness.py` where a view can be read again,
`views.py` the faults of a view, `moves.py` the uses after a move, and `report.py` the
diagnostics."""

#: The codes that the checks on SLIR give: a change of a live view (CE2412), a move of a
#: place that a later part of the statement reads (CE2401), a reference beside a live
#: reference of the same storage (CE2403, CE2407), and a use after a move or a `destroy`
#: (CE2405, CE2435, CE2406). An error with one of these codes does not stop the lowering and
#: the check of the other bodies of the program.
SLIR_CHECK_CODES = frozenset({"CE2412", "CE2401", "CE2403", "CE2407", "CE2405", "CE2435",
                              "CE2406"})


def errors_beyond_the_check(codes: object) -> bool:
    """Whether `codes`, the codes of the errors of a reporter, hold a code that the check of
    a view does not give."""
    return any(code not in SLIR_CHECK_CODES for code in codes)  # type: ignore[attr-defined]
