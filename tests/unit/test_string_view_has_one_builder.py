"""A string view has one builder: `backend/string_layout.py` (#1410).

A view is a string value with the owned bit clear and the ASCII bit of the string it reads.
`string_view` (a part of the bytes) and `whole_view` (all of them) build it. Outside the
seam, this gate refuses a call to `string_value`, `build_string_struct` or `with_flags`
that gives the owned flag 0 and the ASCII flag `ascii_of(...)` of a string.
"""
from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "sushi_lang"
SEAM_MODULE = "backend/string_layout.py"

# The positions of the owned and the ASCII flag of each string-value builder.
_FLAG_POSITIONS = {
    "string_value": (3, 4),
    "build_string_struct": (3, 4),
    "with_flags": (2, 3),
}


def _callee(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def _argument(call: ast.Call, position: int, keyword: str) -> ast.AST | None:
    for item in call.keywords:
        if item.arg == keyword:
            return item.value
    return call.args[position] if len(call.args) > position else None


def view_sites(source: str) -> list[int]:
    """The lines of each call that builds a view outside the seam."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        positions = _FLAG_POSITIONS.get(_callee(node))
        if positions is None:
            continue
        owned = _argument(node, positions[0], "owned")
        ascii = _argument(node, positions[1], "ascii")
        if (isinstance(owned, ast.Constant) and owned.value in (0, False)
                and isinstance(ascii, ast.Call) and _callee(ascii) == "ascii_of"):
            found.append(node.lineno)
    return sorted(found)


def test_a_string_view_is_built_in_the_seam_only():
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        if rel == SEAM_MODULE:
            continue
        found += [f"{rel}:{line}" for line in view_sites(path.read_text(encoding="utf-8"))]
    assert not found, (
        "build a string view through backend/string_layout.py (string_view, whole_view):\n"
        + "\n".join(found))


def test_the_seam_holds_the_view_builders():
    source = (PACKAGE / SEAM_MODULE).read_text(encoding="utf-8")
    names = {node.name for node in ast.walk(ast.parse(source))
             if isinstance(node, ast.FunctionDef)}
    assert {"string_view", "whole_view"} <= names
    assert len(view_sites(source)) == 2


def test_the_gate_sees_a_view_site():
    source = '''
def emit(builder, fat, data, size):
    string_value(builder, data, size, owned=0, ascii=ascii_of(builder, fat))
    layout.string_value(builder, data, size, 0, ascii_of(builder, fat), name="v")
    build_string_struct(builder, data, size, owned=0, ascii=ascii_of(builder, fat))
    with_flags(builder, fat, 0, ascii_of(builder, fat))
    string_value(builder, data, size, owned=1, ascii=ascii_of(builder, fat))
    with_flags(builder, fat, 0, True)
'''
    assert view_sites(source) == [3, 4, 5, 6]
