"""A part of a view local as an `Owned` argument, over hand-built functions (ir.md 8.13).

A copy of a plain part takes nothing from the owner of the view, so the rule of a view local
accepts it (#1599). An owning part is refused. The tests call a Python function over data;
they do not run the compiler.
"""
from __future__ import annotations

import pytest

from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.verify import DeclaredParams
from sushi_lang.semantics.typesys import (
    BuiltinType, DynamicArrayType, EnumType, EnumVariantInfo, StructType, Type,
)

from tests.unit.test_slir_verifier import (
    BAD, BLANK, I32, OWNED, STRING, _block, _copy, _dead, _drop, _live, _local, _passes,
    _refused, _ret, _set,
)
from tests.unit.test_slir_verify_regions import (
    VIEW, _begin, _blank, _call, _end, _function,
)

EAT = {"unit$eat": DeclaredParams((OWNED,))}
NAMED = StructType(name="Named", fields=(("id", I32), ("name", STRING)))
POINT = StructType(name="Point", fields=(("x", I32), ("y", I32)))
EVENT = EnumType(name="Event", variants=(
    EnumVariantInfo("Count", (I32,)), EnumVariantInfo("Text", (STRING,))))
VIEWED = _local(2)
FIRST = p.Index(VIEWED, p.Const(k.Int(0, BuiltinType.I64)))


def _gives(viewed: Type, operand: p.Operand) -> SlirFunction:
    """`_1` is an owned parameter of the type `viewed`, `_2` is a view of it, and
    `eat(operand)` stands in the region of the view."""
    return _function(
        [BLANK, viewed, viewed, BLANK], {2},
        _block(0, _ret(), _live(2), _begin(0, 1, 2), _set(2, r.Use(_copy(1))),
               _call("eat", operand, OWNED, BAD), _end(0), _dead(2), _drop(1), _blank()),
        params=((1, OWNED),))


@pytest.mark.parametrize("viewed, part", [
    (DynamicArrayType(I32), FIRST),
    (DynamicArrayType(POINT), FIRST),
    (DynamicArrayType(NAMED), p.Field(FIRST, 0)),
    (NAMED, p.Field(VIEWED, 0)),
    (EVENT, p.Field(p.Downcast(VIEWED, "Count"), 0)),
])
def test_a_copy_of_a_plain_part_of_a_view_into_an_owned_argument_passes(viewed, part):
    _passes(_gives(viewed, p.Copy(part)), EAT)


@pytest.mark.parametrize("viewed, part", [
    (DynamicArrayType(STRING), FIRST),
    (DynamicArrayType(NAMED), p.Field(FIRST, 1)),
    (NAMED, p.Field(VIEWED, 1)),
    (EVENT, p.Field(p.Downcast(VIEWED, "Text"), 0)),
    (EVENT, p.Downcast(VIEWED, "Text")),
])
def test_a_copy_of_an_owning_part_of_a_view_into_an_owned_argument_is_refused(viewed, part):
    _refused(_gives(viewed, p.Copy(part)), VIEW, declared=EAT)


def test_a_move_of_an_owning_part_of_a_view_into_an_owned_argument_is_refused():
    _refused(_gives(NAMED, p.Move(p.Field(VIEWED, 1))), VIEW, declared=EAT)
