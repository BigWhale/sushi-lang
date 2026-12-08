"""Each name in `INLINE_RUNTIME_SYMBOLS` is a name that a generator emits (#1446).

The set is kept by hand. A name that no generator emits is a stale entry: its only
effect is that an `unsafe external` of that name is CE5013. The generators give the
emitted name as a string literal, so a static scan of the compiler source finds it
with no code generation.
"""
from __future__ import annotations

import ast
from pathlib import Path

import sushi_lang
from sushi_lang.semantics import externs_manifest
from sushi_lang.semantics.externs_manifest import INLINE_RUNTIME_SYMBOLS

PACKAGE = Path(sushi_lang.__file__).parent
MANIFEST = Path(externs_manifest.__file__)


def _literals(path: Path) -> set[str]:
    """The string literals of a module, docstrings excluded."""
    tree = ast.parse(path.read_text())
    docstrings = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return {
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
        and id(n) not in docstrings
    }


def test_every_inline_runtime_symbol_is_emitted() -> None:
    literals: set[str] = set()
    for path in PACKAGE.rglob("*.py"):
        if path != MANIFEST:
            literals |= _literals(path)
    stale = sorted(INLINE_RUNTIME_SYMBOLS - literals)
    assert not stale, f"no generator emits {stale}"
