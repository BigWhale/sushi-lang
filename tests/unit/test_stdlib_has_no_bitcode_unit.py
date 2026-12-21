"""The stdlib has no bitcode unit.

The string methods that stay generated are backend emitters
(`backend/runtime/string_methods.py`): each module that calls one emits it with internal
linkage. So the build of the stdlib writes no `.bc` file, and no code links one.
"""
from __future__ import annotations

from pathlib import Path

from sushi_lang.backend import driver, stdlib_linker
from sushi_lang.backend.stdlib_builder import detect_platform, ensure_stdlib_built
from sushi_lang.sushi_stdlib import build

DIST = Path(build.__file__).parent / "dist"


def test_the_build_writes_no_bitcode():
    ensure_stdlib_built()
    assert not list((DIST / detect_platform()).rglob("*.bc"))


def test_no_code_links_bitcode():
    assert not hasattr(stdlib_linker.StdlibLinker, "link_stdlib_modules")
    assert not hasattr(stdlib_linker.StdlibLinker, "_resolve_stdlib_unit")
    assert not hasattr(driver.LLVMDriver, "compile_stdlib_to_object")
    assert not hasattr(build, "STDLIB_BITCODE_UNITS")
