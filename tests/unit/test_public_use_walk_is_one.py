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


LOOPS = (ast.For, ast.AsyncFor, ast.While)
# A node that starts its own scope of conditions: a nested loop is judged as its own walk.
OWN_SCOPE = (*LOOPS, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _reads_both(conditions: list, names: set | None = None) -> bool:
    """Do the conditions read `x.is_public` and `x.alias` of one name (of `names`, when
    given)?"""
    read = set()
    for cond in conditions:
        read |= _attributes(cond)
    public = {name for name, attr in read if attr == "is_public"
              and (names is None or name in names)}
    return any((name, "alias") in read for name in public)


def _own_nodes(loop: ast.AST) -> list:
    """The nodes of the body of one loop, not those of a nested loop or function."""
    found = []
    stack = [*loop.body, *loop.orelse]
    while stack:
        each = stack.pop()
        if isinstance(each, OWN_SCOPE):
            continue
        found.append(each)
        stack.extend(ast.iter_child_nodes(each))
    return found


def _own_ifs(loop: ast.AST) -> list:
    """The `if` tests of the body of one loop, not those of a nested loop or function."""
    return [each.test for each in _own_nodes(loop) if isinstance(each, ast.If)]


def _loop_names(loop: ast.AST) -> set | None:
    """The names that a `for` loop binds in each round: its item, and each name that its
    own body assigns. None for a `while` loop, which binds no item."""
    if isinstance(loop, ast.While):
        return None
    targets = [loop.target, *(target for each in _own_nodes(loop)
                              if isinstance(each, ast.Assign) for target in each.targets)]
    return {each.id for target in targets for each in ast.walk(target)
            if isinstance(each, ast.Name)}


def _follows_public_use(node: ast.AST) -> bool:
    """A comprehension filter, or the `if` tests of one loop, that read `x.is_public` and
    `x.alias` of one name. In a `for` loop the name is the item of the loop."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.comprehension) and _reads_both(sub.ifs):
            return True
        if isinstance(sub, LOOPS):
            conditions = _own_ifs(sub)
            if isinstance(sub, ast.While):
                conditions.append(sub.test)
            if _reads_both(conditions, _loop_names(sub)):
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
