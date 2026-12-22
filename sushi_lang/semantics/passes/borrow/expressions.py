"""The expression arms of the borrow pass over SHIR (docs/design/ir.md 7.4, 7.9).

A read of a local reports a use after a move (CE2405, CE2435), after a destroy (CE2406)
and after a change of the owner of a `let`-borrow (CE2412). A literal, a constant and a
`var` read nothing that the body owns. An operator reads its operands after both ran (the
right operand of `and` and `or` runs on some paths only), a field reads its base, and an element and a slice read
their array and their index or bounds. An interpolation is a call (`calls.py`). Each field
of a struct construction, each part of a tuple, each payload of an enum construction and
each element of an array construction is a consuming use, and so is the operand of a
`??`: the pass decides its `Ownership` and writes the row (`consume.py`). An element and a
slice are reads through their array, plain or owning: a position that takes an owning one
refuses it (CE2411), and a `let` of one is a `let`-borrow of the root. A `Borrow` borrows
its place for the statement.
"""

from __future__ import annotations
from typing import Optional, Sequence, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.ownership import Provenance, TypeClass
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Conversion
from sushi_lang.semantics.operators import SHORT_CIRCUIT_OPS

from . import arms
from .borrows import BY_ADDRESS, check_borrow as borrow_place
from .calls import read_in_order
from .consume import (
    StatementTakes, consume, consume_named, consume_once, decide, unwrap_place)
from .diagnostics import (CopyUse, emit_use_after_move, emit_use_of_invalidated_borrow,
                          spelled)
from .flow import FlowFacts, record_exit, restore_flow, snapshot_flow
from .iterators import is_lent_name, lent_owners

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker


def check_leaf(_checker: 'BorrowChecker',
               _node: e.Lit | e.ConstRef | e.StorageRef | e.GlobalRef) -> None:
    """A literal, a constant, a `var` or a named function: it reads nothing that the body
    owns, and a `var` always holds its value."""


def check_local_ref(checker: 'BorrowChecker', node: e.LocalRef) -> None:
    read_local(checker, node.local, node.loc)


def read_local(checker: 'BorrowChecker', local: LocalId, span: Optional[Span]) -> None:
    """A read of a local: a use after a move, after a destroy, or after an invalidation."""
    state = checker.borrow_state.get(local)
    if state is None:
        return
    if state.is_moved:
        emit_use_after_move(checker, state.name, span, state)
    elif state.is_destroyed:
        checker.err.emit(er.ERR.CE2406, span, name=state.name)
    else:
        reject_a_use_after_the_change(checker, local, span)


def reject_a_use_after_the_change(checker: 'BorrowChecker', local: LocalId,
                                  span: Optional[Span]) -> bool:
    """Report CE2412 for a use of a binding whose owner changed; True when reported.

    A read and a store through a `poke` reference are both uses (#242, #1026).
    """
    state = checker.borrow_state.get(local)
    if state is None or state.invalidated_at is None:
        return False
    emit_use_of_invalidated_borrow(checker, state.name, span, state)
    return True


def check_unary(checker: 'BorrowChecker', node: e.Unary) -> None:
    arms.check(checker, node.operand)


def check_binary(checker: 'BorrowChecker', node: e.Binary) -> None:
    """The right operand of `and` and of `or` runs on some paths only: the path that
    skips it and the path through it join, as the two blocks of an `if` do. Any other
    operator reads its two operands after both ran: a right operand that changes an owner of
    the left one is CE2412, unless the left one is a copy that its position made."""
    if node.op not in SHORT_CIRCUIT_OPS:
        read_in_order(checker, (node.lhs, node.rhs),
                      lambda: f"{spelled(checker, node.lhs)} {node.op} ...")
        return
    arms.check(checker, node.lhs)
    skips = snapshot_flow(checker)
    arms.check(checker, node.rhs)
    restore_flow(checker, FlowFacts.join([skips, snapshot_flow(checker)]))


def check_cast(checker: 'BorrowChecker', node: e.Cast) -> None:
    """A cast reads its operand and takes it by POSITION: a plain one by value (ADOPT), and
    an owning one, the identity cast `a as string`, as any consuming use (a move of a local,
    CE2411 for a field). The escape of CE2411 casts the copy, or converts it when the cast
    calls a conversion."""
    arms.check(checker, node.operand)
    answers = checker.answers()
    target = display_type(answers.type_of(node.shir_id))
    clause = ("convert the copy" if isinstance(answers.conversion_of(node.shir_id), Conversion)
              else "cast the copy")
    consume(checker, node.operand, CopyUse(clause, f" as {target}"))


def check_field(checker: 'BorrowChecker', node: e.Field) -> None:
    """A field read reads its base, so a read of a field of a moved local is CE2405 at the
    local. The value is a borrow of the root: a position that takes it decides that."""
    arms.check(checker, node.base)


