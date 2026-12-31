"""The destroy summary (`slir/borrowck/summary.py`), over hand-built functions.

The key of a function is its symbol, a call with no known target takes the union, and the
record of a reused unit gives the answers that the SLIR of the unit gave.
"""
from __future__ import annotations

import json

from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.summary import (
    MAX_STEPS, Contract, DestroySummary, Named, Value)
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


def _settled(*functions: tuple[SlirFunction, Contract | None]) -> DestroySummary:
    summary = DestroySummary()
    for function, implements in functions:
        summary.add(function, implements)
    summary.settle()
    return summary


FIELD = p.Field(_local(1), 0)


def test_an_answer_goes_back_along_the_calls_with_its_part():
    summary = _settled((_function("inner", _destroy(FIELD)), None),
                       (_function("outer", _call(st.Direct("inner", "inner"))), None),
                       (_function("other"), None))
    assert summary.answer(Named("outer")) == {(0, (0,))}
    assert summary.answer(Named("other")) == frozenset()


def test_a_new_value_before_the_return_destroys_nothing():
    summary = _settled((_function(
        "renew", _destroy(FIELD), st.Assign(FIELD, r.Use(p.Const(k.text("x"))), SPAN)), None))
    assert summary.answer(Named("renew")) == frozenset()


def test_the_name_of_a_function_is_no_key():
    summary = _settled((_function("a$release", _destroy()), None),
                       (_function("b$release"), None),
                       (_function("caller", _call(st.Direct("b$release", "release"))), None))
    assert summary.answer(Named("caller")) == frozenset()


def test_a_function_value_takes_the_union_of_its_type():
    take = _set(3, r.Aggregate(r.AggClosure(VALUE), (p.Const(k.FnRef("ends")),)))
    summary = _settled((_function("ends", _destroy()), None), (_function("keeps"), None),
                       (_function("taker", take), None),
                       (_function("caller", _call(st.Indirect(p.Copy(_local(3))))), None))
    assert summary.answer(Named("caller")) == {(0, ())}
    assert summary.answer(Value("fn(peek i32) -> ~", False)) == frozenset()


def test_a_constraint_takes_the_union_of_the_implementations():
    contract = Contract("Releaser", "release")
    summary = _settled((_function("Tool_release", _destroy()), contract),
                       (_function("Keeper_release"), contract),
                       (_function("Tool_other", _destroy(FIELD)), Contract("Other", "release")))
    assert summary.answer(contract) == {(0, ())}


def test_a_recursive_path_has_an_end():
    summary = _settled((_function("walk", _destroy(FIELD), _call(
        st.Direct("walk", "walk"), p.Field(_local(1), 1))), None))
    assert max(len(path) for _, path in summary.answer(Named("walk"))) == MAX_STEPS


def test_a_record_gives_the_answers_and_tells_a_changed_one():
    def program(ends: bool) -> DestroySummary:
        return _settled(
            (_function("lib", _call(st.Direct("b$step", "step"))), None),
            (_function("b$step", *([_destroy()] if ends else []), unit="b"), None))

    record = json.loads(json.dumps(program(True).record_of("a")))
    reused = DestroySummary()
    reused.add_record("a", record)
    reused.add(_function("b$step", _destroy(), unit="b"))
    reused.settle()
    assert reused.answer(Named("lib")) == {(0, ())}
    assert not reused.changed_for("a", record)
    assert program(False).changed_for("a", record)
