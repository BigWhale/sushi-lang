"""The report of the check of a view and of a move (`slir/borrowck/report.py`) never names
an internal local (`_3`): a local with no source name is spelled by the source text of its
span. The tests call the report over hand-built faults; they do not run the compiler.
"""
from __future__ import annotations

import re

from sushi_lang.internals.report import Reporter, Span
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir.borrowck.moves import MoveFault
from sushi_lang.semantics.slir.borrowck.report import report, report_moves
from sushi_lang.semantics.slir.borrowck.touches import Touch
from sushi_lang.semantics.slir.borrowck.views import Fault
from sushi_lang.semantics.slir.function import SlirFunction, SlirLocal
from sushi_lang.semantics.slir.ids import BlockId, LocalId

from tests.unit.test_slir_verifier import BLANK, STRING, _block, _ret

SOURCE = ("fn g() ~:\n"
          "    let string n = get_w()??.name\n"
          "    println(n)\n")
CHANGE = Span(2, 20, 2, 34)
LOAN = Span(2, 5, 2, 34)
READ = Span(3, 5, 3, 15)
INTERNAL = re.compile(r"'_\d+'")


def _function() -> SlirFunction:
    locals_ = (SlirLocal(LocalId(0), BLANK, None, None),
               SlirLocal(LocalId(1), STRING, None, None),
               SlirLocal(LocalId(2), STRING, "n", None, view=True))
    return SlirFunction("unit$g", "g", "unit", (), locals_, (_block(0, _ret()),), BlockId(0))


def _texts(reporter: Reporter) -> list[str]:
    return [text for item in reporter.items
            for text in (item.message, *(sub.message for sub in item.sub))]


def _reporter() -> Reporter:
    return Reporter(source=SOURCE, filename="main")


def test_a_change_of_a_temporary_names_its_source_text():
    reporter = _reporter()
    change = Touch(p.Local(LocalId(1)), True, False, CHANGE, None)
    report(reporter, _function(), [Fault("CE2412", change, LocalId(2), LOAN, (READ,))])
    texts = _texts(reporter)
    assert texts, "the report gave no diagnostic"
    assert not [text for text in texts if INTERNAL.search(text)], texts
    assert any("get_w()??.name" in text for text in texts), texts


def test_a_second_reference_of_a_temporary_names_its_source_text():
    reporter = _reporter()
    change = Touch(p.Local(LocalId(1)), False, False, CHANGE, None)
    report(reporter, _function(), [Fault("CE2403", change, LocalId(1), LOAN, ())])
    texts = _texts(reporter)
    assert texts and not [text for text in texts if INTERNAL.search(text)], texts


def test_a_use_after_a_move_of_a_temporary_names_its_source_text():
    reporter = _reporter()
    fault = MoveFault("CE2405", READ, CHANGE, LocalId(1))
    report_moves(reporter, _function(), [fault])
    texts = _texts(reporter)
    assert texts and not [text for text in texts if INTERNAL.search(text)], texts
