"""The search of one byte from the end is one helper, `emit_last_byte` in
`backend/runtime/text_scan.py` (#1631).

It has two callers: `emit_find_last_bytes`, the search of `rsplit_once`, and
`emit_array_last_index_before`, the stdlib-only array method under `find_last`. A third
caller, or a caller that is gone, is a second home of the word loop.
"""
from __future__ import annotations

import ast
from pathlib import Path

from sushi_lang.backend.runtime import text_scan

HELPER = "emit_last_byte"
BACKEND = Path(text_scan.__file__).parents[1]
CALLERS = {
    ("runtime/text_scan.py", "emit_find_last_bytes"),
    ("types/arrays/methods/search.py", "emit_array_last_index_before"),
}


def test_the_word_loop_has_two_callers():
    callers = {
        (path.relative_to(BACKEND).as_posix(), fn.name)
        for path in BACKEND.rglob("*.py")
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(fn, ast.FunctionDef)
        for call in ast.walk(fn)
        if isinstance(call, ast.Call)
        and HELPER in (getattr(call.func, "id", None), getattr(call.func, "attr", None))
    }
    assert callers == CALLERS
