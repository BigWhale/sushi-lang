"""Where the path through a SHIR statement goes (docs/design/ir.md 7.5).

ONE predicate for two passes: `typecheck` asks it whether a body can reach its end with no
`return` (CE0107) and whether a statement comes after one that ends the path (CE0140), and
`borrow` asks it at a join. `RULES` has a rule for each statement class (gate:
`tests/unit/test_shir_paths_are_total.py`).

A `return` leaves the function, and so does a statement that is a call of a `!` function
(docs/design/never-return.md): `calls`, the typecheck answers of the body, says which call
never returns. A reader that gives no `calls` knows no such call. With `leaves_round`, a
`break` and a `continue` end a path too: they leave the round of their loop, which is the
question of a join in a loop body and of a dead statement (CE0140).
A `break` or a `continue` outside a loop (an error hole) ends the path for the statements
after it in its block.
An `if` ends the path when it has an `else` and each of its blocks ends it. A `match` ends
it when it has an arm and each arm ends it, except a match of `uncovered`: its arms miss a
value (CE2040, CE2074), and the arm that the author adds decides its path (#886). A loop can
run zero times or break, so it does not end the path, with one exception: a `while (true)`
(the condition is the literal `true`) with no `break` that leaves it. Such a loop leaves only
through a `return` or a call that never returns. A `break` in a nested loop leaves the nested
loop, and a `break` in a lambda body is not a `break` of the loop.
Every other statement goes on to the next.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Collection, Iterator, Optional

from sushi_lang.internals import errors as er
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.body import Instance, ShirBody
from sushi_lang.semantics.shir.ids import ShirId
from sushi_lang.semantics.shir.nodes import Hole, ShirBlock

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.typeck import TypeckResults


@dataclass(frozen=True, slots=True)
class _Question:
    """What a rule asks: whether a jump ends a path, the matches that do not end it, and
    which call never returns."""
    leaves_round: bool
    uncovered: Collection[ShirId]
    calls: Optional[TypeckResults]


def terminates(node: s.ShirStmt | ShirBlock, *, leaves_round: bool = False,
               uncovered: Collection[ShirId] = frozenset(),
               calls: Optional[TypeckResults] = None) -> bool:
    """Whether every path through `node`, a statement or a block, leaves the function, or
    with `leaves_round`, leaves the round of its loop. A match whose `shir_id` is in
    `uncovered` does not end the path. A call that `calls` says never returns ends it."""
    return _ends(node, _Question(leaves_round, uncovered, calls))


def _ends(node: s.ShirStmt | ShirBlock, question: _Question) -> bool:
    if isinstance(node, ShirBlock):
        return any(_ends(statement, question) for statement in node.statements)
    rule = RULES.get(type(node))
    if rule is None:
        er.raise_internal_error("CE0000", detail=f"the path predicate has no rule for the "
                                                 f"SHIR class '{type(node).__name__}'")
    return rule(node, question)


def ends_the_path(statement: s.ShirStmt, *,
                  uncovered: Collection[ShirId] = frozenset(),
                  calls: Optional[TypeckResults] = None) -> bool:
    """Whether no statement after `statement` in its block can run: every path through it
    leaves the function or the round of its loop, or it is a `break` or a `continue`
    outside a loop (the error hole of CE1003)."""
    return (_is_a_stray_jump(statement)
            or terminates(statement, leaves_round=True, uncovered=uncovered, calls=calls))


def _is_a_stray_jump(statement: s.ShirStmt) -> bool:
    return isinstance(statement, Hole) and statement.ast_class in ("Break", "Continue")


def first_dead_statement(block: ShirBlock, body: ShirBody, *,
                         uncovered: Collection[ShirId] = frozenset(),
                         calls: Optional[TypeckResults] = None
                         ) -> Optional[tuple[s.ShirStmt, s.ShirStmt]]:
    """The statement of `block`, a block of `body`, that ends the path and the first
    statement after it.

    Two statements from two copies of an unrolled `expand`, or a copy and a statement
    around it, were not written one after the other (#854), so the one cannot make the
    other dead.
    """
    statements, copies = block.statements, body.copies
    for index, (ender, dead) in enumerate(zip(statements, statements[1:], strict=False)):
        if copies.holding(block.shir_id, index) != copies.holding(block.shir_id, index + 1):
            continue
        if ends_the_path(ender, uncovered=uncovered, calls=calls):
            return ender, dead
    return None


def reached_statements(block: ShirBlock, body: ShirBody,
                       calls: Optional[TypeckResults] = None
                       ) -> Iterator[tuple[int, s.ShirStmt]]:
    """Each statement of `block`, a block of `body`, that a path reaches, with its index.

    The unroll of an `expand` can make a statement dead that the template does not: a copy
    ends the path, in its block or in an arm, or an empty pack takes the one `break` out of
    a `while (true)` (ir.md 7.2). No diagnostic names such a statement, and `borrow` and
    SLIR lowering do not read it. In a body as written, a dead statement is CE0140, and
    `borrow` reads on.
    """
    is_copy = isinstance(body.origin, Instance) and body.origin.is_copy
    for index, statement in enumerate(block.statements):
        yield index, statement
        if ((is_copy or body.copies.holding(block.shir_id, index))
                and terminates(statement, leaves_round=True, calls=calls)):
            return


def _returns(_node: s.Return, _question: _Question) -> bool:
    return True


def _jumps(_node: s.Break | s.Continue, question: _Question) -> bool:
    return question.leaves_round


def _if(node: s.If, question: _Question) -> bool:
    return node.otherwise is not None and all(
        _ends(block, question) for block in (node.then, node.otherwise))


def _match(node: s.Match, question: _Question) -> bool:
    return (bool(node.arms) and node.shir_id not in question.uncovered
            and all(_ends(arm.body, question) for arm in node.arms))


def _expr_stmt(node: s.ExprStmt, question: _Question) -> bool:
    """A statement that is a call of a `!` function ends the path."""
    if question.calls is None or not isinstance(node.value, e.Call):
        return False
    row = question.calls.callee_of(node.value.shir_id)
    return row is not None and row.never_returns


def _loop(node: s.Loop, _question: _Question) -> bool:
    """A `while (true)` with no `break` that leaves it ends the path."""
    source = node.source
    return (isinstance(source, s.Cond) and isinstance(source.cond, e.Lit)
            and source.cond.value == e.BoolConst(True) and not _breaks(node.body))


def _breaks(block: ShirBlock) -> bool:
    """Whether a `break` in `block` leaves the loop whose body holds `block`."""
    for statement in block.statements:
        if isinstance(statement, s.Break):
            return True
        if isinstance(statement, s.If):
            if _breaks(statement.then) or (
                    statement.otherwise is not None and _breaks(statement.otherwise)):
                return True
        elif isinstance(statement, s.Match):
            if any(_breaks(arm.body) for arm in statement.arms):
                return True
        elif isinstance(statement, s.Expand) and _breaks(statement.body):
            return True
    return False


def _goes_on(_node: Any, _question: _Question) -> bool:
    return False


#: The rule of each statement class: whether every path through the statement leaves.
RULES: dict[type, Callable[[Any, _Question], bool]] = {
    s.Return: _returns,
    s.Break: _jumps,
    s.Continue: _jumps,
    s.If: _if,
    s.Match: _match,
    s.Assign: _goes_on,
    s.Destructure: _goes_on,
    s.ExprStmt: _expr_stmt,
    s.Loop: _loop,
    s.Assert: _goes_on,
    s.Expand: _goes_on,
    Hole: _goes_on,
}
