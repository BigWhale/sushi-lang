"""The wrapper that a `??` reads through, in the completeness check (docs/design/ir.md 7.9).

A REJECT row at the operand of a `??` is a borrowed view only when another owner keeps the
wrapper: a local that a borrow binds, a field or an element. Over a binder that owns, it is a
gap. The bodies and the tables are made by hand; no test runs the compiler.
"""
from __future__ import annotations

import pytest

from sushi_lang.internals.report import Span
from sushi_lang.semantics.ownership import Ownership
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import patterns as p
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.body import ExpandCopies, Instance, ShirBody, ShirLocal
from sushi_lang.semantics.shir.decls import DeclNames
from sushi_lang.semantics.shir.ids import LocalId, ShirId
from sushi_lang.semantics.shir.lift import LiftResults
from sushi_lang.semantics.shir.nodes import ShirBlock
from sushi_lang.semantics.shir.ownership import OwnershipResults
from sushi_lang.semantics.shir.ownership_check import missing_ownership
from sushi_lang.semantics.shir.side_table import MissingAnswer
from sushi_lang.semantics.shir.typeck import TypeckResults
from sushi_lang.semantics.typesys import BorrowMode

AT = Span(1, 5, 1, 6)
OWNER, VIEW = LocalId(0), LocalId(1)


def _name(node: int, local: LocalId) -> e.LocalRef:
    return e.LocalRef(ShirId(node), AT, local)


def _gaps(operand: e.ShirExpr, wrap, rows: dict[int, Ownership]) -> list[MissingAnswer]:
    """The gaps of the body that `wrap` makes around the statement `operand??`."""
    statement = s.ExprStmt(ShirId(90), AT, e.Try(ShirId(91), AT, operand))
    decls = DeclNames()
    body = ShirBody(decls.declare("read"), Instance(), [],
                    [ShirLocal(OWNER, "r", None, AT), ShirLocal(VIEW, "v", None, AT)],
                    ShirBlock(ShirId(92), AT, wrap(statement)), ExpandCopies())
    table = OwnershipResults()
    table.record_ownership(operand.shir_id, Ownership.REJECT)
    for node, ownership in rows.items():
        table.record_ownership(ShirId(node), ownership)
    return missing_ownership(body, TypeckResults(), LiftResults(), table)


def _reference_let(statement):
    borrow = e.Borrow(ShirId(10), AT, _name(11, OWNER), BorrowMode.PEEK)
    return [s.Assign(ShirId(12), AT, _name(13, VIEW), borrow, True), statement]


def _destructure(statement):
    return [s.Destructure(ShirId(12), AT, [s.Nested([VIEW], AT), s.Discard()], _name(10, OWNER)),
            statement]


def _match(by: p.BindMode, consumes: bool):
    def wrap(statement):
        arm = p.Arm(p.Tuple(ShirId(14), AT, [p.PatBinding(VIEW, by)]),
                    ShirBlock(ShirId(15), AT, [statement]))
        return [s.Match(ShirId(12), AT, _name(10, OWNER), [arm], consumes)]
    return wrap


GAP = MissingAnswer("ownership other than reject", "LocalRef", AT)


@pytest.mark.parametrize("wrap, rows, gaps", [
    (_reference_let, {}, []),
    (_destructure, {10: Ownership.REJECT}, []),
    (_destructure, {10: Ownership.MOVE}, [GAP]),
    (_match(s.Bare(), False), {}, []),
    (_match(s.Ref(BorrowMode.PEEK), False), {}, []),
    (_match(p.Nom(), True), {10: Ownership.MOVE}, [GAP]),
], ids=["reference let", "borrowed destructure", "owned destructure", "bare binder",
        "peek binder", "nom binder"])
def test_a_reject_at_a_try_over_a_binding(wrap, rows, gaps) -> None:
    assert _gaps(_name(1, VIEW), wrap, rows) == gaps


@pytest.mark.parametrize("operand", [
    e.Field(ShirId(1), AT, _name(2, OWNER), "r", AT),
    e.Index(ShirId(1), AT, _name(2, OWNER), _name(3, VIEW), False),
], ids=["field", "element"])
def test_a_reject_at_a_try_over_a_place_is_a_borrowed_view(operand: e.ShirExpr) -> None:
    assert _gaps(operand, lambda statement: [statement], {}) == []
