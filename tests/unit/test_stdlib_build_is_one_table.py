"""The stdlib builder is one function (#912).

The table of the bitcode units is gone: the back end emits the string methods that stay
generated, so `build_all` writes the symbol manifest and the marker, and no `.bc` file.
"""
from __future__ import annotations

import ast
from pathlib import Path

from sushi_lang.sushi_stdlib import build


def test_build_all_is_the_only_build_function():
    tree = ast.parse(Path(build.__file__).read_text())
    names = [
        node.name for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("build_")
    ]
    assert names == ["build_all"]
