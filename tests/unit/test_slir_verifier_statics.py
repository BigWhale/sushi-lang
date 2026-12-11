"""The SLIR verifier over hand-built functions that read a `Static` (docs/design/ir.md 8.4, 8.13).

A `Static` is the one read-only home of a constant in the module. A read of a part of it
passes. A write, a `poke` reference, a `Move`, a drop and an `Inout` argument of a part of
it are refused. Each test gives the per-function check one function; it calls a Python
function over data and does not run the compiler.
"""
from __future__ import annotations

import pytest

from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.verify_calls import DeclaredParams
from sushi_lang.semantics.typesys import ArrayType, BorrowMode, ReferenceType

from tests.unit.test_slir_verifier import (
    BAD, BLANK, I32, SPAN, _block, _dead, _function, _live, _local, _passes, _refused,
    _ret, _set,
)

READ_ONLY = "no change of a constant"

TABLE_TYPE = ArrayType(base_type=I32, size=2)
TABLE = p.Static(k.Aggregate(TABLE_TYPE, (k.Int(10, I32), k.Int(20, I32))), TABLE_TYPE)
FIRST = p.Index(TABLE, p.Const(k.Int(0, I32)))
BLANK_OUT = _set(0, r.Use(p.Const(k.Blank())))


def test_a_read_of_an_element_of_a_static_passes():
    _passes(_function([BLANK, I32], _block(
        0, _ret(), _live(1), _set(1, r.Use(p.Copy(FIRST))), _dead(1), BLANK_OUT)))


def test_a_peek_reference_into_a_static_passes():
    _passes(_function([BLANK, ReferenceType(I32, BorrowMode.PEEK)], _block(
        0, _ret(), _live(1), _set(1, r.Ref(FIRST, BorrowMode.PEEK)), _dead(1), BLANK_OUT)))


@pytest.mark.parametrize("place", [TABLE, FIRST], ids=["whole", "element"])
def test_a_write_into_a_static_is_refused(place: p.Place):
    value = r.Use(p.Const(k.Int(1, I32)) if place == FIRST else p.Const(TABLE.constant))
    _refused(_function([BLANK], _block(0, _ret(), st.Assign(place, value, BAD), BLANK_OUT)),
             READ_ONLY)


def test_a_poke_reference_into_a_static_is_refused():
    _refused(_function([BLANK, ReferenceType(I32, BorrowMode.POKE)], _block(
        0, _ret(), _live(1), _set(1, r.Ref(FIRST, BorrowMode.POKE), BAD), _dead(1),
        BLANK_OUT)), READ_ONLY)


def test_a_move_out_of_a_static_is_refused():
    _refused(_function([BLANK, TABLE_TYPE], _block(
        0, _ret(), _live(1), _set(1, r.Use(p.Move(TABLE)), BAD), _dead(1), BLANK_OUT)),
        READ_ONLY)


def test_a_drop_of_a_static_is_refused():
    _refused(_function([BLANK], _block(0, _ret(), st.Drop(FIRST, BAD), BLANK_OUT)),
             READ_ONLY)


def test_an_inout_argument_of_a_part_of_a_static_is_refused():
    call = st.Call(_local(1), st.Direct("unit$bump", "bump"),
                   ((p.Copy(FIRST), Convention.INOUT),), BAD)
    _refused(_function([BLANK, BLANK], _block(0, _ret(), _live(1), call, _dead(1), BLANK_OUT)),
             READ_ONLY, declared={"unit$bump": DeclaredParams((Convention.INOUT,))})
