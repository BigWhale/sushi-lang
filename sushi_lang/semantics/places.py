"""The one walk from a place expression to its root (#784).

A place is a chain of steps off a root: `a.b[i].c()??`. Each pass asks its own question
about the chain -- which local it reads out of, which constant it writes into, where a
call boundary cuts it -- but the WALK is one. A caller says which steps it crosses and
where it stops early; it never walks the chain itself.

The walk serves two trees: the AST, which the `scope` pass reads, and SHIR, which the
passes after it read (docs/design/ir.md 7.4). `Step` and `Walked` are the one vocabulary,
and the walk reads a node through the small adapter of its tree (`_ast_step`,
`_shir_step`), which answers the kind of the step and the node that it steps to.

The module sits outside both passes, so the typecheck pass does not import the borrow
pass. `tests/unit/test_place_walk_is_total.py` holds the walk total over the `Expr`
union and the `ShirExpr` union, and refuses a hand-rolled root walk anywhere else under
`semantics/`.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Optional

from sushi_lang.semantics.ast import (
    ArrayLiteral, BinaryOp, BlankLit, BoolLit, Borrow, CharLit, Call, CastExpr, DotCall,
    DynamicArrayFrom, DynamicArrayNew, EnumConstructor, Expr, FloatLit, IndexAccess,
    InterpolatedString, IntLit, Lambda, MemberAccess, MethodCall, Name, RangeExpr, Spread,
    StringLit, TryExpr, TupleLiteral, UnaryOp,
)
from sushi_lang.semantics.method_effects import gets_a_slot
from sushi_lang.semantics.ownership import is_own_type
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.shir.ids import LocalId
from sushi_lang.semantics.shir.loop_kind import Cursor, HashMapCursor, LoopKind
from sushi_lang.semantics.shir.nodes import Hole, ShirNode
from sushi_lang.semantics.type_predicates import is_instance_of
from sushi_lang.semantics.typesys import Type, deref_type

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.typeck import TypeckResults

# The SHIR kinds that name storage of the program: SLIR lowering gives an operand of one the
# place itself (`Lowering.operand`). Any other operand that is no constant is a temporary of
# its statement, and a view local when its value is a view (a slice, a view call, a `??`).
# The `borrow` pass reads the same kinds (`calls._held_in_a_region`).
NAMED_PLACES = (e.LocalRef, e.StorageRef, e.Field, e.Index)


class Step(enum.Flag):
    """The kinds of step a walk may cross on its way to the root."""

    NONE = 0
    MEMBER = enum.auto()   # `x.f`
    INDEX = enum.auto()    # `x[i]`
    CALL = enum.auto()     # `x.m(...)`, a MethodCall or a DotCall
    TRY = enum.auto()      # `x??`


# Every other expression kind ENDS a walk: it has no receiver a chain continues through.
NOT_A_STEP: tuple[type, ...] = (
    Name, IntLit, FloatLit, BoolLit, CharLit, BlankLit, StringLit, InterpolatedString,
    ArrayLiteral, UnaryOp, BinaryOp, Call, EnumConstructor, DynamicArrayNew,
    DynamicArrayFrom, CastExpr, Borrow, RangeExpr, Spread, Lambda, TupleLiteral,
)

# The SHIR kinds that END a walk. A `Call` is not here: a dotted call is a step, and a call
# with no receiver ends the walk (`_shir_step`).
SHIR_NOT_A_STEP: tuple[type, ...] = (
    e.Lit, e.LocalRef, e.ConstRef, e.StorageRef, e.GlobalRef, e.Unary, e.Binary, e.Cast,
    e.Borrow, e.Take, e.Lambda, e.StructInit, e.EnumInit, e.TupleInit, e.ArrayInit,
    e.Range, e.Interp, Hole,
)


@dataclass(frozen=True)
class Walked:
    """Where a walk ended, and how it got there.

    `node` is the root, or the first node the walk did not cross (a call it may not cross,
    a literal, None). `path` holds every node the walk crossed, outermost first. `stop` is
    what the `stop` parameter answered when it halted the walk at `node`, else None.
    """

    node: Optional[Expr]
    path: tuple[Expr, ...] = ()
    stop: Any = None

    @property
    def name(self) -> Optional[Name]:
        """The root as a `Name`, or None when the walk ended anywhere else."""
        return self.node if isinstance(self.node, Name) else None

    @property
    def local(self) -> Optional[LocalId]:
        """The root as the local of a SHIR `LocalRef`, or None when the walk ended anywhere
        else."""
        return self.node.local if isinstance(self.node, e.LocalRef) else None


def walk_place(expr: Any, steps: Step, *,
               crosses_call: Optional[Callable[[Any], bool]] = None,
               stop: Optional[Callable[[Any], Any]] = None) -> Walked:
    """Walk `expr`, an AST or a SHIR expression, toward its root, crossing only the kinds
    in `steps`.

    `crosses_call` narrows `Step.CALL` to the calls it accepts. `stop` is asked at each
    member step before it is crossed; a non-None answer halts the walk there (an alias,
    a namespace), and the answer is kept in `Walked.stop`.
    """
    path: list[Any] = []
    node = expr
    while True:
        step = _shir_step(node) if isinstance(node, ShirNode) else _ast_step(node)
        # The backstop: a kind no arm crosses ends the walk, so a new expression kind is
        # never walked through by accident.
        if step is None or step[0] not in steps:
            return Walked(node, tuple(path))
        kind, inner = step
        if kind is Step.MEMBER and stop is not None:
            answer = stop(node)
            if answer is not None:
                return Walked(node, tuple(path), answer)
        if kind is Step.CALL and crosses_call is not None and not crosses_call(node):
            return Walked(node, tuple(path))
        path.append(node)
        node = inner


#: The calls that are a step of a place, by name and count of arguments: the payload of an
#: `Own@(T)` (#409) and the slot of a `HashMap@(K, V)`.
PLACE_CALLS = frozenset({("get", 0), ("get_or_insert", 2)})


def is_place_call(node: Any) -> bool:
    """Whether the SHIR `node` has the shape of a call of `PLACE_CALLS`, which a reference
    may point into. The caller asks the type."""
    return (isinstance(node, e.Call) and isinstance(node.target, e.Dotted)
            and (node.target.name, len(node.args)) in PLACE_CALLS)


def names_a_place(expr: e.ShirExpr) -> bool:
    """Whether `expr` is written as a place that a `let` reference may point into: a name, or a
    field, an element or a `PLACE_CALLS` chain off one. A slice is a new descriptor and no
    place (docs/design/slices.md). `reaches_storage` asks the types."""
    if isinstance(expr, e.Slice):
        return False
    return isinstance(_reference_walk(expr).node,
                      (e.LocalRef, e.StorageRef, e.ConstRef, e.GlobalRef))


def reaches_storage(answers: TypeckResults, expr: e.ShirExpr) -> bool:
    """Whether each call of the place `expr` reads storage that its receiver keeps: a
    `get()` the payload of an `Own@(T)`, and a `get_or_insert(k, v)` the slot of a
    `HashMap@(K, V)`. A call of that name on any other type answers a temporary."""
    return all(_keeps_the_place(step.target.name,
                                deref_type(answers.type_of(step.target.recv.shir_id)))
               for step in _reference_walk(expr).path
               if isinstance(step, e.Call) and isinstance(step.target, e.Dotted))


def _reference_walk(expr: e.ShirExpr) -> Walked:
    return walk_place(expr, Step.MEMBER | Step.INDEX | Step.CALL, crosses_call=is_place_call)


def _keeps_the_place(method: str, receiver: Optional[Type]) -> bool:
    return (is_instance_of(receiver, "HashMap") if method == "get_or_insert"
            else is_own_type(receiver))


#: The producers whose item has storage in the container.
_ADDRESSABLE = frozenset({"iter", "keys", "values"})


def walks_places(kind: Optional[LoopKind], iterable: e.ShirExpr) -> bool:
    """Whether the item of a walk of `iterable` has storage in a container, so that a `peek` or
    a `poke` binder can point into it (CE2423)."""
    return (isinstance(kind, (Cursor, HashMapCursor)) and isinstance(iterable, e.Call)
            and isinstance(iterable.target, e.Dotted) and iterable.target.name in _ADDRESSABLE)


def is_a_place(expr: e.ShirExpr) -> bool:
    """Whether `expr` is a name, or a field or an element chain off one."""
    return isinstance(walk_place(expr, Step.MEMBER | Step.INDEX).node,
                      (e.LocalRef, e.StorageRef, e.ConstRef))


def slot_receiver(answers: TypeckResults, node: e.ShirExpr) -> Optional[e.ShirExpr]:
    """The receiver of `node` when `node` is a get-out of a slot (`get`, `first` or `last` of
    a container, `gets_a_slot`) on a place, else None. A reference binder of a match over the
    whole call points into the slot. A slice is a new descriptor and no place
    (docs/design/slices.md)."""
    resolved = answers.callee_of(node.shir_id) if isinstance(node, e.Call) else None
    callee = resolved.callee if resolved is not None else None
    if (not isinstance(callee, Builtin) or not gets_a_slot(callee.method)
            or isinstance(callee.recv, e.Slice) or not is_a_place(callee.recv)):
        return None
    return callee.recv


def _ast_step(node: Optional[Expr]) -> Optional[tuple[Step, Expr]]:
    """The adapter of the AST: the kind of the step at `node` and the node it goes to."""
    match node:
        case MemberAccess():
            return Step.MEMBER, node.receiver
        case IndexAccess():
            return Step.INDEX, node.array
        case MethodCall() | DotCall():
            return Step.CALL, node.receiver
        case TryExpr():
            return Step.TRY, node.expr
    return None


def _shir_step(node: ShirNode) -> Optional[tuple[Step, e.ShirExpr]]:
    """The adapter of SHIR: the kind of the step at `node` and the node it goes to. A
    slice is an element step, as an AST slice is an `IndexAccess`; a call steps to its
    receiver only when it has one."""
    match node:
        case e.Field():
            return Step.MEMBER, node.base
        case e.Index() | e.Slice():
            return Step.INDEX, node.base
        case e.Call(target=e.Dotted()):
            return Step.CALL, node.target.recv
        case e.Try():
            return Step.TRY, node.inner
    return None


def unwrap_try(expr: Optional[Expr]) -> Optional[Expr]:
    """Strip every `??` from an expression, leaving what it actually evaluates."""
    while isinstance(expr, TryExpr):
        expr = expr.expr
    return expr