def check_array_init(checker: 'BorrowChecker', node: e.ArrayInit) -> None:
    """An array construction takes each element of a `Single` run by POSITION, in the
    written order. A repeated value is read, then its count (ruling R2), and each slot
    takes its own copy after the count: a count that changes an owner of a view in the
    value is CE2412. A range run reads its bounds."""
    for run in node.runs:
        if isinstance(run, e.Single):
            _take_by_position(checker, run.value)
        elif isinstance(run, e.Repeat):
            read_in_order(checker, (run.value, run.count),
                          lambda run=run: f"[{spelled(checker, run.value)}; ...]", read_value)
        else:
            read_value(checker, run.range)


def read_value(checker: 'BorrowChecker', value: e.ShirExpr) -> None:
    """Read a value. A range is no value of its own here: its bounds are read."""
    if isinstance(value, e.Range):
        arms.check(checker, value.start)
        arms.check(checker, value.end)
    else:
        arms.check(checker, value)


def check_index(checker: 'BorrowChecker', node: e.Index) -> None:
    """An element read reads its array, then its index. The value is a borrow of the root
    of the array, as a field is: a position that takes it decides that, and a plain
    element is a copy. The element is read after the index, so an index that changes an
    owner of a view in the base is CE2412."""
    read_in_order(checker, (node.base, node.index),
                  lambda: f"{spelled(checker, node.base)}[...]",
                  late=lambda value: value is node.base)


def check_slice(checker: 'BorrowChecker', node: e.Slice) -> None:
    """A slice reads its array, then its bounds. The value is a view of the storage of the
    array (docs/design/slices.md): a `let` of it is a let-borrow of the root, and a
    position that takes it over is refused (CE2411). The view is made after the bounds, so
    a bound that changes an owner of a view in the base is CE2412."""
    read_in_order(checker, (node.base, node.start) if node.end is None
                  else (node.base, node.start, node.end),
                  lambda: f"{spelled(checker, node.base)}[...]",
                  late=lambda value: value is node.base)


def check_struct_init(checker: 'BorrowChecker', node: e.StructInit) -> None:
    """A construction reads each field, then consumes each by POSITION, in the order that
    the source writes the fields (ruling R1), as a call does with its arguments. A `nom`
    field of a local that the body owns is a take, so two takes of one local in one
    construction are one take (docs/design/ir.md 8.9, `Take`)."""
    _take_args(checker, [node.fields[position] for position in node.written_order])


def check_tuple_init(checker: 'BorrowChecker', node: e.TupleInit) -> None:
    """A tuple consumes each part by POSITION."""
    for part in node.parts:
        _take_by_position(checker, part)


def check_enum_init(checker: 'BorrowChecker', node: e.EnumInit) -> None:
    """A construction consumes each payload by POSITION, marked or not (#134), after it
    reads them all."""
    _take_args(checker, node.payload)


def _take_by_position(checker: 'BorrowChecker', value: e.ShirExpr) -> None:
    arms.check(checker, value)
    consume(checker, value)


def _take_args(checker: 'BorrowChecker', args: Sequence[e.Arg]) -> None:
    """The fields or the payloads that a construction takes by position: each is read
    first, then each is consumed, and a `nom` one is a take. A `peek` or `poke` one
    (`Box(peek x)`, whose type argument is a reference type) borrows its place and takes
    nothing."""
    owned = []
    for arg in args:
        mode = None if arg.marker is None else BY_ADDRESS.get(arg.marker)
        if mode is not None:
            borrow_place(checker, arg.value, mode, arg.marker_loc or arg.value.loc)
        else:
            arms.check(checker, arg.value)
            owned.append(arg)
    taken: StatementTakes = {}
    for arg in owned:
        consume_once(checker, arg.value, arg.marker is Convention.OWNED, taken)


def check_take(checker: 'BorrowChecker', node: e.Take) -> None:
    """`nom s.out`: its place is read. The position that takes it decides whether it is a
    take (`consume.py`)."""
    arms.check(checker, node.place)


def check_try(checker: 'BorrowChecker', node: e.Try) -> None:
    """`r??` is a consuming position of its own: an owned wrapper is spent here (#548), and
    a use of `r` after it is CE2405. Its error path returns, so it is an exit of each block
    (`flow.record_exit`). Its operand is the one position of a read-through `or_err`."""
    checker.try_operands.add(node.inner.shir_id)
    arms.check(checker, node.inner)
    if is_lent_name(checker, node.inner):
        # The `let` owns the iterator in its `Result`, so the `??` spends it.
        consume_named(checker, node.inner, Provenance.OWNED, node.loc)
    elif lent_owners(checker, node.inner) is not None:
        # The answer of a `peek` return that holds an iterator owns its value: the `??` takes it.
        decide(checker, node.inner, Provenance.FRESH, TypeClass.MOVE)
    else:
        unwrap_place(checker, node)
    record_exit(checker)


def check_borrow(checker: 'BorrowChecker', node: e.Borrow) -> None:
    """`peek x` or `poke x` in a position that is no call argument: a hole of an
    interpolated string reads the value through the borrow."""
    borrow_place(checker, node.place, node.mode, node.loc)
