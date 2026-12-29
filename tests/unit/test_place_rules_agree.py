"""The `borrow` pass and the SLIR verifier use ONE place rule (#1440).

A change reaches a view when their field places overlap: one is a prefix of the other, and
an element or a slice reads as any part of its base. The `borrow` pass reads the rule as
`loans.place_of(...).fields` and `OwnerChange.reaches`; SLIR reads it as `places.root_of(...,
keep_fields=True)` for the owner of a region and `verify_flow.overlaps` for a change. This
gate builds each shape in both trees and asks both rules. No compiler runs.
"""
from __future__ import annotations

import itertools

import pytest

from sushi_lang.internals.report import Span
from sushi_lang.semantics.passes.borrow.loans import place_of
from sushi_lang.semantics.passes.borrow.state import OwnerChange
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.ids import LocalId, ShirId
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir.ids import LocalId as SlirLocalId
from sushi_lang.semantics.slir.verify_flow import overlaps

_SPAN = Span(1, 1, 1, 2)
_OWNER = LocalId(0)

# struct P: left (0), right (1), inner (2) { a (0), b (1) }
_FIELDS = {"left": 0, "right": 1, "inner": 2, "a": 0, "b": 1}


def _shir(shape: tuple[str, ...]) -> e.ShirExpr:
    node: e.ShirExpr = e.LocalRef(ShirId(1), _SPAN, _OWNER)
    for step in shape:
        index = e.LocalRef(ShirId(2), _SPAN, LocalId(1))
        if step == "[]":
            node = e.Index(ShirId(3), _SPAN, node, index, False)
        elif step == "[..]":
            node = e.Slice(ShirId(4), _SPAN, node, index, None, False)
        else:
            node = e.Field(ShirId(5), _SPAN, node, step, _SPAN)
    return node


def _slir(shape: tuple[str, ...]) -> p.Place:
    """A slice in SLIR is a view local whose region is over the place of its base."""
    place: p.Place = p.Local(SlirLocalId(1))
    for step in shape:
        if step == "[]":
            place = p.Index(place, p.Copy(p.Local(SlirLocalId(2))))
        elif step != "[..]":
            place = p.Field(place, _FIELDS[step])
    return place


_SHAPES = [
    (),                          # the whole struct
    ("left",),                   # a field
    ("right",),
    ("inner",),
    ("inner", "a"),              # a nested field
    ("inner", "b"),
    ("left", "[]"),              # an element
    ("right", "[]"),
    ("left", "[..]"),            # a slice
    ("right", "[..]"),
]


@pytest.mark.parametrize("change, view", list(itertools.product(_SHAPES, repeat=2)))
def test_the_borrow_rule_and_the_slir_rule_agree(change, view):
    written = OwnerChange(_OWNER, _SPAN, "change", path=place_of(None, _shir(change)).fields)
    in_borrow = written.reaches(_OWNER, place_of(None, _shir(view)).fields)
    in_slir = overlaps(_slir(change), p.root_of(_slir(view), keep_fields=True))
    assert in_borrow == in_slir, (change, view)


def test_a_sibling_field_is_no_overlap():
    """The control: without it, a rule that always answers True passes the gate."""
    written = OwnerChange(_OWNER, _SPAN, "change", path=place_of(None, _shir(("left",))).fields)
    assert not written.reaches(_OWNER, place_of(None, _shir(("right", "[]"))).fields)
    assert written.reaches(_OWNER, place_of(None, _shir(("left", "[..]"))).fields)
