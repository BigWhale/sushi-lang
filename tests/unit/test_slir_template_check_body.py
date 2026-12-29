"""A check-only SLIR function: the SLIR of a template body (docs/design/ir.md 8.2, 8.13).

The program keeps a check-only function apart from the functions of the emitter. A
`Choice` jumps to one of its targets. A type parameter in a check-only function is an
owning type with an unknown drop. Each test builds a `SlirFunction` by hand; no test runs
the compiler.
"""
from __future__ import annotations

from dataclasses import replace

from sushi_lang.semantics.generics.types import TemplateId, TypeParameter
from sushi_lang.semantics.shir.ids import DeclId
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.function import SlirFunction, SlirProgram
from sushi_lang.semantics.slir.ids import BlockId
from sushi_lang.semantics.slir.printer import show
from sushi_lang.semantics.slir.verify import DeclaredParams
from sushi_lang.semantics.slir.verify_flow import successors

from tests.unit.test_slir_verifier import (
    BAD, BLANK, OWNED, SPAN, _block, _copy, _drop, _function, _local, _passes, _refused,
    _ret,
)
from tests.unit.test_slir_verify_regions import _blank

T = TypeParameter("T", owner=TemplateId("unit", "keep"))


def _keep(*, check_only: bool, span=SPAN) -> SlirFunction:
    """`fn keep@(T)(nom T x)`: `_1` takes a `T` and the body drops it."""
    function = _function([BLANK, T], _block(0, _ret(), _blank(), _drop(1, span)),
                         params=((1, OWNED),))
    return replace(function, check_only=check_only)


def test_a_check_only_function_is_not_a_function_of_the_program():
    program = SlirProgram()
    emitted = _function([BLANK], _block(0, _ret(), _blank()))
    checked = _keep(check_only=True)
    program.record(DeclId(1), emitted)
    program.record(DeclId(2), checked)
    assert program.functions() == (emitted,)
    assert program.check_functions() == (checked,)
    assert program.outcome_of(DeclId(2)) is None


def test_the_successors_of_a_choice_are_each_of_its_targets():
    choice = tm.Choice((BlockId(1), BlockId(2)), SPAN)
    assert successors(choice) == [BlockId(1), BlockId(2)]


def test_a_choice_prints_its_targets():
    assert show(tm.Choice((BlockId(1), BlockId(2)), SPAN)) == "choice -> [bb1, bb2]"


def test_a_loop_whose_head_is_a_choice_passes():
    function = replace(_function(
        [BLANK], _block(0, tm.Goto(BlockId(1), SPAN)),
        _block(1, tm.Choice((BlockId(2), BlockId(3)), SPAN)),
        _block(2, tm.Goto(BlockId(1), SPAN)),
        _block(3, _ret(), _blank())), check_only=True)
    _passes(function)


def test_a_drop_of_a_type_parameter_in_a_check_only_function_passes():
    _passes(_keep(check_only=True))


def test_a_drop_of_a_type_parameter_in_another_function_is_refused():
    _refused(_keep(check_only=False, span=BAD), "drop of an owning type")


def test_a_copy_of_a_type_parameter_into_an_owned_argument_is_refused():
    call = st.Call(_local(0), st.Direct("unit$eat", "eat"), ((_copy(1), OWNED),), BAD)
    function = replace(_function([BLANK, T], _block(0, _ret(), call, _drop(1)),
                                 params=((1, OWNED),)), check_only=True)
    _refused(function, "no copy of an owning value into an owned argument",
             declared={"unit$eat": DeclaredParams((OWNED,))})


def test_a_choice_in_another_function_is_refused():
    function = _function([BLANK], _block(0, tm.Choice((BlockId(1),), BAD)),
                         _block(1, _ret(), _blank()))
    _refused(function, "a check-only form only in a check-only function")
