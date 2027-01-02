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
from sushi_lang.semantics.typesys import (
    ArrayType, BorrowMode, BuiltinType, DynamicArrayType, StructType, Type)

from tests.unit.test_slir_verifier import (
    BLANK, GUARANTEED, I32, SPAN, STRING, _block, _copy, _goto, _live, _local, _ret, _set,
    _switch, _text)

CHANGE = Span(5, 5, 5, 20)
READS = (Span(6, 5, 6, 9), Span(7, 5, 7, 9), Span(8, 5, 8, 9))
PAIR = StructType(name="Pair", fields=(("left", STRING), ("right", STRING)))
STRINGS = DynamicArrayType(STRING)
I64 = BuiltinType.I64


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


HELD = StructType(name="Held", fields=(("count", I32), ("cells", ArrayType(I32, 4)),
                                       ("items", DynamicArrayType(I32)), ("name", STRING)))


def _plain(place: p.Place) -> st.Assign:
    return st.Assign(place, r.Use(p.Const(k.Int(7, I32))), CHANGE)


def _under_a_view_of_a_struct(changed: p.Place) -> int:
    return len(_check(_live(1), *_viewed(_local(1), _local(1)), _plain(changed), _read(READS[0]),
                      types=[BLANK, HELD, HELD, BLANK]))


def test_a_write_of_a_plain_part_under_a_view_of_a_struct_is_a_fault():
    zero = p.Const(k.Int(0, I64))
    assert _under_a_view_of_a_struct(p.Field(_local(1), 0)) == 1
    assert _under_a_view_of_a_struct(p.Field(_local(1), 1)) == 1
    assert _under_a_view_of_a_struct(p.Index(p.Field(_local(1), 1), zero)) == 1


def test_a_write_behind_a_descriptor_under_a_view_of_a_struct_is_no_fault():
    zero = p.Const(k.Int(0, I64))
    assert _under_a_view_of_a_struct(p.Index(p.Field(_local(1), 2), zero)) == 0


def test_a_whole_write_reaches_a_spine_region_and_a_write_of_an_element_does_not():
    zero = p.Const(k.Int(0, I64))
    spine = st.BeginBorrow(BorrowId(0), (_local(1),), BorrowMode.PEEK, LocalId(2), SPAN,
                           spine=True)
    for changed, faults in ((_local(1), 1), (p.Index(_local(1), zero), 0)):
        assert len(_check(_live(1), _live(2), spine, _set(2, r.Use(zero)), _plain(changed),
                          _read(READS[0]), types=[BLANK, ArrayType(I32, 4), I64, BLANK])) == faults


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


def _poke_through(address: int) -> st.Call:
    return st.Call(_local(3), st.Direct("unit$poke", "poke"),
                   ((p.Copy(_local(address)), Convention.INOUT),), CHANGE,
                   st.ChangeOrigin.METHOD)


def _alternative(index: int, written: int, viewed: int) -> SlirBlock:
    return _block(index, _goto(3), _live(4), _set(4, r.Ref(_local(written), BorrowMode.POKE)),
                  _live(2), _begin(2, _local(viewed)), _set(2, r.Use(p.Copy(_local(viewed)))))


def test_a_write_through_a_reference_and_a_view_of_one_path_are_disjoint():
    function = _function(
        [I32, STRINGS, STRINGS, BLANK, STRINGS, STRINGS], {2},
        _block(0, _switch(0, 1, 2), _live(1), _live(5)),
        _alternative(1, 1, 5), _alternative(2, 5, 1),
        _block(3, _ret(), _poke_through(4), _read(READS[0])))
    assert check_views(function, var_changes=_no_var) == []


def test_a_write_through_a_reference_on_another_path_of_the_view_is_a_fault():
    function = _function(
        [I32, STRINGS, STRINGS, BLANK, STRINGS, STRINGS], {2},
        _block(0, _switch(0, 1, 2), _live(1), _live(5)),
        _alternative(1, 1, 1), _alternative(2, 5, 1),
        _block(3, _ret(), _poke_through(4), _read(READS[0])))
    assert len(check_views(function, var_changes=_no_var)) == 1


def test_a_write_through_a_value_slot_of_a_map_reaches_no_key():
    slot = p.Index(_local(1), p.ANY_SLOT)
    key = p.Index(_local(1), p.KEY_SLOT)
    assert _check(*_viewed(key, key), _poke(slot), _read(READS[0]),
                  types=[BLANK, STRINGS, STRING, BLANK]) == []
    assert len(_check(*_viewed(key, key), _poke(_local(1)), _read(READS[0]),
                      types=[BLANK, STRINGS, STRING, BLANK])) == 1


def test_a_view_of_a_reference_reads_the_place_of_the_reference():
    faults = _check(_live(1), _text(1), _live(4), _set(4, r.Ref(_local(1), BorrowMode.PEEK)),
                    *_viewed(_local(4), _local(4)), _poke(_local(1)), _read(READS[0]),
                    types=[BLANK, STRING, STRING, BLANK, STRING])
    assert len(faults) == 1
    assert faults[0].reads == (READS[0],)


def _three(view: int, owner: int) -> st.Call:
    return st.Call(_local(3), st.Direct("unit$three", "three"),
                   ((_copy(view), GUARANTEED), (p.Copy(_local(owner)), Convention.INOUT)),
                   CHANGE, st.ChangeOrigin.POKE_ARGUMENT)


