"""The `address_of` rows of the built-in containers (docs/design/ir.md 8.6, 8.13).

Each family has ONE table of address emitters. The row of `get_or_insert` has the conventions
of its method and writes a pointer. The row of a get-out of a slot (`SLOT_GET_OUTS`) reads its
receiver where it is (`InGuaranteed`), as a `cursor_next` row does, and writes `Maybe` of a
pointer. The verifier refuses a function that breaks one of these rules.
"""
from __future__ import annotations

import pytest

from sushi_lang.backend.generics.hashmap import HASHMAP_ADDRESSES
from sushi_lang.backend.generics.list import LIST_ADDRESSES
from sushi_lang.backend.types.arrays.dispatcher import ARRAY_ADDRESSES
from sushi_lang.semantics import method_effects as me
from sushi_lang.semantics.generics.maybe import ensure_maybe_type_in_table
from sushi_lang.semantics.passes.collect import EnumTable
from sushi_lang.semantics.passes.types.method_registry import METHOD_TYPE_REGISTRY
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.typesys import PointerType

from tests.unit.test_slir_verifier import (
    BAD, BLANK, FOUR, GUARANTEED, I32, IN_GUARANTEED, INOUT, MAP_I32, OWNED, _block, _copy,
    _function, _local, _passes, _refused, _ret, _set,
)

TABLES = {
    me.ARRAY_FAMILY: ARRAY_ADDRESSES,
    me.LIST_FAMILY: LIST_ADDRESSES,
    me.HASHMAP_FAMILY: HASHMAP_ADDRESSES,
}
ROWS = sorted((family, name) for family, table in TABLES.items() for name in table)
#: The rows that a reference `let` binds: each answers the bare address.
PLACES = {(me.HASHMAP_FAMILY, "get_or_insert")}


def _method(family: str, name: str):
    return METHOD_TYPE_REGISTRY.family(family).callee(name)


def _get_outs():
    return {(family, name) for family, names in me.SLOT_GET_OUTS.items() for name in names}


def test_the_tables_hold_the_get_outs_and_the_places_and_no_other_row():
    assert set(ROWS) == _get_outs() | PLACES
    assert not _get_outs() & PLACES


@pytest.mark.parametrize("family, name", ROWS)
def test_a_row_has_the_arguments_of_its_method_and_the_receiver_of_its_kind(family, name):
    method = _method(family, name)
    row = me.address_row(method)
    assert me.answers_address(row) and not me.answers_address(method)
    assert me.answers_view(method) and not me.answers_view(row)
    assert me.gets_a_slot(row) is me.gets_a_slot(method) is ((family, name) not in PLACES)
    for count in (1, 2):
        assert (me.argument_conventions(family, row.name, count)
                == me.argument_conventions(family, name, count))
    wanted = (me.receiver_convention(method) if (family, name) in PLACES else IN_GUARANTEED)
    assert me.receiver_convention(row) is wanted


def test_get_or_insert_writes_the_map_and_takes_its_two_arguments():
    row = me.address_row(_method(me.HASHMAP_FAMILY, "get_or_insert"))
    assert me.receiver_convention(row) is INOUT
    assert me.argument_conventions(row.family, row.name, 2) == (OWNED, OWNED)


def test_the_get_of_an_own_is_no_get_out_of_a_slot():
    assert not me.gets_a_slot(_method(me.OWN_FAMILY, "get"))


def _call(name, answer, *args):
    """`_1 = hashmap.address_of.<name>(args)` over the map `_2`."""
    row = me.address_row(_method(me.HASHMAP_FAMILY, name))
    call = st.Call(_local(1), st.Builtin(row, ()), args, BAD)
    return _function([BLANK, answer, MAP_I32],
                     _block(0, _ret(), call, _set(0, r.Use(p.Const(k.Blank())))),
                     params=((2, INOUT),))


def _maybe(payload):
    return ensure_maybe_type_in_table(EnumTable(), payload)


GET_OR_INSERT = ((_copy(2), INOUT), (FOUR, OWNED), (FOUR, OWNED))
GET = ((_copy(2), IN_GUARANTEED), (FOUR, GUARANTEED))


@pytest.mark.parametrize("name, answer, args", [
    ("get_or_insert", PointerType(I32), GET_OR_INSERT),
    ("get", _maybe(PointerType(I32)), GET),
])
def test_a_row_that_writes_the_address_passes(name, answer, args):
    _passes(_call(name, answer, *args))


@pytest.mark.parametrize("name, answer, args", [
    ("get_or_insert", I32, GET_OR_INSERT),
    ("get_or_insert", _maybe(PointerType(I32)), GET_OR_INSERT),
    ("get", PointerType(I32), GET),
    ("get", _maybe(I32), GET),
])
def test_a_row_that_writes_another_type_is_refused(name, answer, args):
    _refused(_call(name, answer, *args), "typed places")


@pytest.mark.parametrize("name, answer, args", [
    ("get_or_insert", PointerType(I32),
     ((_copy(2), GUARANTEED), (FOUR, OWNED), (FOUR, OWNED))),
    ("get_or_insert", PointerType(I32),
     ((_copy(2), INOUT), (FOUR, OWNED), (FOUR, GUARANTEED))),
    ("get", _maybe(PointerType(I32)), ((_copy(2), GUARANTEED), (FOUR, GUARANTEED))),
    ("get", _maybe(PointerType(I32)), ((_copy(2), IN_GUARANTEED), (FOUR, OWNED))),
])
def test_a_row_with_another_convention_is_refused(name, answer, args):
    _refused(_call(name, answer, *args), "declared conventions")
