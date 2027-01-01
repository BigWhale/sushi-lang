"""The rules "the owners of a region cover the view" and "no frame address in the return slot"
of the SLIR verifier (docs/design/ir.md 8.13), over hand-built functions.

A correct lowering breaks neither rule, so no fixture can show them refuse. A wrong owner list
often breaks the rule "a loan of each view" too, which runs first, so `_wrong` runs the
cross-check alone. The tests call a Python function over data; they do not run the compiler.
"""
from __future__ import annotations

import pytest

from sushi_lang.internals.errors import InternalCompilerError
from sushi_lang.semantics.generics.list import TypeTables
from sushi_lang.semantics.method_effects import address_row
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.passes.types.method_registry import METHOD_TYPE_REGISTRY
from sushi_lang.semantics.shir.callee import BuiltinMethod, Intrinsic
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.provenance import FAMILIES, NEW_VALUES, Provenance
from sushi_lang.semantics.slir.function import SlirFunction, SlirLocal
from sushi_lang.semantics.slir.ids import BlockId, BorrowId, LocalId
from sushi_lang.semantics.slir.verify import Check
from sushi_lang.semantics.slir.verify_provenance import check_provenance
from sushi_lang.semantics.typesys import (
    ArrayType, BorrowMode, BuiltinType, DynamicArrayType, FunctionType, PointerType)

from tests.unit.test_slir_verifier import (
    BLANK, BOOL, GUARANTEED, I32, I64, SPAN, STRING, _block, _copy, _dead, _goto, _live, _local,
    _move, _passes, _ret, _set, _switch, _text,
)

COVER = "the owners of a region cover the view"
FRAME = "no frame address in the return slot"
BY_ADDRESS = Convention.IN_GUARANTEED
CELLS, VIEW, NAMES = ArrayType(I32, 4), DynamicArrayType(I32), DynamicArrayType(STRING)
TEXTS, MAPS = ArrayType(STRING, 2), FunctionType((STRING,), STRING, None)
ZERO, TWO = (p.Const(k.Int(at, BuiltinType.I64)) for at in (0, 2))


def _function(types, *blocks, views=(), names=None, params=()) -> SlirFunction:
    named = names or {}
    return SlirFunction(
        "unit$probe", "probe", "unit", tuple((LocalId(at), how) for at, how in params),
        tuple(SlirLocal(LocalId(at), ty, named.get(at), None, view=at in views)
              for at, ty in enumerate(types)), blocks, BlockId(0))


def _begin(view: int, *owners: int) -> st.BeginBorrow:
    return st.BeginBorrow(BorrowId(view), tuple(_local(owner) for owner in owners),
                          BorrowMode.PEEK, LocalId(view), SPAN)


def _slice(dest: int, base: int) -> st.Assign:
    return _set(dest, r.Slice(_local(base), ZERO, TWO))


def _blank() -> st.Assign:
    return _set(0, r.Use(p.Const(k.Blank())))


def _wrong(function: SlirFunction, rule: str, *shown: str) -> None:
    """The cross-check alone refuses `function`, and its text holds each of `shown`."""
    check = Check(function, frozenset(), lambda _: None, None, TypeTables.of(None))
    check.structure()
    with pytest.raises(InternalCompilerError) as caught:
        check_provenance(check)
    assert caught.value.code == "CE0158"
    assert caught.value.params["rule"] == rule
    for text in shown:
        assert text in caught.value.params["detail"]


def _agrees(function: SlirFunction) -> None:
    """The cross-check alone accepts `function`."""
    check = Check(function, frozenset(), lambda _: None, None, TypeTables.of(None))
    check.structure()
    check_provenance(check)


PARAMS = {"names": {1: "s", 2: "t"}, "params": ((1, GUARANTEED), (2, GUARANTEED))}


# -- the owners of a region -------------------------------------------------------------------


def _sliced(owner: int) -> SlirFunction:
    """`_3` is a slice of the parameter `s` in a region over `owner`."""
    return _function([BLANK, NAMES, NAMES, NAMES],
                     _block(0, _ret(), _live(3), _begin(3, owner), _slice(3, 1), _dead(3),
                            _blank()), views={3}, **PARAMS)


def test_a_region_over_another_owner_is_refused():
    _passes(_sliced(1))
    _wrong(_sliced(2), COVER, "for _3", "_1")


def test_a_region_that_begins_after_the_write_is_judged():
    def after(owner: int) -> SlirFunction:
        return _function([BLANK, NAMES, NAMES, NAMES],
                         _block(0, _ret(), _live(3), _slice(3, 1), _begin(3, owner), _dead(3),
                                _blank()), views={3}, **PARAMS)
    _passes(after(1))
    _wrong(after(2), COVER, "for _3", "_1")


