"""The `address_of` rows of the built-in containers (docs/design/ir.md 8.6, 8.13).

An `address_of` row has the conventions of its method, answers no view, and writes a
pointer. The verifier refuses a function that breaks one of these rules.
"""
from __future__ import annotations

import pytest

from sushi_lang.backend.generics.hashmap import HASHMAP_ADDRESSES
from sushi_lang.semantics import method_effects as me
from sushi_lang.semantics.generics.hashmap import HASHMAP_METHOD_ARITY
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.passes.types.method_registry import METHOD_TYPE_REGISTRY
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.typesys import PointerType

from tests.unit.test_slir_verifier import (
    BAD, BLANK, FOUR, GUARANTEED, I32, INOUT, MAP_I32, OWNED, _block, _copy, _function, _local,
    _passes, _refused, _ret, _set,
)


def _method(name: str):
    return METHOD_TYPE_REGISTRY.family(me.HASHMAP_FAMILY).callee(name)


@pytest.mark.parametrize("name", sorted(HASHMAP_ADDRESSES))
def test_an_address_row_has_the_conventions_of_its_method(name):
    method = _method(name)
    row = me.address_row(method)
    count = HASHMAP_METHOD_ARITY[name]
    assert me.answers_address(row) and not me.answers_address(method)
    assert me.answers_view(method) and not me.answers_view(row)
    assert me.receiver_convention(row) is me.receiver_convention(method)
    assert (me.argument_conventions(row.family, row.name, count)
            == me.argument_conventions(method.family, method.name, count))


def test_get_or_insert_writes_the_map_and_takes_its_two_arguments():
    row = me.address_row(_method("get_or_insert"))
    assert me.receiver_convention(row) is Convention.INOUT
    assert me.argument_conventions(row.family, row.name, 2) == (OWNED, OWNED)


def _call(answer, *args):
    """`_1 = hashmap.address_of.get_or_insert(args)` over the map `_2`."""
    call = st.Call(_local(1), st.Builtin(me.address_row(_method("get_or_insert")), ()), args, BAD)
    return _function([BLANK, answer, MAP_I32],
                     _block(0, _ret(), call, _set(0, r.Use(p.Const(k.Blank())))),
                     params=((2, INOUT),))


def test_an_address_row_that_writes_a_pointer_passes():
    _passes(_call(PointerType(I32), (_copy(2), INOUT), (FOUR, OWNED), (FOUR, OWNED)))


def test_an_address_row_that_writes_no_pointer_is_refused():
    _refused(_call(I32, (_copy(2), INOUT), (FOUR, OWNED), (FOUR, OWNED)), "typed places")


@pytest.mark.parametrize("args", [
    ((_copy(2), GUARANTEED), (FOUR, OWNED), (FOUR, OWNED)),
    ((_copy(2), INOUT), (FOUR, OWNED), (FOUR, GUARANTEED)),
])
def test_an_address_row_with_another_convention_is_refused(args):
    _refused(_call(PointerType(I32), *args), "declared conventions")
