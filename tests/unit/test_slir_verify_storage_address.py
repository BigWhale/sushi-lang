"""The rule "no use of a local outside its storage" of the SLIR verifier for an address
(docs/design/ir.md 8.13), over hand-built functions: no statement reads a view through a slice
or a reference of a local after the storage of that local ended on some path (#1685).

A correct lowering never writes such a read, so no fixture can show the rule refuse. The tests
call a Python function over data; they do not run the compiler.
"""
from __future__ import annotations

from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.views import check_views
from sushi_lang.semantics.slir.function import SlirFunction, SlirLocal
from sushi_lang.semantics.slir.ids import BlockId, BorrowId, LocalId
from sushi_lang.semantics.typesys import (
    ArrayType, BorrowMode, BuiltinType, DynamicArrayType)

from tests.unit.test_slir_verifier import (
    BAD, BLANK, BOOL, I32, SPAN, _block, _copy, _dead, _goto, _live, _local, _passes, _refused, _ret,
    _set, _switch,
)

ENDED = "no use of a local outside its storage"
CELLS, VIEW = ArrayType(I32, 4), DynamicArrayType(I32)
ZERO, TWO = (p.Const(k.Int(at, BuiltinType.I64)) for at in (0, 2))


def _function(types, *blocks, views=(), names=None, params=()) -> SlirFunction:
    named = names or {}
    return SlirFunction(
        "unit$probe", "probe", "unit", tuple((LocalId(at), how) for at, how in params),
        tuple(SlirLocal(LocalId(at), ty, named.get(at), None, view=at in views)
              for at, ty in enumerate(types)), blocks, BlockId(0))


def _cells(dest: int) -> st.Assign:
    one = p.Const(k.Int(1, I32))
    return _set(dest, r.Aggregate(r.AggArray(CELLS, (r.RunOne(),) * 4), (one,) * 4))


def _begin(view: int, owner: int) -> st.BeginBorrow:
    return st.BeginBorrow(BorrowId(view), (_local(owner),), BorrowMode.PEEK, LocalId(view), SPAN)


def _slice(dest: int, base) -> st.Assign:
    return _set(dest, r.Slice(base, ZERO, TWO))


def _read(dest: int, view: int, span=SPAN) -> st.Assign:
    return _set(dest, r.Use(p.Copy(p.Index(_local(view), ZERO))), span)


def _blank() -> st.Assign:
    return _set(0, r.Use(p.Const(k.Blank())))


def _sliced(*after) -> SlirFunction:
    """`_1` holds an array, `_2` is a slice of it, `_3` reads the slice, `_4` is another view."""
    return _function(
        [BLANK, CELLS, VIEW, I32, VIEW],
        _block(0, _ret(), _live(1), _cells(1), _live(2), _begin(2, 1),
               _slice(2, _local(1)), *after, _blank()),
        views={2, 4})


def test_a_read_of_a_slice_before_the_end_of_the_storage_passes():
    _passes(_sliced(_live(3), _read(3, 2), _dead(3), _dead(2), _dead(1)))


def test_a_read_of_a_slice_after_the_end_of_the_storage_is_refused():
    _refused(_sliced(_dead(1), _live(3), _read(3, 2, BAD), _dead(3), _dead(2)), ENDED)


def test_a_slice_of_a_slice_reads_the_storage_of_the_first_one():
    copy = (_live(4), _begin(4, 1), _slice(4, _local(2)), _dead(2))
    _passes(_sliced(*copy, _live(3), _read(3, 4), _dead(3), _dead(4), _dead(1)))
    _refused(_sliced(*copy, _dead(1), _live(3), _read(3, 4, BAD), _dead(3), _dead(4)), ENDED)


def test_a_view_that_no_statement_reads_after_the_end_passes():
    _passes(_sliced(_dead(1), _dead(2)))


def test_the_end_of_the_storage_on_one_path_is_refused():
    ended = _function(
        [BLANK, CELLS, VIEW, I32, BOOL],
        _block(0, _switch(4, 2, 1), _live(1), _cells(1), _live(2), _begin(2, 1),
               _slice(2, _local(1))),
        _block(1, _goto(3), _dead(1)),
        _block(2, _goto(3)),
        _block(3, _ret(), _live(3), _read(3, 2, BAD), _dead(3), _dead(2), _blank()),
        views={2}, names={4: "c"}, params=((4, Convention.GUARANTEED),))
    _refused(ended, ENDED)


def test_a_reference_reads_the_storage_of_its_place():
    def referred(*after) -> SlirFunction:
        return _function(
            [BLANK, CELLS, CELLS, I32],
            _block(0, _ret(), _live(1), _cells(1), _live(2), _begin(2, 1),
                   _set(2, r.Ref(_local(1), BorrowMode.PEEK)), *after, _blank()))
    _passes(referred(_live(3), _read(3, 2), _dead(3), _dead(2), _dead(1)))
    _refused(referred(_dead(1), _live(3), _read(3, 2, BAD), _dead(3), _dead(2)), ENDED)


def test_a_new_value_of_the_storage_under_a_live_view_is_a_change():
    """The next round of a loop starts the storage again (CE2412)."""
    def loop(*before, after=()) -> SlirFunction:
        return _function(
            [BLANK, CELLS, VIEW, I32, BOOL],
            _block(0, _goto(1), _live(2), _begin(2, 1), _slice(2, _local(1))),
            _block(1, _switch(4, 2, 1), *before, _live(1), _cells(1), *after, _begin(2, 1),
                   _slice(2, _local(1))),
            _block(2, _ret(), _blank()),
            views={2}, names={4: "c"}, params=((4, Convention.GUARANTEED),))
    read = (_live(3), _read(3, 2), _dead(3))

    def codes(function):
        return [fault.code for fault in check_views(function, var_changes=lambda _: ())]
    assert codes(loop(*read)) == []
    assert codes(loop(after=read)) == ["CE2412"]


def test_a_copy_of_a_view_keeps_its_address():
    copy = (_live(4), _begin(4, 1), _set(4, r.Use(_copy(2))))
    _refused(_sliced(*copy, _dead(1), _live(3), _read(3, 4, BAD), _dead(3), _dead(4), _dead(2)),
             ENDED)
