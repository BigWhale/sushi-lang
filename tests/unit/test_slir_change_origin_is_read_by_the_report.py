"""Gate: the source form of a change (`ChangeOrigin`, the field `origin` of a SLIR statement)
is for the text of a diagnostic only. No rule reads it (docs/design/ir.md 8.6).

An `ast` scan of `semantics/slir/` and `backend/`: an attribute read `.origin` stands only in
`slir/borrowck/touches.py`, which copies it into a `Touch`, and in `slir/borrowck/report.py`,
which words the diagnostic. The `origin` of a SHIR body (`body.origin`, what made the body)
is another field and is not read here. It reads Python source; it does not run the compiler.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
SCANNED = (ROOT / "semantics" / "slir", ROOT / "backend")
READERS = {"semantics/slir/borrowck/touches.py", "semantics/slir/borrowck/report.py"}


def _is_body(node: ast.expr) -> bool:
    name = node.id if isinstance(node, ast.Name) else (
        node.attr if isinstance(node, ast.Attribute) else "")
    return name == "body"


def _reads(path: Path) -> list[int]:
    return [node.lineno for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.Attribute) and node.attr == "origin"
            and isinstance(node.ctx, ast.Load) and not _is_body(node.value)]


def test_the_report_reads_the_origin():
    assert _reads(ROOT / "semantics/slir/borrowck/report.py")


def test_only_the_check_of_a_view_reads_the_origin():
    found = {str(path.relative_to(ROOT)): lines for folder in SCANNED
             for path in sorted(folder.rglob("*.py")) if (lines := _reads(path))}
    assert set(found) <= READERS, found