def test_a_call_that_changes_the_owner_of_its_own_argument_is_a_fault():
    faults = _check(_live(1), _text(1), *_viewed(_local(1), _local(1)), _three(2, 1))
    assert len(faults) == 1
    assert faults[0].reads == (CHANGE,)


def test_a_call_that_changes_another_owner_of_its_argument_is_no_fault():
    assert _check(_live(1), _text(1), _live(4), _text(4), *_viewed(_local(1), _local(1)),
                  _three(2, 4), types=[BLANK, STRING, STRING, BLANK, STRING]) == []


def test_the_length_of_a_walk_is_reached_by_a_change_of_the_container_only():
    zero = p.Index(_local(1), p.Const(k.Int(0, I32)))
    types: list[Type] = [BLANK, STRINGS, I64, BLANK]
    spine = st.BeginBorrow(BorrowId(0), (_local(1),), BorrowMode.PEEK, LocalId(2), SPAN,
                           spine=True)
    walk = [_live(2), spine, _set(2, r.Len(_local(1)))]
    assert _check(*walk, _poke(zero), _read(READS[0]), types=types) == []
    assert len(_check(*walk, _poke(_local(1)), _read(READS[0]), types=types)) == 1


def test_a_view_of_a_view_reads_the_loans_of_the_first_view():
    read_four = st.Call(_local(3), st.Direct("unit$read", "read"), ((_copy(4), GUARANTEED),),
                        READS[0])
    function = _function([BLANK, STRING, STRING, BLANK, STRING], {2, 4}, _block(
        0, _ret(), _live(1), _text(1), *_viewed(_local(1), _local(1)), _live(4),
        _begin(4, _local(2)), _set(4, r.Use(_copy(2))), _poke(_local(1)), read_four))
    faults = check_views(function, var_changes=_no_var)
    assert [fault.view for fault in faults] == [LocalId(4)]


def test_a_call_that_rebinds_its_view_argument_and_changes_the_owner_is_a_fault():
    rebind = st.Call(_local(2), st.Direct("unit$renew", "renew"),
                     ((_copy(2), GUARANTEED), (p.Copy(_local(1)), Convention.INOUT)),
                     CHANGE, st.ChangeOrigin.POKE_ARGUMENT)
    faults = _check(_live(1), _text(1), *_viewed(_local(1), _local(1)), rebind)
    assert [fault.view for fault in faults] == [LocalId(2)]


def test_a_write_through_a_reference_after_a_change_of_its_owner_is_a_fault():
    faults = _check(_live(1), _text(1), _live(4), _begin(4, _local(1)),
                    _set(4, r.Ref(_local(1), BorrowMode.POKE)), _poke(_local(1)),
                    st.Drop(_local(4), READS[0]), _text(4),
                    types=[BLANK, STRING, STRING, BLANK, STRING])
    assert [fault.view for fault in faults] == [LocalId(4)]


def test_a_call_that_changes_a_var_which_it_takes_inout_is_a_fault():
    var = p.Global("unit$G", STRING)
    grown = st.Call(_local(3), st.Direct("unit$grown", "grown"),
                    ((p.Copy(var), Convention.INOUT),), CHANGE, st.ChangeOrigin.POKE_ARGUMENT,
                    ((var, True),))
    function = _function([BLANK, STRING, STRING, BLANK], set(), _block(0, _ret(), grown))
    faults = check_views(function, var_changes=lambda call: call.vars_changed)
    assert [(fault.view, fault.change.place, fault.reads) for fault in faults] == [
        (None, var, (CHANGE,))]


def test_a_call_that_changes_another_var_than_it_takes_inout_is_no_fault():
    var, other = p.Global("unit$G", STRING), p.Global("unit$H", STRING)
    grown = st.Call(_local(3), st.Direct("unit$grown", "grown"),
                    ((p.Copy(var), Convention.INOUT),), CHANGE, st.ChangeOrigin.POKE_ARGUMENT,
                    ((other, True),))
    function = _function([BLANK, STRING, STRING, BLANK], set(), _block(0, _ret(), grown))
    assert check_views(function, var_changes=lambda call: call.vars_changed) == []


def test_a_region_with_no_spine_mark_is_reached_by_a_change_of_a_part():
    zero = p.Index(_local(1), p.Const(k.Int(0, I32)))
    types: list[Type] = [BLANK, STRINGS, I64, BLANK]
    walk = [_live(2), _begin(2, _local(1)), _set(2, r.Len(_local(1)))]
    assert len(_check(*walk, _poke(zero), _read(READS[0]), types=types)) == 1


def test_a_call_that_changes_a_var_which_it_takes_by_peek_is_a_fault():
    var = p.Global("unit$G", STRING)
    read = st.Call(_local(3), st.Direct("unit$read", "read"),
                   ((p.Copy(var), Convention.IN_GUARANTEED),), CHANGE, None, ((var, True),))
    function = _function([BLANK, STRING, STRING, BLANK], set(), _block(0, _ret(), read))
    faults = check_views(function, var_changes=lambda call: call.vars_changed)
    assert [(fault.view, fault.change.place) for fault in faults] == [(None, var)]
