"""The string search of the emitters is one skeleton: `_emit_search` in
`backend/runtime/string_methods.py` (#909).

`split_once` and `rsplit_once` differ only in the scan direction, so each is a caller of the
one skeleton. A function in `string_methods.py` other than the skeleton that calls a byte scan is a
copy of the search, and a fault in a copy must then be fixed more than once. `contains`,
`find`, `find_last`, `count` and `replace` are Sushi (`find_bytes` of
`<collections/strings>`), so this gate does not see them.

The byte scan itself is one helper, `emit_find_bytes` in `backend/runtime/text_scan.py`
(`memchr` for the first byte, then `memcmp` for the rest). The skeleton calls it, and so do
the steps of the `split` and `lines` iterators (`backend/runtime/iterators.py`).

The call of `memchr` is one helper too, `emit_memchr` in the same module. It has two callers:
`emit_find_bytes`, and `_byte_search` of the array search
(`backend/types/arrays/methods/search.py`), which finds a `u8` or an `i8` element. No other
function of the backend or of the string generators names `memchr`.
"""
from __future__ import annotations

import ast
from pathlib import Path

import llvmlite.ir as ir

from sushi_lang.backend.runtime import iterators, text_scan
from sushi_lang.backend.types.arrays.methods import search as array_search
from sushi_lang.backend.runtime import string_methods as search

SEARCH = Path(search.__file__)
SKELETON = "_emit_search"
HELPER = "emit_find_bytes"
MEMCHR_HELPER = "emit_memchr"
TEXT_SCAN = Path(text_scan.__file__)
BACKEND = TEXT_SCAN.parents[1]
METHODS = SEARCH.parent
RUNTIME = Path(iterators.__file__)
HELPER_CALLERS = {
    (RUNTIME, "_split_step"),
    (RUNTIME, "_lines_step"),
}
MEMCHR_CALLERS = {
    (TEXT_SCAN, HELPER),
    (Path(array_search.__file__), "_byte_search"),
}
SCANS = {HELPER, "emit_find_last_bytes"}
SCAN_BLOCKS = {"size_check", "search", "found", "exhausted"}
PUBLIC = {
    "emit_string_split_once",
    "emit_string_rsplit_once",
}


def _functions(path: Path = SEARCH) -> dict[str, ast.FunctionDef]:
    tree = ast.parse(path.read_text())
    return {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}


def _callees(fn: ast.FunctionDef) -> set[str]:
    return {
        n.func.id
        for n in ast.walk(fn)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }


def _reaches_skeleton(name: str, functions: dict[str, ast.FunctionDef], seen: set[str]) -> bool:
    if name == SKELETON:
        return True
    if name in seen or name not in functions:
        return False
    seen.add(name)
    return any(_reaches_skeleton(c, functions, seen) for c in _callees(functions[name]))


def test_only_the_skeleton_calls_a_scan():
    functions = _functions()
    scanners = {name for name, fn in functions.items() if _callees(fn) & SCANS}
    assert scanners == {SKELETON}


def test_every_search_method_calls_the_skeleton():
    functions = _functions()
    missing = {name for name in PUBLIC if not _reaches_skeleton(name, functions, set())}
    assert not missing


def test_the_gate_sees_a_copy():
    copy = ast.parse('def emit_copy(b):\n    emit_find_bytes(b, 0, 0, 0, 0, 0)\n').body[0]
    assert isinstance(copy, ast.FunctionDef)
    assert _callees(copy) & SCANS


def test_every_search_method_emits_the_same_scan():
    module = ir.Module(name="search_gate")
    for name in sorted(PUBLIC):
        func = getattr(search, name)(module)
        blocks = {b.name for b in func.blocks}
        assert SCAN_BLOCKS <= blocks


def test_the_skeleton_scans_with_the_helper():
    assert HELPER in _callees(_functions()[SKELETON])


def test_split_and_lines_scan_with_the_helper():
    missing = {name for path, name in HELPER_CALLERS
               if HELPER not in _callees(_functions(path)[name])}
    assert not missing


def test_only_the_helper_names_memchr():
    namers, callers = set(), set()
    for path in [*METHODS.rglob("*.py"), *BACKEND.rglob("*.py")]:
        for name, fn in _functions(path).items():
            if any(isinstance(n, ast.Constant) and n.value == "memchr" for n in ast.walk(fn)):
                namers.add((path, name))
            if MEMCHR_HELPER in _callees(fn):
                callers.add((path, name))
    assert namers == {(TEXT_SCAN, MEMCHR_HELPER)}
    assert callers == MEMCHR_CALLERS
