"""The `address_of` rows of the get-outs of a slot (docs/design/ir.md 8.6, 8.13).

The row of `get`, `first` or `last` answers `Maybe` of the address of the slot, and reads its
receiver where it is (`InGuaranteed`), as a `cursor_next` row does. The emitter tables of the
families hold the names of `SLOT_GET_OUTS` and no other name.
"""
from __future__ import annotations

import pytest

from sushi_lang.backend.generics.hashmap import HASHMAP_SLOT_GET_OUTS
from sushi_lang.backend.generics.list import LIST_SLOT_GET_OUTS
from sushi_lang.semantics import method_effects as me
from sushi_lang.semantics.generics.maybe import ensure_maybe_type_in_table
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.passes.collect import EnumTable
from sushi_lang.semantics.passes.types.method_registry import METHOD_TYPE_REGISTRY
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.typesys import PointerType

from tests.unit.test_slir_verifier import (
    BAD, BLANK, FOUR, GUARANTEED, I32, IN_GUARANTEED, INOUT, MAP_I32, _block, _copy, _function,
    _local, _passes, _refused, _ret, _set,
)

ROWS = sorted((family, name) for family, names in me.SLOT_GET_OUTS.items() for name in names)


def _method(family: str, name: str):
    return METHOD_TYPE_REGISTRY.family(family).callee(name)


@pytest.mark.parametrize("family, name", ROWS)
def test_the_row_reads_its_receiver_where_it_is(family, name):
    method = _method(family, name)
    row = me.address_row(method)
    assert me.gets_a_slot(method) and me.gets_a_slot(row)
    assert me.answers_view(method) and me.answers_address(row) and not me.answers_view(row)
    assert me.receiver_convention(method) is GUARANTEED
    assert me.receiver_convention(row) is IN_GUARANTEED
    assert me.argument_conventions(family, row.name, 1) == (GUARANTEED,)


def test_the_emitter_tables_hold_the_names_of_the_one_table():
    assert set(HASHMAP_SLOT_GET_OUTS) == me.SLOT_GET_OUTS[me.HASHMAP_FAMILY]
    assert set(LIST_SLOT_GET_OUTS) == me.SLOT_GET_OUTS[me.LIST_FAMILY]


@pytest.mark.parametrize("family, name", [(me.OWN_FAMILY, "get"),
                                          (me.HASHMAP_FAMILY, "get_or_insert")])
def test_another_get_is_no_get_out_of_a_slot(family, name):
    assert not me.gets_a_slot(_method(family, name))


def _call(answer, convention: Convention):
    """`_1 = hashmap.address_of.get(_2, 4)`."""
    row = me.address_row(_method(me.HASHMAP_FAMILY, "get"))
    call = st.Call(_local(1), st.Builtin(row, ()), ((_copy(2), convention), (FOUR, GUARANTEED)),
                   BAD)
    return _function([BLANK, answer, MAP_I32],
                     _block(0, _ret(), call, _set(0, r.Use(p.Const(k.Blank())))),
                     params=((2, INOUT),))


def _maybe(payload):
    return ensure_maybe_type_in_table(EnumTable(), payload)


def test_a_row_that_writes_a_maybe_of_a_pointer_passes():
    _passes(_call(_maybe(PointerType(I32)), IN_GUARANTEED))


@pytest.mark.parametrize("answer", [PointerType(I32), _maybe(I32)])
def test_a_row_that_writes_another_type_is_refused(answer):
    _refused(_call(answer, IN_GUARANTEED), "typed places")


def test_a_row_with_another_receiver_is_refused():
    _refused(_call(_maybe(PointerType(I32)), GUARANTEED), "declared conventions")
