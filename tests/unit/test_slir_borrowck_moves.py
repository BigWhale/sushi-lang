"""The check of a move on SLIR (`slir/borrowck/moves.py`), over hand-built functions.

A use of a local after a move of it on some path is one fault, with the span of the use and
the span of the move. The tests call a Python function over data; they do not run the
compiler.
"""
from __future__ import annotations

from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.destroys import Lasting, check_destroys
from sushi_lang.semantics.slir.borrowck.moves import Use, check_moves
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.typesys import DynamicArrayType, StructType

from tests.unit.test_slir_verifier import (
    BAD, BLANK, BOOL, GUARANTEED, I32, NAMED, OWNED, RESULT_STRING, SPAN, STRING, TWO, _block,
    _copy, _dead, _drop, _function, _goto, _live, _local, _move, _named, _part, _ret, _set,
    _switch, _text, _two)

MOVED = Span(3, 5, 3, 9)
BLANK_SPAN = Span(9, 1, 9, 2)
STRINGS = DynamicArrayType(STRING)


def _piece(local: int, index: int, span: Span = SPAN) -> p.Move:
    return p.Move(p.Field(_local(local), index), span)


def test_a_use_after_a_move_is_one_fault_with_the_use_and_the_move():
    faults = check_moves(_function(
        [BLANK, STRING, STRING, I32],
        _block(0, _ret(), _set(2, r.Use(p.Move(_local(1), MOVED))),
               _set(3, r.Len(_local(1)), BAD), _drop(2)),
        params=((1, OWNED),)))
    assert [(f.code, f.use, f.moved_at, f.local) for f in faults] == [
        ("CE2405", BAD, MOVED, LocalId(1))]


def test_the_span_of_the_operand_is_the_span_of_the_use():
    faults = check_moves(_function(
        [BLANK, STRING, STRING, STRING],
        _block(0, _ret(), _set(2, r.Use(p.Move(_local(1), MOVED))),
               _set(3, r.Use(p.Copy(_local(1), BAD))), _drop(2)),
        params=((1, OWNED),)))
    assert [(f.use, f.moved_at) for f in faults] == [(BAD, MOVED)]


def test_a_move_in_one_arm_and_a_use_after_the_join_is_a_fault():
    faults = check_moves(_function(
        [BLANK, BOOL, STRING, STRING, I32],
        _block(0, _switch(1, 2, 1), _live(2), _text(2)),
        _block(1, _goto(2), _set(3, r.Use(p.Move(_local(2), MOVED)))),
        _block(2, _ret(), _set(4, r.Len(_local(2)), BAD)),
        params=((1, GUARANTEED),)))
    assert [(f.code, f.use, f.moved_at, f.local) for f in faults] == [
        ("CE2405", BAD, MOVED, LocalId(2))]


def test_a_move_in_a_loop_round_moves_the_value_of_the_round_before():
    faults = check_moves(_function(
        [BLANK, BOOL, STRING, STRING],
        _block(0, _goto(1), _live(2), _text(2)),
        _block(1, _switch(1, 3, 2)),
        _block(2, _goto(1), _set(3, r.Use(p.Move(_local(2), MOVED)))),
        _block(3, _ret()),
        params=((1, GUARANTEED),)))
    assert [(f.code, f.use, f.moved_at, f.local) for f in faults] == [
        ("CE2405", MOVED, MOVED, LocalId(2))]


def test_a_rebind_makes_the_local_usable_again():
    assert check_moves(_function(
        [BLANK, STRING, STRING, I32],
        _block(0, _ret(), _set(2, r.Use(_move(1))), _text(1), _set(3, r.Len(_local(1))),
               _drop(2), _drop(1)),
        params=((1, OWNED),))) == []


def test_a_rebind_in_each_round_of_a_loop_makes_the_move_of_the_round_legal():
    assert check_moves(_function(
        [BLANK, BOOL, STRING, STRING],
        _block(0, _goto(1), _live(2), _text(2)),
        _block(1, _switch(1, 3, 2)),
        _block(2, _goto(1), _set(3, r.Use(_move(2))), _text(2)),
        _block(3, _ret()),
        params=((1, GUARANTEED),))) == []


def test_the_drop_of_a_whole_local_is_no_use():
    assert check_moves(_function(
        [BLANK, BOOL, STRING, STRING],
        _block(0, _switch(1, 2, 1), _live(2), _text(2)),
        _block(1, _goto(2), _set(3, r.Use(_move(2)))),
        _block(2, _ret(), st.DropIfSet(_local(2), LocalId(1), SPAN), st.StorageDead(
            LocalId(2), SPAN)),
        params=((1, GUARANTEED),))) == []


