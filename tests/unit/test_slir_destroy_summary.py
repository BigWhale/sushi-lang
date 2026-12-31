"""The destroy summary (`slir/borrowck/summary.py`), over hand-built functions.

The key of a function is its symbol, a call of a function value takes the union, a template
asks only for a target that it knows, and the record of a reused unit gives the answers that
the SLIR of the unit gave.
"""
from __future__ import annotations

import json

import pytest

from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.destroys import calls_of
from sushi_lang.semantics.slir.borrowck.summary import MAX_STEPS, DestroySummary, Named, Value
from sushi_lang.semantics.slir.function import SlirFunction, SlirLocal
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.typesys import FunctionType, ReferenceType

from tests.unit.test_slir_verifier import BLANK, SPAN, TWO, _block, _local, _ret, _set

INOUT = Convention.INOUT
PARAMETER = p.Local(LocalId(1))
VALUE = FunctionType((ReferenceType(TWO),), BLANK, None)


def _function(symbol: str, *statements: st.SlirStatement, unit: str = "a",
              check_only: bool = False) -> SlirFunction:
    """`symbol(poke Two _1)`, with a blank `_2` and a function value `_3`."""
    types = (BLANK, TWO, BLANK, VALUE)
    return SlirFunction(symbol, symbol, unit, ((LocalId(1), INOUT),),
                        tuple(SlirLocal(LocalId(at), ty, None, None)
                              for at, ty in enumerate(types)),
                        (_block(0, _ret(), *statements),), BlockId(0), check_only=check_only)


def _call(callee: st.SlirCallee, place: p.Place = PARAMETER) -> st.Call:
    return st.Call(_local(2), callee, ((p.Copy(place), INOUT),), SPAN)


def _destroy(place: p.Place = PARAMETER) -> st.Call:
    return _call(st.Builtin(BuiltinMethod("own", "destroy", nom_self=False), ()), place)


def _settled(*functions: SlirFunction) -> DestroySummary:
    summary = DestroySummary()
    for function in functions:
        summary.add(function, ("a", function.symbol) if function.check_only else None)
    summary.settle()
    return summary


FIELD = p.Field(_local(1), 0)


def test_an_answer_goes_back_along_the_calls_with_its_part():
    summary = _settled(_function("inner", _destroy(FIELD)),
                       _function("outer", _call(st.Direct("inner", "inner"))),
                       _function("other"))
    assert summary.answer(Named("outer")) == {(0, (0,))}
    assert summary.answer(Named("other")) == frozenset()


def test_a_new_value_before_the_return_destroys_nothing():
    summary = _settled(_function(
        "renew", _destroy(FIELD), st.Assign(FIELD, r.Use(p.Const(k.text("x"))), SPAN)))
    assert summary.answer(Named("renew")) == frozenset()


def test_the_name_of_a_function_is_no_key():
    summary = _settled(_function("a$release", _destroy()), _function("b$release"),
                       _function("caller", _call(st.Direct("b$release", "release"))))
    assert summary.answer(Named("caller")) == frozenset()


TAKE = _set(3, r.Aggregate(r.AggClosure(VALUE), (p.Const(k.FnRef("ends")),)))
CALL_VALUE = _call(st.Indirect(p.Copy(_local(3))))


def test_a_function_value_takes_the_union_of_its_type():
    summary = _settled(_function("ends", _destroy()), _function("keeps"),
                       _function("taker", TAKE), _function("caller", CALL_VALUE))
    assert summary.answer(Named("caller")) == {(0, ())}
    assert summary.answer(Value("fn(peek i32) -> ~")) == frozenset()


def test_a_value_that_only_a_template_takes_is_no_target():
    summary = _settled(_function("ends", _destroy()), _function("taker", TAKE, check_only=True),
                       _function("caller", CALL_VALUE))
    assert summary.answer(Named("caller")) == frozenset()


@pytest.mark.parametrize("callee, destroys", [
    (st.Direct("ends", "ends"), False),
    (st.Indirect(p.Copy(_local(3))), False),
    (st.Direct("ends__T", "ends", template=("a", "ends")), True),
], ids=["a method of a type parameter", "a function value", "a template"])
def test_a_template_asks_only_for_a_target_that_it_knows(callee, destroys):
    summary = _settled(_function("ends", _destroy(), check_only=True),
                       _function("ends", _destroy()), _function("taker", TAKE),
                       caller := _function("caller", _call(callee), check_only=True))
    [site] = calls_of(caller)
    assert summary.destroys_in(caller)(site) == ((PARAMETER,) if destroys else ())


def test_a_recursive_path_has_an_end():
    summary = _settled(_function("walk", _destroy(FIELD), _call(
        st.Direct("walk", "walk"), p.Field(_local(1), 1))))
    assert max(len(path) for _, path in summary.answer(Named("walk"))) == MAX_STEPS


def test_a_record_gives_the_answers_and_tells_a_changed_one():
    def program(ends: bool) -> DestroySummary:
        return _settled(
            _function("lib", _call(st.Direct("b$step", "step"))),
            _function("b$step", *([_destroy()] if ends else []), unit="b"))

    record = json.loads(json.dumps(program(True).record_of("a")))
    reused = DestroySummary()
    reused.add_record("a", record)
    reused.add(_function("b$step", _destroy(), unit="b"))
    reused.settle()
    assert reused.answer(Named("lib")) == {(0, ())}
    assert not reused.changed_for("a", record)
    assert program(False).changed_for("a", record)


def test_a_call_of_a_function_value_names_the_first_function_that_destroys():
    def functions():
        take_z = _set(3, r.Aggregate(r.AggClosure(VALUE), (p.Const(k.FnRef("z_ends")),)))
        return (_function("z_ends", _destroy(FIELD)), _function("ends", _destroy(FIELD)),
                _function("taker", TAKE, take_z))

    built = DestroySummary()
    for function in functions():
        built.add(function, filename="a.sushi")
    built.settle()
    record = json.loads(json.dumps(built.record_of("a")))
    reused = DestroySummary()
    reused.add_record("a", record, "a.sushi")
    caller = _function("caller", CALL_VALUE, unit="b")
    [site] = calls_of(caller)
    for summary in (built, reused):
        found = summary.destroyers_in(caller)(site, p.Field(PARAMETER, 0))
        assert found is not None and found.part
        assert (found.declared.name, found.declared.filename) == ("ends", "a.sushi")
        assert summary.destroyers_in(caller)(site, p.Field(PARAMETER, 1)) is None