def _copied_two_times(owner: int) -> SlirFunction:
    """`_3` views `s`, `_4` is a copy of `_3`, `_5` of `_4`, and `_6` is a slice of `_5`."""
    return _function(
        [BLANK, NAMES, NAMES, NAMES, NAMES, NAMES, NAMES],
        _block(0, _ret(), _live(3), _begin(3, 1), _set(3, r.Use(_copy(1))),
               _live(4), _begin(4, 1), _set(4, r.Use(_copy(3))),
               _live(5), _begin(5, 1), _set(5, r.Use(_copy(4))),
               _live(6), _begin(6, owner), _slice(6, 5),
               *(_dead(at) for at in (6, 5, 4, 3)), _blank()),
        views={3, 4, 5, 6}, **PARAMS)


def test_a_view_copied_two_times_and_sliced_keeps_its_owner():
    _passes(_copied_two_times(1))
    _passes(_copied_two_times(5))
    _wrong(_copied_two_times(2), COVER, "for _6", "_1")


def _joined(*owners: int) -> SlirFunction:
    """`_3` views `s` on one path and `t` on the other, and `_5` is a slice of it."""
    def arm(at: int, source: int):
        return _block(at, _goto(3), _begin(3, source), _set(3, r.Use(_copy(source))))
    return _function(
        [BLANK, NAMES, NAMES, NAMES, BOOL, NAMES],
        _block(0, _switch(4, 1, 2), _live(3)), arm(1, 1), arm(2, 2),
        _block(3, _ret(), _live(5), _begin(5, *owners), _slice(5, 3), _dead(5), _dead(3),
               _blank()),
        views={3, 5}, names={1: "s", 2: "t"},
        params=((1, GUARANTEED), (2, GUARANTEED), (4, GUARANTEED)))


def test_a_join_of_two_origins_needs_both_owners():
    _passes(_joined(1, 2))
    _passes(_joined(3))
    _wrong(_joined(1), COVER, "for _5", "_2")
    _wrong(_joined(2), COVER, "for _5", "_1")


def _through_a_reference(owner: int) -> SlirFunction:
    """`_3 = ref s`, and `_4` is a slice through it."""
    return _function(
        [BLANK, CELLS, CELLS, CELLS, VIEW],
        _block(0, _ret(), _live(3), _begin(3, 1), _set(3, r.Ref(_local(1), BorrowMode.PEEK)),
               _live(4), _begin(4, owner), _slice(4, 3), _dead(4), _dead(3), _blank()),
        views={4}, names={1: "s", 2: "t"}, params=((1, BY_ADDRESS), (2, BY_ADDRESS)))


def test_an_address_local_names_its_place():
    _passes(_through_a_reference(3))
    _passes(_through_a_reference(1))
    _wrong(_through_a_reference(2), COVER, "for _4", "_1")


def _first(owner: int) -> SlirFunction:
    """`_3` is the address of a slot of `s`, and `_4` a view of the string there."""
    method = address_row(BuiltinMethod("hashmap", "get_or_insert", False))
    return _function(
        [BLANK, NAMES, NAMES, PointerType(STRING), STRING],
        _block(0, _ret(), _live(3),
               st.Call(_local(3), st.Builtin(method, ()), ((_copy(1), Convention.INOUT),), SPAN),
               _live(4), _begin(4, owner), _set(4, r.Use(p.Copy(p.Deref(_local(3))))),
               _dead(4), _dead(3), _blank()),
        views={4}, names={1: "s", 2: "t"}, params=((1, Convention.INOUT), (2, GUARANTEED)))


def test_the_address_of_a_slot_is_in_its_container():
    _wrong(_first(2), COVER, "for _4", "_1")
    _passes(_first(1))


def _in_a_view(*owners: int) -> SlirFunction:
    """`_3` is a copy of the fixed array `s`, and `_4` a slice of that copy."""
    return _function(
        [BLANK, TEXTS, NAMES, TEXTS, NAMES],
        _block(0, _ret(), _live(3), _begin(3, 1), _set(3, r.Use(_copy(1))),
               _live(4), _begin(4, *owners), _slice(4, 3), _dead(4), _dead(3), _blank()),
        views={3, 4}, names={1: "s", 2: "t", 3: "v"}, params=((1, BY_ADDRESS), (2, GUARANTEED)))


def test_a_slice_of_an_inline_array_in_a_view_is_in_the_view():
    _passes(_in_a_view(3, 1))
    _wrong(_in_a_view(1), COVER, "for _4", "_3")


def _nested(depth: int) -> DynamicArrayType | BuiltinType:
    return DynamicArrayType(_nested(depth - 1)) if depth else STRING


