"""The check of a view and the check of a move, on SLIR (docs/design/ir.md 8.6, 8.13): the
one check of line 3 of the borrow rule, and the one check of a use after a move.
`touches.py` gives what a statement changes, `liveness.py` where a view can be read again,
`views.py` the faults of a view, `moves.py` the uses after a move, `destroys.py` what a call
destroys and the places that no `destroy` can name, `summary.py` what each function destroys
for its caller, and `report.py` the diagnostics."""

#: The codes that the checks on SLIR give: a change of a live view (CE2412), a move of a
#: place that a later part of the statement reads (CE2401), a reference beside a live
#: reference of the same storage (CE2403, CE2407), a use after a move or a `destroy`
#: (CE2405, CE2435, CE2406), and a `destroy` of a place that no check can follow (CE2450).
#: The gate of the SLIR stage (`slir/gate.py`) does not count an error with one of these
#: codes.
SLIR_CHECK_CODES = frozenset({"CE2412", "CE2401", "CE2403", "CE2407", "CE2405", "CE2435",
                              "CE2406", "CE2450"})
