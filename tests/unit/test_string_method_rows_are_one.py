"""A string method's signature is ONE row, and every reader takes it from there (#828).

A string method used to be spelled in four places: the argument list in `METHOD_SPECS`,
a return-type ladder beside it, a 21-arm ladder in the back end that spelled the LLVM
types again, and the generators. Nothing checked that the four agreed. Now the row
holds the parameters and the return, the return-type reader and the back end both read
it, and this gate compares the row with what the emitter built.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

import llvmlite.ir as ir

from sushi_lang.backend.runtime.string_methods import FUNCTION_EMITTERS, INLINE_EMITTERS
from sushi_lang.semantics.string_methods import (
    INLINE_SPECS,
    METHOD_SPECS,
    STRING_METHOD_ARITY,
    MethodSpec,
    string_method_spec,
)

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
EMITTER = ROOT / "backend" / "expressions" / "calls" / "stdlib" / "strings.py"
NAMES = sorted(METHOD_SPECS)


def test_the_rows_are_measured():
    """The control: the table holds the names the old ladder spelled."""
    assert len(METHOD_SPECS) == 12
    for name in ("len", "concat", "strip_prefix", "rsplit_once", "split_once"):
        assert name in METHOD_SPECS


@pytest.mark.parametrize("name", NAMES)
def test_a_row_holds_every_parameter_and_the_return(name):
    spec = METHOD_SPECS[name]
    assert isinstance(spec, MethodSpec)
    assert spec.arg_count == len(spec.arg_types)
    assert spec.returns is not None


@pytest.mark.parametrize("name", NAMES)
def test_the_return_type_reader_answers_from_the_row(name):
    assert string_method_spec(name, METHOD_SPECS[name].arg_count) == METHOD_SPECS[name]


def test_the_two_rows_of_get_are_told_apart():
    """`get(i)` is an inline row and `get(a, b)` a generated row: each lookup takes the
    name and the argument count."""
    assert STRING_METHOD_ARITY["get"] == (1, 2)
    assert string_method_spec("get", 1) is INLINE_SPECS["get"]
    assert string_method_spec("get", 2) is METHOD_SPECS["get"]
    assert string_method_spec("get", 3) is None
    assert string_method_spec("get", 1).returns != string_method_spec("get", 2).returns


def test_each_row_has_one_emitter():
    assert set(INLINE_EMITTERS) | set(FUNCTION_EMITTERS) == set(METHOD_SPECS)
    assert not set(INLINE_EMITTERS) & set(FUNCTION_EMITTERS)


@pytest.mark.parametrize("name", sorted(FUNCTION_EMITTERS))
def test_the_emitter_defines_the_signature_of_the_row(name):
    from sushi_lang.backend.expressions.calls.stdlib.strings import string_method_function_type

    func = FUNCTION_EMITTERS[name](ir.Module(name="rows"))
    assert func.name == f"string_{name}"
    assert func.linkage == "internal"
    assert str(string_method_function_type(METHOD_SPECS[name])) == str(func.function_type)


def test_the_backend_spells_no_method_name():
    tree = ast.parse(EMITTER.read_text())
    spelled = {node.value for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert not sorted(spelled & set(METHOD_SPECS)), "the emitter spells a method name"