def _deep(steps: int, *loan: int) -> SlirFunction:
    """`_2` is a copy of the string behind `steps` elements of `s`, in a region over the place
    of the elements `loan` of `s`, or of the parameter `_3`."""
    def element(at: tuple[int, ...]) -> p.Place:
        place: p.Place = _local(1)
        for each in at:
            place = p.Index(place, p.Const(k.Int(each, I32)))
        return place
    owner = element(loan) if loan else _local(3)
    return _function(
        [BLANK, _nested(steps), STRING, NAMES],
        _block(0, _ret(), _live(2),
               st.BeginBorrow(BorrowId(0), (owner,), BorrowMode.PEEK, LocalId(2), SPAN),
               _set(2, r.Use(p.Copy(element((0,) * steps)))), _dead(2), _blank()),
        views={2}, names={1: "s", 3: "t"}, params=((1, GUARANTEED), (3, GUARANTEED)))


@pytest.mark.parametrize("steps", [1, 2, 3, 4])
def test_a_place_behind_heap_steps_is_covered_at_each_depth(steps):
    for depth in range(1, steps + 1):
        _passes(_deep(steps, *(0,) * depth))
    _wrong(_deep(steps), COVER, "for _2", "_1")


def test_a_field_behind_the_bound_of_the_heap_steps_is_a_part_of_the_bound():
    """A later step adds nothing to the place at the bound: the place of the sum does not
    exist."""
    flow = Provenance(_deep(3, 0), frozenset(), TypeTables.of(None), lambda _: None, _never)
    bound = p.Index(p.Index(_local(1), p.ANY_SLOT), p.ANY_SLOT)
    assert flow.normal(p.Index(p.Index(_local(1), ZERO), ZERO)) == bound
    deeper = p.Index(p.Index(p.Index(_local(1), ZERO), ZERO), ZERO)
    assert flow.normal(deeper) == bound
    assert flow.normal(p.Field(p.Downcast(p.Field(deeper, 0), "Some"), 0)) == bound


def _never(detail: str, _span: object):
    raise AssertionError(detail)


# -- the length and the cursor of a walk ------------------------------------------------------


def _measured(owner: int) -> SlirFunction:
    """`_3` is the length of the parameter `s`, in a `spine` region over `owner`."""
    region = st.BeginBorrow(BorrowId(0), (_local(owner),), BorrowMode.PEEK, LocalId(3), SPAN, True)
    return _function([BLANK, NAMES, NAMES, I64],
                     _block(0, _ret(), _live(3), _set(3, r.Len(_local(1))), region, _dead(3),
                            _blank()), **PARAMS)


def test_the_region_of_a_length_names_its_container():
    _passes(_measured(1))
    _wrong(_measured(2), COVER, "spine, for _3", "_1")
    _wrong(_measured(3), COVER, "spine, for _3", "_1")


def _stepped(owner: int) -> SlirFunction:
    """`_3` is a cursor in a `spine` region over `owner`, and a step of the map `s` reads it."""
    region = st.BeginBorrow(BorrowId(0), (_local(owner),), BorrowMode.PEEK, LocalId(3), SPAN, True)
    step = BuiltinMethod("hashmap", "cursor_next.values", False)
    return _function(
        [BLANK, NAMES, NAMES, I64, NAMES],
        _block(0, _ret(), _live(3), _set(3, r.Use(ZERO)), region, _live(4),
               st.Call(_local(4), st.Builtin(step, ()),
                       ((_copy(1), BY_ADDRESS), (_copy(3), Convention.INOUT)), SPAN),
               _dead(4), _dead(3), _blank()), names={1: "s", 2: "t"},
        params=((1, BY_ADDRESS), (2, BY_ADDRESS)))


def test_the_region_of_a_cursor_names_its_map():
    _agrees(_stepped(1))
    _wrong(_stepped(2), COVER, "spine, for _3", "_1")


# -- a temporary beside an owner --------------------------------------------------------------


def _beside(*after: st.SlirStatement) -> SlirFunction:
    """`_5` is a view of the parameter `s` on one path and of the temporary `_3` on the other,
    `after` is at the join, and `_6` is a copy of `_5` in a region over `s`."""
    def arm(at: int, source: int, *made: st.SlirStatement):
        return _block(at, _goto(3), *made, _begin(5, source), _set(5, r.Use(_copy(source))))
    return _function(
        [BLANK, STRING, STRING, STRING, BOOL, STRING, STRING],
        _block(0, _switch(4, 1, 2), _live(3), _text(3), _live(5)), arm(1, 1), arm(2, 3),
        _block(3, _ret(), _live(6), _begin(6, 1), _set(6, r.Use(_copy(5))), *after),
        views={5, 6}, names={1: "s"}, params=((1, GUARANTEED), (4, GUARANTEED)))


