"""The chain of `public use` has one walk (#1477).

`_reach` (`semantics/passes/namespaces.py`) is the one walk of the re-exports of an
import. The dot and the bare name (`_provider_for`, `Provider.reaches`), the units of the
flat scope (`units_reached`) and the stdlib reach of CW3002 (`flat_stdlib_reach`) all
read its answer. A second walk could follow a chain that the first does not, and then a
warning and the name resolution disagree (CW3002 did, before #1477).

The scan parses each module under `sushi_lang/` and finds each function that follows a
`public use` to the next unit: a comprehension or a loop that reads `.is_public` and
`.alias` of one `use` statement together. Only `_reach` may do that.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
WALKS = {("semantics/passes/namespaces.py", "_reach")}


def _attributes(node: ast.AST) -> set:
    return {(sub.value.id, sub.attr) for sub in ast.walk(node)
            if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name)}


def _reads_both(conditions: list) -> bool:
    """Do the conditions read `x.is_public` and `x.alias` of one name?"""
    read = set()
    for cond in conditions:
        read |= _attributes(cond)
    names = {name for name, attr in read if attr == "is_public"}
    return any((name, "alias") in read for name in names)


def _follows_public_use(node: ast.AST) -> bool:
    """A comprehension filter, or a loop or an `if` inside a loop, that reads
    `x.is_public` and `x.alias` of one name."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.comprehension) and _reads_both(sub.ifs):
            return True
        if isinstance(sub, (ast.For, ast.AsyncFor, ast.While)):
            conditions = [inner.test for inner in ast.walk(sub) if isinstance(inner, ast.If)]
            if isinstance(sub, ast.While):
                conditions.append(sub.test)
            if _reads_both(conditions):
                return True
    return False


def _walkers() -> set:
    found = set()
    for path in ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and _follows_public_use(node)):
                found.add((module, node.name))
    return found


def test_public_use_has_one_walk() -> None:
    assert _walkers() == WALKS
