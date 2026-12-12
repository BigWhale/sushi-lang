"""The chain of `public use` has one walk (#1477).

`_reach` (`semantics/passes/namespaces.py`) is the one walk of the re-exports of an
import. The dot and the bare name (`_provider_for`, `Provider.reaches`), the units of the
flat scope (`units_reached`) and the stdlib reach of CW3002 (`flat_stdlib_reach`) all
read its answer. A second walk could follow a chain that the first does not, and then a
warning and the name resolution disagree (CW3002 did, before #1477).

The scan parses each module under `sushi_lang/` and finds each function that follows a
`public use` to the next unit: a comprehension filter, or one chain of nested `if` tests
of a loop, that reads `.is_public` and `.alias` of one `use` statement together (also
through a walrus, `(u := x).is_public`). Two sibling `if`s are not one chain. Only
`_reach` may do that.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
WALKS = {("semantics/passes/namespaces.py", "_reach")}


def _attributes(node: ast.AST) -> set:
    """Each `x.attr` in the node, as (x, attr). In `(x := y).attr` the name is x."""
    found = set()
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Attribute):
            continue
        value = sub.value
        if isinstance(value, ast.NamedExpr):
            value = value.target
        if isinstance(value, ast.Name):
            found.add((value.id, sub.attr))
    return found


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


def _own_chains(loop: ast.AST) -> list:
    """The chains of conditions of the body of one loop, not those of a nested loop or
    function. A chain is the test of one `if` with the tests of the `if`s that hold it in
    their body; an `elif` or an `else` starts a new chain. The test of a `while` loop
    starts each chain."""
    head = [loop.test] if isinstance(loop, ast.While) else []
    chains = [head] if head else []
    stack = [(each, head) for each in (*loop.body, *loop.orelse)]
    while stack:
        each, tests = stack.pop()
        if isinstance(each, OWN_SCOPE):
            continue
        if isinstance(each, ast.If):
            chain = [*tests, each.test]
            chains.append(chain)
            stack.extend((sub, chain) for sub in each.body)
            stack.extend((sub, tests) for sub in each.orelse)
            continue
        stack.extend((sub, tests) for sub in ast.iter_child_nodes(each))
    return chains


def _loop_names(loop: ast.AST) -> set | None:
    """The names that a `for` loop binds in each round: its item, and each name that its
    own body stores, in any form of binding. None for a `while` loop, which binds no
    item."""
    if isinstance(loop, ast.While):
        return None
    item = {each.id for each in ast.walk(loop.target) if isinstance(each, ast.Name)}
    return item | {each.id for each in _own_nodes(loop)
                   if isinstance(each, ast.Name) and isinstance(each.ctx, ast.Store)}


def _follows_public_use(node: ast.AST) -> bool:
    """A comprehension filter, or one chain of `if` tests of one loop, that reads
    `x.is_public` and `x.alias` of one name. In a `for` loop the name is the item of the
    loop."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.comprehension) and _reads_both(sub.ifs):
            return True
        if isinstance(sub, LOOPS):
            names = _loop_names(sub)
            if any(_reads_both(chain, names) for chain in _own_chains(sub)):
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


def _found(source: str) -> bool:
    return _follows_public_use(ast.parse(source).body[0])


def test_the_scan_sees_a_walrus_in_the_test() -> None:
    assert _found(
        "def walk(uses):\n"
        "    for each in uses:\n"
        "        if (use := each).is_public and use.alias is None:\n"
        "            yield use\n")
    assert _found("def walk(uses):\n"
                  "    return [u for each in uses if (u := each).is_public and u.alias]\n")


def test_the_scan_joins_nested_ifs() -> None:
    assert _found(
        "def walk(uses):\n"
        "    for use in uses:\n"
        "        if use.is_public:\n"
        "            if use.alias is None:\n"
        "                yield use\n")


def test_the_scan_judges_each_if_on_its_own() -> None:
    assert not _found(
        "def walk(uses):\n"
        "    for use in uses:\n"
        "        if use.is_public:\n"
        "            print(use)\n"
        "        if use.alias is None:\n"
        "            print(use)\n")
    assert not _found(
        "def walk(uses):\n"
        "    for use in uses:\n"
        "        if use.is_public:\n"
        "            print(use)\n"
        "        elif use.alias is None:\n"
        "            print(use)\n")