def _read(view: int) -> st.Call:
    return st.Call(_local(0), st.Builtin(Intrinsic("println"), (STRING,)),
                   ((_copy(view), GUARANTEED),), SPAN)


def test_a_temporary_beside_an_owner_lives_as_long_as_the_view():
    drop = st.Drop(_local(3), SPAN)
    _agrees(_beside(_read(6), drop, _dead(6), _dead(5), _dead(3)))
    _wrong(_beside(drop, _read(6), _dead(6), _dead(5), _dead(3)), COVER, "Drop(_3)", "_6")


# -- the return slot -------------------------------------------------------------------------


def _returned(base: int, *made: st.SlirStatement) -> SlirFunction:
    """`_0` is a slice of `_base`: the parameter `_1`, or the local `_2`."""
    return _function([VIEW, CELLS, CELLS],
                     _block(0, _ret(), *made, _begin(0, base), _slice(0, base)),
                     views={0}, names={1: "s"}, params=((1, BY_ADDRESS),))


CELLS_MADE = (_live(2), _set(2, r.Use(_copy(1))))


def test_a_frame_address_in_the_return_slot_is_refused():
    _passes(_returned(1))
    _wrong(_returned(2, *CELLS_MADE), FRAME, "_2")


def test_an_array_of_a_parameter_by_value_is_in_the_frame():
    def by(convention: Convention) -> SlirFunction:
        return _function([VIEW, CELLS], _block(0, _ret(), _begin(0, 1), _slice(0, 1)),
                         views={0}, names={1: "s"}, params=((1, convention),))
    _passes(by(BY_ADDRESS))
    _wrong(by(GUARANTEED), FRAME, "_1")


def test_a_frame_address_on_one_path_is_refused():
    _wrong(_function(
        [VIEW, CELLS, CELLS, BOOL],
        _block(0, _switch(3, 1, 2), _live(2), _set(2, r.Use(_copy(1)))),
        _block(1, _goto(3), _begin(0, 1), _slice(0, 1)),
        _block(2, _goto(3), _begin(0, 2), _slice(0, 2)), _block(3, _ret()),
        views={0}, names={1: "s"}, params=((1, BY_ADDRESS), (3, GUARANTEED))), FRAME, "_2")


def test_the_function_of_a_map_err_is_not_in_its_answer():
    def answered(*args: tuple[p.Operand, Convention], name: str = "map_err") -> SlirFunction:
        call = st.Call(_local(0), st.Builtin(BuiltinMethod("result", name, True), ()), args,
                       SPAN)
        return _function([STRING, NAMES, MAPS, STRING, NAMES],
                         _block(0, _ret(), _live(4), _begin(4, 1), _slice(4, 1), _dead(4),
                                _live(3), _text(3), call),
                         views={4}, names={1: "s", 2: "f"},
                         params=((1, GUARANTEED), (2, Convention.OWNED)))
    taken, function = (_move(3), Convention.OWNED), (_copy(2), GUARANTEED)
    _agrees(answered(taken, function))
    _wrong(answered(taken, function, name="realise"), FRAME, "_2")


# -- the tables ------------------------------------------------------------------------------


@pytest.mark.parametrize("method", [
    BuiltinMethod("made_up", "peer", False), BuiltinMethod("iterator", "peer", False),
    BuiltinMethod("list", "peer", False), BuiltinMethod("string", "peer", False),
    Intrinsic("peer")],
    ids=["family", "iterator method", "container method", "string method", "intrinsic"])
def test_a_callee_with_no_transfer_rule_is_refused(method):
    call = st.Call(_local(2), st.Builtin(method, ()), ((_copy(1), GUARANTEED),), SPAN)
    _wrong(_function([BLANK, STRING, STRING],
                     _block(0, _ret(), _live(2), _begin(2, 1), call, _dead(2), _blank()),
                     views={2}, names={1: "s"}, params=((1, GUARANTEED),)),
           COVER, "no transfer rule")


def test_each_method_family_has_a_row():
    assert set(FAMILIES) == {family.name for family in METHOD_TYPE_REGISTRY.families}


def test_each_intrinsic_that_makes_an_owning_value_has_a_row():
    from sushi_lang.backend.slir.intrinsics import INTRINSICS
    from sushi_lang.semantics.statics import INTEGER_BOUNDS
    plain = {f"{ty.value}.{name}" for ty, name in INTEGER_BOUNDS} | {
        "f64.from_bits", "f32.from_bits", "char.from_u32", "compare", "eq", "errno", "hash",
        "print", "println"}
    assert set(INTRINSICS) == plain | NEW_VALUES
