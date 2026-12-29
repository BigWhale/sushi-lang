"""The check of a view on SLIR (`slir/borrowck/views.py`), over hand-built functions.

A change that touches a loan of a view, with a later read of the view, is one fault, with
each read that the change reaches. The tests call a Python function over data; they do not
run the compiler.
"""
from __future__ import annotations

from typing import Optional

from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.views import check_views
from sushi_lang.semantics.slir.function import SlirBlock, SlirFunction, SlirLocal
from sushi_lang.semantics.slir.ids import BlockId, BorrowId, LocalId
from sushi_lang.semantics.typesys import BorrowMode, DynamicArrayType, StructType, Type

from tests.unit.test_slir_verifier import (
    BLANK, GUARANTEED, I32, SPAN, STRING, _block, _copy, _live, _local, _ret, _set, _text)

CHANGE = Span(5, 5, 5, 20)
READS = (Span(6, 5, 6, 9), Span(7, 5, 7, 9), Span(8, 5, 8, 9))
PAIR = StructType(name="Pair", fields=(("left", STRING), ("right", STRING)))
STRINGS = DynamicArrayType(STRING)


def _function(types: list[Type], views: set[int], *blocks: SlirBlock) -> SlirFunction:
    locals_ = tuple(SlirLocal(LocalId(index), ty, None, None, view=index in views)
                    for index, ty in enumerate(types))
    return SlirFunction("unit$probe", "probe", "unit", (), locals_, blocks, BlockId(0))


def _begin(view: int, *loans: p.Place) -> st.BeginBorrow:
    return st.BeginBorrow(BorrowId(0), loans, BorrowMode.PEEK, LocalId(view), SPAN)


def _poke(place: p.Place, span: Span = CHANGE) -> st.Call:
    return st.Call(_local(3), st.Direct("unit$poke", "poke"), ((p.Copy(place), Convention.INOUT),),
                   span, st.ChangeOrigin.POKE_ARGUMENT)


def _read(span: Span) -> st.Call:
    return st.Call(_local(3), st.Direct("unit$read", "read"), ((_copy(2), GUARANTEED),), span)


def _no_var(_call: st.Call) -> tuple[str, ...]:
    return ()


def _check(*statements: st.SlirStatement, types: Optional[list[Type]] = None):
    function = _function(types or [BLANK, STRING, STRING, BLANK], {2},
                         _block(0, _ret(), *statements))
    return check_views(function, var_changes=_no_var)


def _viewed(owner: p.Place, loan: p.Place) -> list[st.SlirStatement]:
    return [_live(2), _begin(2, loan), _set(2, r.Use(p.Copy(owner)))]


def test_a_change_in_an_open_loan_with_a_later_read_is_one_fault():
    faults = _check(_live(1), _text(1), *_viewed(_local(1), _local(1)), _poke(_local(1)),
                    _read(READS[0]))
    assert len(faults) == 1
    assert faults[0].code == "CE2412"
    assert faults[0].view == LocalId(2)
    assert faults[0].change.span == CHANGE
    assert faults[0].reads == (READS[0],)


def test_a_change_after_the_last_read_is_no_fault():
    assert _check(_live(1), _text(1), *_viewed(_local(1), _local(1)), _read(READS[0]),
                  _poke(_local(1))) == []


def test_a_change_of_a_sibling_field_is_no_fault():
    left, right = p.Field(_local(1), 0), p.Field(_local(1), 1)
    assert _check(*_viewed(left, left), _poke(right), _read(READS[0]),
                  types=[BLANK, PAIR, STRING, BLANK]) == []


def test_two_indexes_of_one_array_are_one_place():
    zero = p.Index(_local(1), p.Const(k.Int(0, I32)))
    one = p.Index(_local(1), p.Const(k.Int(1, I32)))
    faults = _check(*_viewed(zero, zero), _poke(one), _read(READS[0]),
                    types=[BLANK, STRINGS, STRING, BLANK])
    assert len(faults) == 1


def test_a_change_that_reaches_three_reads_is_one_fault_with_three_reads():
    faults = _check(_live(1), _text(1), *_viewed(_local(1), _local(1)), _poke(_local(1)),
                    *(_read(span) for span in READS))
    assert len(faults) == 1
    assert faults[0].reads == READS
