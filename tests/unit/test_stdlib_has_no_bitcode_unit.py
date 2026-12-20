"""The stdlib has no bitcode unit.

The string methods that stay generated are backend emitters
(`backend/runtime/string_methods.py`): each module that calls one emits it with internal
linkage. So the build of the stdlib writes no `.bc` file, and the linker links none.
"""
from __future__ import annotations

from sushi_lang.sushi_stdlib.build import STDLIB_BITCODE_UNITS


def test_the_stdlib_has_no_bitcode_unit():
    assert STDLIB_BITCODE_UNITS == ()
