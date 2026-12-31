"""What a SLIR statement touches (`slir/borrowck/touches.py`), over hand-built statements.

A touch is a place that a statement writes, moves or frees: the four kinds of statement, a
write through an address local, and a call that changes a unit `var`. The tests call a
Python function over data; they do not run the compiler.
"""
from __future__ import annotations

from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.touches import Touch, touches
from sushi_lang.semantics.slir.ids import LocalId


from tests.unit.test_slir_verifier import GUARANTEED, I32, SPAN, _copy, _local, _move

NONE: dict[LocalId, tuple[p.Place, ...]] = {}


def _no_var(_call: st.Call) -> tuple[tuple[p.Place, bool], ...]:
    return ()


def _of(stmt: st.SlirStatement, addresses=NONE, var_changes=_no_var) -> list[Touch]:
    return list(touches(stmt, addresses=addresses, var_changes=var_changes))


def test_a_write_of_a_place_touches_it():
    stmt = st.Assign(p.Field(_local(1), 0), r.Use(p.Const(k.Int(3, I32))),
                     SPAN, st.ChangeOrigin.PLACE_WRITE)
    assert _of(stmt) == [Touch(p.Field(_local(1), 0), False, False, SPAN,
                               st.ChangeOrigin.PLACE_WRITE)]


def test_a_move_touches_its_place():
    stmt = st.Assign(_local(2), r.Use(_move(1)), SPAN)
    assert Touch(_local(1), False, True, SPAN, None) in _of(stmt)


def test_a_drop_frees_its_place():
    stmt = st.Drop(_local(1), SPAN, st.ChangeOrigin.SCOPE_END)
    assert _of(stmt) == [Touch(_local(1), True, False, SPAN, st.ChangeOrigin.SCOPE_END)]


def test_an_inout_argument_is_a_change_that_can_free():
    stmt = st.Call(_local(3), st.Direct("unit$poke", "poke"),
                   ((_copy(1), Convention.INOUT), (_copy(2), GUARANTEED)), SPAN,
                   st.ChangeOrigin.POKE_ARGUMENT)
    found = _of(stmt)
    assert Touch(_local(1), True, False, SPAN, st.ChangeOrigin.POKE_ARGUMENT) in found
    assert all(touch.place != _local(2) for touch in found)


def test_a_write_through_an_address_local_touches_the_place_of_its_ref():
    target = p.Field(_local(1), 1)
    stmt = st.Assign(p.Field(p.Deref(_local(4)), 0),
                     r.Use(p.Const(k.Int(3, I32))), SPAN,
                     st.ChangeOrigin.PLACE_WRITE)
    found = _of(stmt, addresses={LocalId(4): (target,)})
    assert Touch(p.Field(target, 0), False, False, SPAN, st.ChangeOrigin.PLACE_WRITE) in found


def test_a_call_that_changes_a_var_touches_the_place_of_its_row():
    stmt = st.Call(_local(3), st.Direct("unit$bump", "bump"), (), SPAN)
    field = p.Field(p.Global("unit$G", I32), 0)
    found = _of(stmt, var_changes=lambda call: ((field, True),))
    assert [touch for touch in found if p.root_of(touch.place) != _local(3)] == [
        Touch(field, True, False, SPAN, st.ChangeOrigin.VAR_BY_CALL)]


def test_a_call_that_writes_a_plain_part_of_a_var_frees_nothing():
    stmt = st.Call(_local(3), st.Direct("unit$bump", "bump"), (), SPAN)
    field = p.Field(p.Global("unit$G", I32), 1)
    found = _of(stmt, var_changes=lambda call: ((field, False),))
    assert Touch(field, False, False, SPAN, st.ChangeOrigin.VAR_BY_CALL) in found


def test_a_user_operator_that_changes_a_var_touches_the_place_of_its_row():
    stmt = st.Assign(_local(3), r.Binary("==", _copy(1), _copy(2), user=True), SPAN)
    found = _of(stmt, var_changes=lambda node: ((p.Global("unit$G", I32), True),))
    assert Touch(p.Global("unit$G", I32), True, False, SPAN, st.ChangeOrigin.VAR_BY_CALL) in found


def test_a_drop_whose_drop_body_changes_a_var_touches_the_place_of_its_row():
    stmt = st.Drop(_local(1), SPAN, st.ChangeOrigin.SCOPE_END)
    found = _of(stmt, var_changes=lambda node: ((p.Global("unit$G", I32), True),))
    assert Touch(p.Global("unit$G", I32), True, False, SPAN, st.ChangeOrigin.VAR_BY_DROP) in found
