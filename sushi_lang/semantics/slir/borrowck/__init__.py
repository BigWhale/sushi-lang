"""The check of a view and the check of a move, on SLIR (docs/design/ir.md 8.6, 8.13).
`touches.py` gives what a statement changes, `storage.py` the storage that a view points at,
`views.py` the faults of a view, `moves.py` the uses after a move, `destroys.py` and
`summary.py` what a call destroys, and `report.py` the diagnostics."""
from sushi_lang.internals import errors as er

#: The codes that the checks on SLIR give: a change of a live view (CE2412), a move of a
#: place that a later part of the statement reads (CE2401), a reference beside a live
#: reference of the same storage (CE2403, CE2407), a use after a move or a `destroy`
#: (CE2405, CE2435, CE2406), and a `destroy` of a place that no check can follow (CE2450).
#: The gate of the SLIR stage (`slir/gate.py`) does not count an error with one of these
#: codes.
SLIR_CHECK_CODES = frozenset(entry.code for entry in (
    er.ERR.CE2412, er.ERR.CE2401, er.ERR.CE2403, er.ERR.CE2407, er.ERR.CE2405, er.ERR.CE2435,
    er.ERR.CE2406, er.ERR.CE2450))
