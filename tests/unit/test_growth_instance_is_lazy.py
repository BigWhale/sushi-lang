"""The growth rule spells the name of a copy only when it emits CE0151 (#1536).

`Monomorphizer.refuses_growth` takes the name of the copy as a callable. Most copies do not
grow, and a refusal at a site that was reported already is silent, so the name is built
only for the diagnostic. These tests call the rule over hand-built data; they do not run
the compiler.
"""
from __future__ import annotations

import pytest

from sushi_lang.internals.errors import ERR
from sushi_lang.internals.report import Reporter
from sushi_lang.semantics.generics.monomorphize import Monomorphizer
from sushi_lang.semantics.typesys import BuiltinType

I32 = BuiltinType.I32
TEMPLATE = ("fn", None, "f")


def _never() -> str:
    pytest.fail("the growth rule spelled the name of a copy that it does not report")


def test_a_copy_that_does_not_grow_never_spells_its_name():
    monomorphizer = Monomorphizer(reporter=Reporter())
    assert not monomorphizer.refuses_growth("f@i32", TEMPLATE, (I32,), "function", "f",
                                            _never)


def test_a_refused_copy_names_its_instance_and_a_second_refusal_is_silent():
    reporter = Reporter()
    monomorphizer = Monomorphizer(reporter=reporter)
    assert monomorphizer.refuses_growth("f@i32", TEMPLATE, (I32,), "function", "f",
                                        lambda: "f@(i32)", force=True)
    messages = [d.message for d in reporter.items if d.code == ERR.CE0151.code]
    assert len(messages) == 1 and "'f@(i32)'" in messages[0]
    assert monomorphizer.refuses_growth("f@i32", TEMPLATE, (I32,), "function", "f",
                                        _never, force=True)
