"""Expression shape probes of the borrow pass.

`read_type` and `view_receiver` read a SHIR node: the type of the value of a node, and the
receiver of a container get-out. What a view of a value reads is `loans.loans_of`.
"""

from __future__ import annotations
from typing import Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.method_effects import (
    STRING_FAMILY, answers_view, is_string_byte_view)
from sushi_lang.semantics.generics.builtin_signatures import builtin_signature_of
from sushi_lang.semantics.ownership import TypeClass
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.nodes import ShirNode
from sushi_lang.semantics.shir.typeck_check import misses_an_answer
from sushi_lang.semantics.typesys import Type, deref_type
from .callees import builtin_of
from .state import BorrowState

if TYPE_CHECKING:
    from . import BorrowChecker

# A read through an owner crosses every step: a field, an element, a call's receiver, a `??`.
OWNER_STEPS = Step.MEMBER | Step.INDEX | Step.CALL | Step.TRY


def view_receiver(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a call of a built-in method whose answer is a view of what the
    receiver holds (`answers_view`: a container get-out or `string.as_bytes`), or None."""
    callee = builtin_of(checker, node)
    if callee is not None and answers_view(callee.method):
        return callee.recv
    return None


def string_byte_view_receiver(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a `string.as_bytes()` call, or None for any other node."""
    callee = builtin_of(checker, node)
    if callee is not None and is_string_byte_view(callee.method):
        return callee.recv
    return None


def string_view_receiver(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a call of a string method whose answer is a view of the receiver
    (`answers_view`: `split_once`, `rsplit_once`, `as_bytes`), or None."""
    callee = builtin_of(checker, node)
    if (callee is not None and callee.method.family == STRING_FAMILY
            and answers_view(callee.method)):
        return callee.recv
    return None


def read_through_call(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The receiver of a call of a built-in method that reads a borrowed receiver through
    (`or_err`), when the receiver is a wrapper that owns, or None. The caller asks who owns the
    receiver (`consume.read_through_receiver`)."""
    callee = builtin_of(checker, node)
    if callee is None:
        return None
    receiver_type = deref_type(read_type(checker, callee.recv))
    signature = builtin_signature_of(receiver_type, callee.method.name)
    if (signature is None or not signature.reads_borrow_through
            or checker.types.type_class(receiver_type) is not TypeClass.MOVE):
        return None
    return callee.recv


def storage_state(checker: 'BorrowChecker', node: e.StorageRef) -> BorrowState:
    """The borrow state of the `var` that `node` names, keyed by the symbol of its global. A
    `var` is no local of the body, so its state is made at its first borrow."""
    symbol = checker.answers().global_of(node.shir_id)
    if symbol is None:
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="a unit variable with no global reached the "
                                       "borrow pass")
    state = checker.borrow_state.get(symbol)
    if state is None:
        state = BorrowState(name=checker.decl_name(node.decl), local=symbol,
                            var_type=read_type(checker, node))
        checker.borrow_state[symbol] = state
    return state


def chain_call_boundary(expr: object) -> Optional[Span]:
    """The span of the boundary that keeps a write receiver from reaching a root through member
    and index steps only, or None. The test is deliberately INVERTED, "a root is fine", so a new
    expression kind is rejected (docs/design/borrowing.md 5). A constant is a root too:
    typecheck refuses its write (CE2096)."""
    end = walk_place(expr, Step.MEMBER | Step.INDEX).node
    if end is None or isinstance(end, (e.LocalRef, e.StorageRef, e.ConstRef)):
        return None
    return end.loc


def readonly_view_on_path(checker: 'BorrowChecker',
                          expr: object) -> Optional[e.Slice | e.Call]:
    """The slice or the bytes `s.as_bytes()` that a write through `expr` crosses, or None
    (S4)."""
    walked = walk_place(
        expr, Step.MEMBER | Step.INDEX | Step.CALL,
        crosses_call=lambda call: string_byte_view_receiver(checker, call) is not None)
    for node in walked.path:
        if isinstance(node, e.Slice):
            return node
        if isinstance(node, e.Call) and string_byte_view_receiver(checker, node) is not None:
            return node
    return None


def unknown(checker: 'BorrowChecker', node: object) -> bool:
    """Whether `node` is unknown: an error hole, or a node with no answer that it needs, in
    a body whose walk in typecheck reported an error (docs/design/ir.md 7.9)."""
    return (checker.typecheck_failed and isinstance(node, ShirNode)
            and misses_an_answer(checker.answers(), node))


def read_type(checker: 'BorrowChecker', node: object) -> Optional[Type]:
    """The type of the value that the SHIR node `node` makes or reads. A local has the type of
    its state, which keeps the reference type of a `peek` or a `poke` parameter; every other
    node has the type that the typecheck pass answered."""
    if isinstance(node, e.LocalRef):
        state = checker.borrow_state.get(node.local)
        return state.var_type if state is not None else checker.local_type(node.local)
    if isinstance(node, e.ExprNode):
        return checker.answers().type_of(node.shir_id)
    return None