def test_the_receiver_of_a_nom_self_method_is_ce2435_with_the_method():
    taken = p.Move(_local(1), MOVED, method="close")
    faults = check_moves(_function(
        [BLANK, STRING, BLANK, I32],
        _block(0, _ret(), st.Call(_local(2), st.Direct("unit$close", "close"),
                                  ((taken, OWNED),), SPAN),
               _set(3, r.Len(_local(1)), BAD)),
        params=((1, OWNED),)))
    assert [(f.code, f.method) for f in faults] == [("CE2435", "close")]


def test_a_use_after_a_destroy_is_ce2406():
    destroy = st.Call(_local(2), st.Builtin(BuiltinMethod("array", "destroy", nom_self=False), ()),
                      ((_copy(1), Convention.INOUT),), MOVED)
    faults = check_moves(_function(
        [BLANK, STRINGS, BLANK, I32],
        _block(0, _ret(), destroy, _set(3, r.Len(_local(1)), BAD)),
        params=((1, OWNED),)))
    assert [(f.code, f.use, f.moved_at) for f in faults] == [("CE2406", BAD, MOVED)]


def _destroy(place: p.Place, span: Span = MOVED) -> st.Call:
    method = st.Builtin(BuiltinMethod("own", "destroy", nom_self=False), ())
    return st.Call(_local(2), method, ((p.Copy(place), Convention.INOUT),), span)


def _field(local: int, index: int) -> p.Field:
    return p.Field(_local(local), index)


def test_a_destroy_of_a_part_reaches_the_part_and_its_holder_and_no_sibling():
    faults = check_moves(_function(
        [BLANK, TWO, BLANK, I32, I32, I32],
        _block(0, _ret(), _destroy(_field(1, 0)), _set(3, r.Len(_field(1, 1)), SPAN),
               _set(4, r.Len(_field(1, 0)), BAD), _set(5, r.Len(_local(1)), BLANK_SPAN)),
        params=((1, OWNED),)))
    assert [(f.code, f.use, f.place) for f in faults] == [
        ("CE2406", BAD, _field(1, 0)), ("CE2406", BLANK_SPAN, _field(1, 0))]


def test_a_write_of_the_destroyed_part_or_of_its_holder_ends_the_event():
    for place in (_field(1, 0), _local(1)):
        assert check_moves(_function(
            [BLANK, TWO, BLANK, I32, TWO],
            _block(0, _ret(), _destroy(_field(1, 0)),
                   st.Assign(place, r.Use(p.Move(_local(4))), SPAN),
                   _set(3, r.Len(_local(1)), BAD)),
            params=((1, OWNED), (4, OWNED)))) == []


def test_a_move_of_a_sibling_after_a_destroy_still_moves_the_local():
    faults = check_moves(_function(
        [BLANK, TWO, BLANK, STRING, I32],
        _block(0, _ret(), _destroy(_field(1, 0), SPAN), _set(3, r.Use(_piece(1, 1, MOVED))),
               _set(4, r.Len(_field(1, 1)), BAD)),
        params=((1, OWNED),)))
    assert [(f.code, f.use) for f in faults] == [("CE2405", BAD)]


def test_the_drop_of_a_holder_is_a_use_only_when_a_drop_method_runs():
    function = _function(
        [BLANK, TWO, BLANK],
        _block(0, _ret(), _destroy(_field(1, 0)), _drop(1)), params=((1, OWNED),))
    assert check_moves(function) == []
    faults = check_moves(function, runs_drop=lambda place: place == _local(1))
    assert [(f.code, f.use, f.how) for f in faults] == [("CE2406", MOVED, Use.DROP)]


def test_a_destroy_of_an_element_is_refused_and_ends_nothing():
    element = p.Index(_local(1), p.Const(k.Int(0, I32)))
    function = _function(
        [BLANK, STRINGS, BLANK, I32],
        _block(0, _ret(), _destroy(element), _set(3, r.Len(_local(1)), BAD)),
        params=((1, OWNED),))
    assert [(f.span, f.place, f.why) for f in check_destroys(function)] == [
        (MOVED, element, Lasting.ELEMENT)]
    assert check_moves(function) == []


def test_two_moves_of_the_disjoint_parts_of_one_root_in_one_block_are_one_take():
    assert check_moves(_function(
        [BLANK, TWO, STRING, STRING],
        _block(0, _ret(), _set(2, r.Use(_piece(1, 0))), _set(3, r.Use(_piece(1, 1)))),
        params=((1, OWNED),))) == []


