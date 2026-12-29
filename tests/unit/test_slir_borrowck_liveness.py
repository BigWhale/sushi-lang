"""The liveness of locals over the blocks of a SLIR function (`slir/borrowck/liveness.py`).

A local is live after a statement when a path from there reads it before a write of the
whole local. The tests call a Python function over hand-built functions; they do not run
the compiler.
"""
from __future__ import annotations

from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.liveness import live_after
from sushi_lang.semantics.slir.ids import BlockId, LocalId

from tests.unit.test_slir_verifier import (
    BLANK, BOOL, SPAN, STRING, _block, _copy, _function, _goto, _ret, _set, _switch, _text)

V = LocalId(2)


def _read(target: int = 3) -> object:
    return _set(target, r.Use(_copy(2)))


def test_a_straight_block_is_live_to_the_last_read():
    function = _function([BLANK, STRING, STRING, STRING],
                         _block(0, _ret(), _text(2), _read(), _read(), _text(1)))
    live = live_after(function, frozenset({V}))
    assert V in live(BlockId(0), 0)
    assert V in live(BlockId(0), 1)
    assert V not in live(BlockId(0), 2)
    assert V not in live(BlockId(0), 3)


def test_a_write_of_the_whole_local_ends_its_life():
    function = _function([BLANK, STRING, STRING, STRING],
                         _block(0, _ret(), _text(2), _text(2), _read()))
    live = live_after(function, frozenset({V}))
    assert V not in live(BlockId(0), 0)
    assert V in live(BlockId(0), 1)


def test_a_read_in_one_arm_of_a_branch_keeps_the_local_live_before_it():
    function = _function([BLANK, BOOL, STRING, STRING],
                         _block(0, _switch(1, 1, 2), _text(2)),
                         _block(1, _goto(3), _read()),
                         _block(2, _goto(3)),
                         _block(3, _ret()))
    live = live_after(function, frozenset({V}))
    assert V in live(BlockId(0), 0)
    assert V not in live(BlockId(2), -1)
    assert V not in live(BlockId(1), 0)


def test_a_read_in_the_next_round_of_a_loop_is_live_at_the_end_of_this_round():
    function = _function([BLANK, BOOL, STRING, STRING],
                         _block(0, _goto(1), _text(2)),
                         _block(1, _switch(1, 3, 2), _read()),
                         _block(2, _goto(1), _text(1)),
                         _block(3, _ret()))
    live = live_after(function, frozenset({V}))
    assert V in live(BlockId(2), 0)
    assert V not in live(BlockId(3), -1)


def test_a_choice_follows_each_target():
    choice = tm.Choice((BlockId(1), BlockId(2)), SPAN)
    function = _function([BLANK, BOOL, STRING, STRING],
                         _block(0, choice, _text(2)),
                         _block(1, _ret()),
                         _block(2, _ret(), _read()))
    live = live_after(function, frozenset({V}))
    assert V in live(BlockId(0), 0)
    assert V in live(BlockId(0), 1)


def test_each_index_of_a_block_reads_one_walk_of_the_block():
    function = _function([BLANK, STRING, STRING, STRING],
                         _block(0, _ret(), _text(2), _read(), _text(1), _read(), _text(2)))
    live = live_after(function, frozenset({V}))
    assert [V in live(BlockId(0), index) for index in range(-1, 6)] == [
        False, True, True, True, False, False, False]