def test_a_second_move_of_the_same_part_is_a_fault():
    faults = check_moves(_function(
        [BLANK, TWO, STRING, STRING],
        _block(0, _ret(), _set(2, r.Use(_piece(1, 0, MOVED))),
               _set(3, r.Use(_piece(1, 0, BAD)))),
        params=((1, OWNED),)))
    assert [(f.use, f.moved_at) for f in faults] == [(BAD, MOVED)]


def test_a_move_of_a_payload_moves_its_whole_local():
    payload = p.Move(p.Field(p.Downcast(_local(1), "Ok"), 0), MOVED)
    faults = check_moves(_function(
        [BLANK, RESULT_STRING, STRING, I32],
        _block(0, _ret(), _set(2, r.Use(payload)), _set(3, r.Discriminant(_local(1)), BAD)),
        params=((1, OWNED),)))
    assert [(f.use, f.moved_at) for f in faults] == [(BAD, MOVED)]


def test_a_drop_of_an_element_after_a_move_of_its_array_is_a_fault():
    faults = check_moves(_function(
        [BLANK, STRINGS, STRINGS],
        _block(0, _ret(), _set(2, r.Use(p.Move(_local(1), MOVED))),
               st.Drop(p.Index(_local(1), p.Const(k.Int(0, I32))), BAD)),
        params=((1, OWNED),)))
    assert [(f.use, f.moved_at) for f in faults] == [(BAD, MOVED)]


def test_two_uses_after_one_move_are_two_faults():
    faults = check_moves(_function(
        [BLANK, STRING, STRING, I32, I32],
        _block(0, _ret(), _set(2, r.Use(p.Move(_local(1), MOVED))),
               _set(3, r.Len(_local(1)), BAD), _set(4, r.Len(_local(1)), SPAN)),
        params=((1, OWNED),)))
    assert [f.use for f in faults] == [BAD, SPAN]


# -- the parts of one root (ir.md 8.13), over the functions of the verifier tests ----------

def _faulted(function) -> None:
    """`function` has one use after a move, at `BAD`."""
    assert [fault.use for fault in check_moves(function)] == [BAD]


def test_a_move_of_a_field_moves_its_whole_local():
    """No local is moved in part: a read of a sibling field after the move is refused."""
    _faulted(_function(
        [BLANK, NAMED, STRING, I32],
        _block(0, _ret(), _set(2, r.Use(p.Move(p.Field(_local(1), 0)))),
               _set(3, r.Use(p.Copy(p.Field(_local(1), 1))), BAD), _drop(2)),
        params=((1, OWNED),),
    ))


def test_a_drop_of_a_field_after_a_move_of_its_struct_is_faulted():
    _faulted(_function([BLANK, NAMED, STRING, NAMED], _block(
        0, _ret(), *_named(1), _live(3), _set(3, r.Use(_move(1))),
        st.Drop(p.Field(_local(1), 0), BAD))))


def test_a_move_of_a_part_of_a_moved_part_is_faulted():
    nested = StructType(name="$Tuple<$Tuple<string, string>, string>",
                        fields=(("0", TWO), ("1", STRING)))
    _faulted(_function([BLANK, nested, TWO, STRING, STRING, STRING, TWO, STRING], _block(
        0, _ret(), *_two(2), _live(5), _text(5), _live(1),
        _set(1, r.Aggregate(r.AggTuple(nested), (_move(2), _move(5)))), _dead(5), _dead(2),
        _live(6), _set(6, r.Use(_part(1, 0))),
        _live(7), _set(7, r.Use(p.Move(p.Field(p.Field(_local(1), 0), 1))), BAD))))


def test_a_read_of_the_root_between_two_part_moves_is_faulted():
    function = _function([BLANK, TWO, STRING, STRING, STRING, STRING, STRING], _block(
        0, _ret(), *_two(1), _live(4), _live(5), _set(4, r.Use(_part(1, 0))),
        _live(6), _set(6, r.Use(p.Copy(p.Field(_local(1), 1))), BAD),
        _set(5, r.Use(_part(1, 1)))))
    _faulted(function)


def test_a_part_move_in_a_later_block_is_faulted():
    function = _function([BLANK, TWO, STRING, STRING, STRING, STRING],
                         _block(0, _goto(1), *_two(1), _live(4), _live(5),
                                _set(4, r.Use(_part(1, 0)))),
                         _block(1, _ret(), _set(5, r.Use(_part(1, 1)), BAD),
                                _drop(5), _dead(5), _drop(4), _dead(4), _dead(1),
                                _set(0, r.Use(p.Const(k.Blank())))))
    _faulted(function)
