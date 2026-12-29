"""The statement arms of the borrow pass over SHIR (docs/design/ir.md 7.5, 7.9).

`check_block` checks the statements of one block in the written order, each through the
table of the pass (`arms.ARMS`), and releases the `let`-borrows that the block opened. The
borrows of a statement end with the statement (`clear_borrows`).

An `Assign` of a local is a `let` (`is_init`) or a rebind. A `let` BINDS: it declares the
local, then takes its value by the decision of a consuming use (`bind`). A rebind
RE-INITIALIZES the local: it is refused through a view of another value's storage
(`reject_readonly_write`), it takes its value as a consuming use, and every fact about the
old value goes. A write of a field or of an element changes its root in place: it is
refused through a read-only view of the root, and it takes its value as a consuming use.
A destructure takes its value as a consuming use, declares its binders, and rebinds its
places from left to right. A `return` hands its value to the caller, a consuming use; the
`return` of a `peek` return hands a view (`borrowed_returns.py`). An expression statement
reads its value, and `x.destroy()` destroys the local `x`.

An `if` checks each block from the state before it, and the paths that reach the code
after it join. A `match` reads its scrutinee (`match nom r:` takes it), each arm declares
its bare binders, and its arms join as the blocks of an `if` do. A `while` loop checks its
condition and then its body in each of two rounds (`check_loop_body`): the paths of a
`continue` and of the end of the body go round the back edge, and the paths of a `break`
leave the loop. A counted loop reads the bounds of its range once, and declares its binder
as a read-only view before its body. A direct walk has its own arm (`walks.py`). A loop over
an `IteratorValue` or a `Protocol` too. The end of a block that the path
reaches, a `return`, a `break` and a `continue` are exits of the blocks that they leave
(`flow.record_exit`), and a rebind is an exit of the old value of its local
(`flow.record_rebind`).
"""

from __future__ import annotations
from functools import partial
from typing import TYPE_CHECKING, Callable, Optional, Sequence

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span

from sushi_lang.semantics.ownership import Provenance, TypeClass
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import patterns as p
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.loop_kind import (
    CountedRange, Cursor, HashMapCursor, IteratorValue, Protocol)
from sushi_lang.semantics.shir.nodes import ShirBlock
from sushi_lang.semantics.shir.ownership_check import views_a_taken_iterator
from sushi_lang.semantics.shir.paths import reached_statements, terminates
from sushi_lang.semantics.shir.tuple_scrutinee import (
    Part, in_place_parts, leaf_items, leaves, whole_binders, written_leaves)
from sushi_lang.semantics.shir.walk import walk
from sushi_lang.semantics.typesys import ReferenceType

from . import arms, frame_storage
from .bindings import (
    bare_binders, binder_parts, declare_bare_binders, reference_binders, release_binding_borrow)
from .pattern_takes import (
    declare_taken_binders, hold_lent_payload, owns_scrutinee, reject_partial_take,
    reject_take_from_a_borrow, taken_binders)
from .borrowed_returns import (
    borrowed_call, call_owners, check_borrowed_return, reject_view_of_temporary)
from .borrows import clear_borrows
from .calls import read_in_order
from .consume import (
    bind, binds_a_bare_literal_string, consume, consume_named, decide, held_places,
    owners_of_root, reject_part_of_temporary, settle_function_value, settle_rebound_function_value,
    source_provenance, value_owners)
from .diagnostics import emit_consume_of_borrow, emit_owned_store, spelled
from .expressions import reject_a_use_after_the_change
from .flow import (
    FlowFacts,
    LoopFrame,
    record_exit,
    record_rebind,
    reinitialize,
    restore_flow,
    snapshot_flow,
)
from .iterators import adds_owned_storage, can_be_lent, is_lent_name, lent_owners
from .reads import borrow_owner, changes_what_it_reads, owner_walk, read_type, view_receiver
from .references import check_let_reference, declare_reference_binders
from .regions import note_part_view, note_view
from .kinds import BindingKind, row_of
from .state import BorrowState, ChangeCause, HeldPlace, Place, is_poke_reference, record_owners
from .takes import reject_marked_local
from .var_calls import change_by_a_drop, change_by_the_end_of_blocks
from .walks import check_direct_walk, check_value_walk
from .writes import check_owner_not_borrowed, reject_readonly_write

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker
    from .state import Owner


def check_block(checker: 'BorrowChecker', block: ShirBlock,
                declared: Sequence[LocalId] = (),
                frozen: Sequence[tuple[Owner, Owner]] = ()) -> None:
    """Check a block, releasing the `let`-borrows it opened on the way out. `declared` are
    the locals of the block that come before its statements: the `nom` binders of an arm.
    `frozen` are the owners that the binders of an arm froze, which the end of the arm
    releases.

    The walk reads each statement that a path reaches (`reached_statements`).
    """
    if checker.body is None:
        er.raise_internal_error("CE0000", span=block.loc,
                                detail="the borrow pass walks a block of no body")
    checker._scope_binding_borrows.append(list(frozen))
    checker.block_locals.append(list(declared))
    checker.statement_at.append((block, 0))
    try:
        for index, statement in reached_statements(block, checker.body, checker.typeck):
            checker.statement_at[-1] = (block, index)
            errors = checker.err.errors
            arms.check(checker, statement)
            reject_marked_local(checker, statement, errors)
        if not terminates(block, leaves_round=True, calls=checker.typeck):
            record_exit(checker, len(checker.block_locals) - 1)
            change_by_the_end_of_blocks(checker, len(checker.block_locals) - 1,
                                        block.statements[-1].loc if block.statements
                                        else block.loc)
    finally:
        checker.block_locals.pop()
        checker.statement_at.pop()
        for owner, binding in checker._scope_binding_borrows.pop():
            release_binding_borrow(checker.borrow_state.get(owner), binding)


def check_assign(checker: 'BorrowChecker', node: s.Assign) -> None:
    if isinstance(node.target, (e.Field, e.Index)):
        _check_place_write(checker, node, node.target)
    elif isinstance(node.target, e.StorageRef):
        _check_storage_rebind(checker, node)
    elif not isinstance(node.target, e.LocalRef):
        arms.unhandled(checker, node)
    elif node.is_init:
        _check_let(checker, node, node.target.local)
    else:
        _check_rebind(checker, node, node.target.local)
    clear_borrows(checker)


def _check_let(checker: 'BorrowChecker', node: s.Assign, local: LocalId) -> None:
    """`let T x = v`: declare the local, then give it the provenance of its value. A
    reference `let` points into its place (`references.py`)."""
    shir_local = checker.locals.get(local)
    if shir_local is not None and isinstance(shir_local.declared, ReferenceType):
        check_let_reference(checker, node, local)
        return
    ty = checker.local_type(local)
    state = BorrowState(name=checker.name_of(local), local=local, var_type=ty,
                        declared_at_span=node.loc,
                        # Option B: a string bound straight from a literal owns no heap,
                        # so consuming it transfers nothing and CE2405 must not fire on it.
                        owns_no_heap=binds_a_bare_literal_string(ty, node.value))
    checker.declare(state)
    arms.check(checker, node.value)
    bind(checker, node, state)
    frame_storage.note_value(checker, state, node.value)
    settle_function_value(checker, state, node.value)
    note_view(checker, node, state)
    # The local is in its scope from here: an exit in its value comes before it.
    checker.block_locals[-1].append(local)


def _check_rebind(checker: 'BorrowChecker', node: s.Assign, local: LocalId) -> None:
    """`x := v`: the local takes ownership of a new value."""
    # No "rebind while borrowed" check here, deliberately: this runs BEFORE the value
    # walk, and moving it after would reject `x := f(peek x)`. CE2401 lives at the
    # consuming use instead.
    offered = checker.err.errors
    smaller = takes_a_smaller_view(checker, local, node.value)
    if _reject_readonly_rebind(checker, node.target, node.loc, node.value, smaller=smaller):
        return
    errors = checker.err.errors
    if smaller:
        checker.borrow_state[local].named_change = None
    arms.check(checker, node.value)
    _reject_a_write_after_the_change(checker, node.target)
    # Replacing what the owner holds invalidates every binding reading out of it (#242).
    check_owner_not_borrowed(checker, local, node.loc, "assign", place=node.target)
    if smaller:
        decide(checker, node.value, Provenance.BORROWED, TypeClass.MOVE)
        checker.borrow_state[local].places += held_places(checker, node.value)
    else:
        consume(checker, node.value)
        _reject_owned_store(checker, node.target, node.loc, node.value, offered)
    _drop_the_old_value(checker, node, local)
    _reinitialize(checker, local)
    state = checker.borrow_state.get(local)
    if state is not None:
        settle_rebound_function_value(checker, state, node.value)
        if not isinstance(state.var_type, ReferenceType):
            frame_storage.note_value(checker, state, node.value)
    if smaller and checker.err.errors == errors:
        _keep_the_change_of_the_value(checker, node, local)


def _reject_owned_store(checker: 'BorrowChecker', target: e.LocalRef, span: Optional[Span],
                        value: e.ShirExpr, offered: int) -> None:
    """CE2426 for a store of an iterator that can own storage in a name that can view a lent
    one: a parameter, or a view of a lent `let` (iteration.md ruling 10). `offered` is the
    count of errors before the statement: one that has an error gets no second one."""
    state = checker.borrow_state.get(target.local)
    if (state is not None and checker.err.errors == offered
            and can_be_lent(checker, target.local)
            and adds_owned_storage(checker, state.var_type, value)):
        emit_owned_store(checker, target.local, span, value)


def _keep_the_change_of_the_value(checker: 'BorrowChecker', node: s.Assign,
                                  local: LocalId) -> None:
    """A change that the new value of a view makes to an owner that it names is a change
    while the view borrows: the region of the view has one owner set, from its `let` to its
    last use (rule S9). So it ends the view again after the rebind, and the next use of the
    view is CE2412 (#1616). A write through a live reference, and a call that writes a `var`
    in its body, do not name the owner: the view takes its new value after them."""
    state = checker.borrow_state[local]
    change = state.named_change
    if change is not None and not state.change_is_reported:
        state.invalidated_at = change.span
        state.invalidated_by = ChangeCause(change.owner, change.what, node.target.loc)


def _drop_the_old_value(checker: 'BorrowChecker', node: s.Assign, local: LocalId) -> None:
    """A rebind drops the old value of a local that still holds one of its own."""
    state = checker.borrow_state.get(local)
    if state is None or state.is_moved_on_every_path or state.holds_caller_value_on_every_path:
        return
    change_by_a_drop(checker, state.var_type, node.loc, f"assign to '{state.name}'")


def _check_storage_rebind(checker: 'BorrowChecker', node: s.Assign) -> None:
    """`v := x` of a `var`: storage with an address of its own, so the rebind is legal in
    every body, and the value is a consuming use. The rebind drops the old value of a
    `var` that owns, so it changes each `let`-borrow out of it (CE2412 at a later use)."""
    arms.check(checker, node.value)
    check_owner_not_borrowed(checker, checker.answers().global_of(node.target.shir_id),
                             node.loc, "assign", place=node.target)
    consume(checker, node.value)
    change_by_a_drop(checker, read_type(checker, node.target), node.loc, "assign")


def takes_a_smaller_view(checker: 'BorrowChecker', local: LocalId,
                         value: e.ShirExpr) -> bool:
    """Whether the rebind of the view local `local` takes a view of a part of its owners
    (docs/design/slices.md, rule S9): the local is a `let`-borrow that is no lent iterator
    and no reference, the value is a slice, a view of a receiver (`answers_view`) or the
    answer of a call with a `peek` return that views no temporary, and the owners of the
    value, without the local itself, are owners of the local. Its owner set does not
    change. A call that the view reads through and that writes an operand first
    (`m.get_or_insert(k, v)`, `f(poke s)`) answers no part of what the local views."""
    state = checker.borrow_state.get(local)
    if (state is None or not row_of(state).views_owner_storage
            or row_of(state).owns_value_and_borrows
            or isinstance(state.var_type, ReferenceType)):
        return False
    call = borrowed_call(checker, value)
    if call is None and not isinstance(value, e.Slice) and view_receiver(checker, value) is None:
        return False
    if changes_what_it_reads(checker, value):
        return False
    if call is not None and not _answers_a_part(checker, value, call):
        return False
    owners = set(value_owners(checker, value))
    return bool(owners) and owners - {local} <= {*state.borrows_from, *state.temporaries}


def _answers_a_part(checker: 'BorrowChecker', value: e.ShirExpr, call: e.Call) -> bool:
    """Whether `value`, which ends at the borrowed call `call`, is a view that a rebind can
    take: only slices and view calls stand over the call, no source of it is a temporary, and
    it takes no iterator with `nom`: SLIR sees no read of the local in a taken iterator."""
    return (not views_a_taken_iterator(call, checker.answers())
            and all(isinstance(step, e.Slice) or view_receiver(checker, step) is not None
                    for step in owner_walk(checker, value).path)
            and call_owners(checker, call)[1] is None)


def _reject_readonly_rebind(checker: 'BorrowChecker', target: e.LocalRef,
                            span: Optional[Span], value: Optional[e.ShirExpr],
                            *, smaller: bool = False) -> bool:
    """The gates of a rebind of a local, before its value. `value` is None for a place of a
    destructure, which takes an element and never a literal. True when the rebind of a lent
    iterator is refused: that is the one fault, and the pass does not judge its value.
    `smaller` is a rebind of a view local to a view of a part of its owners: it is legal,
    and the write of the local is a use of it."""
    state = checker.borrow_state.get(target.local)
    if state is None:
        return False
    if smaller:
        reject_a_use_after_the_change(checker, target.local, target.loc)
        return False
    # THE gate, in the rebind position: a name that is a view of another value's storage
    # cannot be rebound, a name with storage of its own can. A `poke` reference is the
    # middle case and stays legal -- the store goes through the pointer, which is what
    # the mode is for.
    refused = reject_readonly_write(checker, target.local, span, "rebind the name",
                                    rebind=True)
    if refused and row_of(state).owns_value_and_borrows:
        return True
    # The store goes through the pointer, so it is a USE of the reference: after a change
    # of its owner it writes into storage the owner no longer holds.
    if not refused and isinstance(state.var_type, ReferenceType):
        reject_a_use_after_the_change(checker, target.local, target.loc)
    # Option B: RE-DERIVE, never inherit. A rebind can only CLEAR this flag, never set it
    # on a value that owns heap.
    state.owns_no_heap = binds_a_bare_literal_string(state.var_type, value)
    return False


def _reinitialize(checker: 'BorrowChecker', local: LocalId) -> None:
    """The rebind drops the old value, so it is an exit of that value: one moved on some
    paths only needs the drop flag (`flow.record_rebind`). A rebind RE-INITIALIZES, so a
    previous move no longer holds. The value was checked before, so `s := "{s}-x"` still
    reports the moved `s`."""
    record_rebind(checker, local)
    state = checker.borrow_state.get(local)
    if state is not None:
        reinitialize(state)


def _check_place_write(checker: 'BorrowChecker', node: s.Assign,
                       target: e.Field | e.Index) -> None:
    """`p.x := v` and `a[i] := v`: a write of a field or of an element changes its root in
    place, and takes the value as a consuming use. The value is evaluated before the place."""
    _reject_readonly_place_write(checker, target, node.loc)
    arms.check(checker, node.value)
    _read_written_place(checker, target)
    # Replacing what the owner holds invalidates every binding reading out of it (#242).
    check_owner_not_borrowed(checker, borrow_owner(checker, target), node.loc, "assign",
                             place=target)
    consume(checker, node.value)
    change_by_a_drop(checker, read_type(checker, target), node.loc, "assign")


def _reject_readonly_place_write(checker: 'BorrowChecker', target: e.Field | e.Index,
                                 span: Optional[Span]) -> None:
    """The gate of a write of a field or of an element. A write is allowed
    unless its root is a read-only view, where the store cannot reach what it writes, a
    temporary (CE2429), or a slice (CE2426)."""
    if isinstance(target, e.Field):
        what = "assign to a field"
    else:
        what = "assign to an array element"
    reject_readonly_write(checker, borrow_owner(checker, target), span, what, receiver=target.base)


def _read_written_place(checker: 'BorrowChecker', target: e.Field | e.Index) -> None:
    """The read of the place of a write, with its indexes, before the store."""
    arms.check(checker, target)
    _reject_a_write_after_the_change(checker, target)


def _reject_a_write_after_the_change(checker: 'BorrowChecker', target: e.ShirExpr) -> None:
    """CE2412 for a store through a `poke` reference when a part of the assignment changed
    the owner of the reference: the store comes after the value and after each index."""
    owner = borrow_owner(checker, target)
    if is_poke_reference(checker.borrow_state.get(owner)):
        reject_a_use_after_the_change(checker, owner, target.loc)


def check_destructure(checker: 'BorrowChecker', node: s.Destructure) -> None:
    """`let (a, b) = v` and `(a, b) := v` (docs/design/ir.md 7.5, 7.9).

    The value is checked first, and it is a consuming use. A value of plain elements is a
    copy. A value that owns is OWNED or BORROWED, by its provenance: an owned value (a new
    value, or a local that the body owns) is taken whole, and each binder owns its element.
    A borrowed value in the `let` form makes each binder a borrowed view of its element,
    which freezes the owners of the value while it lives; a binder of an owning element has
    a borrow region. A `let` declares each binder as a local of its own, at any nesting
    level. A rebind form then rebinds each place from left to right, through the gates of
    a rebind of a local or of a write of a field, at the span of the place; from a borrowed
    value, each place of an owning element is the consuming use of a borrow (CE2411). A
    `let` of the parts of a temporary string is CE2437 (`reject_part_of_temporary`), and of
    the answer of a borrowed return over a temporary CE2444 (`reject_view_of_temporary`).
    """
    offered = checker.err.errors
    arms.check(checker, node.value)
    targets = _targets(node.targets)
    owns = checker.types.type_class(read_type(checker, node.value)) is TypeClass.MOVE
    borrowed = owns and source_provenance(checker, node.value) is Provenance.BORROWED
    if (borrowed and not any(isinstance(target, s.Place) for _path, target in targets)
            and (reject_part_of_temporary(checker, node.value)
                 or reject_view_of_temporary(checker, node.value))):
        for _path, target in targets:
            if not isinstance(target, s.Place):
                _declare_binder(checker, target, node, None)
        clear_borrows(checker)
        return
    if borrowed:
        decide(checker, node.value, Provenance.BORROWED, TypeClass.MOVE)
    else:
        consume(checker, node.value)
    for path, target in targets:
        if isinstance(target, s.Place):
            _rebind_place(checker, target.target)
            if borrowed:
                _reject_take_of_a_part(checker, node, path, target.target)
            if isinstance(target.target, e.LocalRef):
                _reject_owned_store(checker, target.target, target.target.loc,
                                    _written_part(node.value, path), offered)
    owners = view_owners_of_value(checker, node.value) if borrowed else None
    places = held_places(checker, node.value) if borrowed else ()
    for path, target in targets:
        if not isinstance(target, s.Place):
            part = Place(tuple(map(str, path)), exact=True)
            _declare_binder(checker, target, node, owners,
                            [HeldPlace(held.owner, held.place.then(part)) for held in places])
    if not borrowed and _holds_a_discard(node.targets):
        change_by_a_drop(checker, read_type(checker, node.value), node.loc,
                         "drop the part that `_` stands for")
    clear_borrows(checker)


def _written_part(value: e.ShirExpr, path: tuple[int, ...]) -> e.ShirExpr:
    """The part of a tuple literal at `path`, or the deepest value that holds it."""
    for index in path:
        if not isinstance(value, e.TupleInit):
            break
        value = value.parts[index]
    return value


def _holds_a_discard(targets: Sequence[s.DestructureTarget]) -> bool:
    return any(isinstance(target, s.Discard)
               or isinstance(target, s.Nested) and _holds_a_discard(target.targets)
               for target in targets)


def _targets(targets: Sequence[s.DestructureTarget], prefix: tuple[int, ...] = ()
             ) -> list[tuple[tuple[int, ...], LocalId | s.Place]]:
    """The binders and the places of a destructure, from left to right, at any nesting
    level, each with its path. A `_` binds nothing."""
    found: list[tuple[tuple[int, ...], LocalId | s.Place]] = []
    for index, target in enumerate(targets):
        if isinstance(target, s.Nested):
            found.extend(_targets(target.targets, (*prefix, index)))
        elif not isinstance(target, s.Discard):
            found.append(((*prefix, index), target))
    return found


def view_owners_of_value(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple:
    """The owners that each binder of a borrowed value freezes."""
    return value_owners(checker, value)


def _reject_take_of_a_part(checker: 'BorrowChecker', node: s.Destructure,
                           path: tuple[int, ...], place: e.ShirExpr) -> None:
    """CE2411 at a place of a rebind form that takes an owning element of a borrowed value:
    the element is named as the value and its path (`p.0`), as for `a := p.0`."""
    element = checker.answers().element_type_of(node.shir_id, path)
    if checker.types.type_class(element) is not TypeClass.MOVE:
        return
    name = ".".join([spelled(checker, node.value), *map(str, path)])
    emit_consume_of_borrow(checker, name, place.loc,
                           BorrowState(name=name, var_type=element, bound_at_span=node.loc))


def declare_binders(checker: 'BorrowChecker', node: s.Destructure) -> None:
    """Declare each binder of a destructure that has a type, and walk nothing: the
    destructure is unknown in a body with an error of typecheck (docs/design/ir.md 7.9)."""
    for _path, target in _targets(node.targets):
        if not isinstance(target, s.Place) and checker.local_type(target) is not None:
            _declare_binder(checker, target, node, None)


def _declare_binder(checker: 'BorrowChecker', local: LocalId, node: s.Destructure,
                    owners: Optional[tuple], places: Sequence[HeldPlace] = ()) -> None:
    """A binder of a destructure: a local of its own, or with `owners` a borrowed view of
    its element, which freezes those owners; a view of an owning element has a borrow
    region from the destructure on."""
    shir_local = checker.locals.get(local)
    ty = checker.local_type(local)
    state = BorrowState(name=checker.name_of(local), local=local, var_type=ty,
                        declared_at_span=shir_local.loc if shir_local else None)
    checker.declare(state)
    checker.block_locals[-1].append(local)
    if owners is None:
        return
    state.kind = BindingKind.LET_VIEW
    state.bound_at_span = node.loc
    record_owners(checker.borrow_state, state, owners, node.loc,
                  checker._scope_binding_borrows[-1], places)
    if checker.types.type_class(ty) is TypeClass.MOVE:
        note_part_view(checker, state)


def _rebind_place(checker: 'BorrowChecker', place: e.ShirExpr) -> None:
    """A place of a rebind form takes its element: a local is rebound, and a field and an
    element are written. A place of no other kind is an internal error of typecheck
    first."""
    if isinstance(place, (e.Field, e.Index)):
        _reject_readonly_place_write(checker, place, place.loc)
        _read_written_place(checker, place)
        check_owner_not_borrowed(checker, borrow_owner(checker, place), place.loc, "assign",
                                 place=place)
        return
    if isinstance(place, e.StorageRef):
        return
    if not isinstance(place, e.LocalRef):
        arms.unhandled(checker, place)
    _reject_readonly_rebind(checker, place, place.loc, None)
    check_owner_not_borrowed(checker, place.local, place.loc, "assign", place=place)
    _reinitialize(checker, place.local)


def check_return(checker: 'BorrowChecker', node: s.Return) -> None:
    """A `return` hands its value to the caller: a consuming use. A `peek` body hands a
    VIEW to the caller, and the value must be a borrow of a source (`borrowed_returns.py`)."""
    if checker.borrowed_return is not None:
        check_borrowed_return(checker, node.value)
    else:
        arms.check(checker, node.value)
        consume(checker, node.value)
    clear_borrows(checker)
    record_exit(checker)


def check_expr_stmt(checker: 'BorrowChecker', node: s.ExprStmt) -> None:
    """A value that the statement reads and drops. `x.destroy()` releases what the local
    `x` holds, so every later use of `x` is CE2406."""
    arms.check(checker, node.value)
    value = node.value
    if (isinstance(value, e.Call) and isinstance(value.target, e.Dotted)
            and value.target.name == "destroy" and isinstance(value.target.recv, e.LocalRef)):
        state = checker.borrow_state.get(value.target.recv.local)
        if state is not None:
            state.is_destroyed = True
    clear_borrows(checker)


def check_assert(checker: 'BorrowChecker', node: s.Assert) -> None:
    """The condition is read at the entry. The message is read only on the failing path, so
    the path that holds skips it and the two paths join."""
    arms.check(checker, node.cond)
    clear_borrows(checker)
    if node.message is None:
        return
    entry = snapshot_flow(checker)
    arms.check(checker, node.message)
    clear_borrows(checker)
    restore_flow(checker, FlowFacts.join([entry, snapshot_flow(checker)]))


def join_exclusive_paths(
        checker: 'BorrowChecker', blocks: Sequence[ShirBlock | None],
        enter: Optional[Callable[[int], tuple[Sequence[LocalId],
                                              Sequence[tuple[Owner, Owner]]]]] = None,
) -> None:
    """Check exclusive blocks, each from the state before them; the paths that reach the
    code after them JOIN. `None` is a path that skips every block. `enter` runs at the
    start of each path, with the index of its block: an arm of a match declares its
    binders there, and answers the binders that are locals of its block and the owners
    that its binders froze.

    A local is moved after the join when it is moved on ANY path, and moved on every path
    when it is moved on each one. Only the paths that reach the code after the blocks
    contribute: a block that ends in a `return`, a `break` or a `continue` leaves by its
    own exit, so its move reaches no other block and no statement below (#287).
    """
    entry = snapshot_flow(checker)
    paths: list[FlowFacts] = []
    for index, block in enumerate(blocks):
        restore_flow(checker, entry)
        if block is None:
            paths.append(entry)
            continue
        declared, frozen = enter(index) if enter is not None else ((), ())
        check_block(checker, block, declared, frozen)
        if not terminates(block, leaves_round=True, calls=checker.typeck):
            paths.append(snapshot_flow(checker))
    restore_flow(checker, FlowFacts.join(paths))


def check_if(checker: 'BorrowChecker', node: s.If) -> None:
    """The two blocks are exclusive paths. With no `else`, the path that skips the `then`
    block is a path too. An `elif` is an `if` in the `else` block."""
    arms.check(checker, node.cond)
    clear_borrows(checker)
    join_exclusive_paths(checker, (node.then, node.otherwise))


def check_match(checker: 'BorrowChecker', node: s.Match) -> None:
    """A match reads its scrutinee, and `match nom r:` takes it over, a consuming use. The
    arms are exclusive paths, and they join as the blocks of an `if` do. The arms cover
    each value (the typecheck pass), so no path skips them. Each arm declares its binders
    before its body: the bare binders, the `peek` and `poke` binders (`references.py`), and
    the `nom` binders, which take their payload out of a scrutinee that the match owns
    (`pattern_takes.py`). The owners that the binders of an arm freeze are released at the
    end of the arm. A tuple literal as the scrutinee builds no tuple, at each depth, and
    each leaf is a root of its own (`in_place_parts`). A binder of a whole nested literal
    is CE2445 of the typecheck pass, so this pass never reads such a match."""
    binders = [bare_binders(arm.pattern) for arm in node.arms]
    if any(found is None for found in binders) or whole_binders(node):
        arms.unhandled(checker, node)
    references = [reference_binders(arm.pattern) for arm in node.arms]
    roots = in_place_parts(node)
    _read_the_roots(checker, node, leaves(roots) or [node.scrutinee])
    owners: dict[LocalId, tuple] = {}
    places: dict[LocalId, tuple[HeldPlace, ...]] = {}
    for arm in node.arms:
        for local, root, part in _binder_roots(node, arm.pattern, roots):
            owners[local] = tuple(dict.fromkeys(
                (*owners.get(local, ()), *_view_owners_of(checker, node, root))))
            places[local] = (*places.get(local, ()), *(
                HeldPlace(held.owner, held.place.then(part))
                for held in held_places(checker, root)))
    clear_borrows(checker)

    def enter(index: int) -> tuple[Sequence[LocalId], Sequence[tuple[Owner, Owner]]]:
        arm = node.arms[index]
        for root, item in _positions(node, arm.pattern, roots):
            reject_partial_take(checker, item, read_type(checker, root))
            if not owns_scrutinee(checker, node, root):
                for local in taken_binders(item):
                    reject_take_from_a_borrow(checker, local, root)
        frame: list[tuple[Owner, Owner]] = []
        declare_bare_binders(checker, binders[index] or (), owners, arm.body, frame, places)
        _note_lent_roots(checker, node, arm.pattern, roots)
        roots_of, parts = _roots_by_binder(node, arm.pattern, roots)
        declare_reference_binders(checker, node, references[index], roots_of, arm.body, frame,
                                  parts)
        taken = declare_taken_binders(checker, taken_binders(arm.pattern))
        for local, root, _part in _binder_roots(node, arm.pattern, roots):
            frame_storage.note_binder(checker, local, root)
        for root, item in _positions(node, arm.pattern, roots):
            for local in taken_binders(item):
                frame_storage.note_binder(checker, local, root)
            lent = _lent_in_match(checker, node, root)
            if lent is not None and owns_scrutinee(checker, node, root):
                hold_lent_payload(checker, taken_binders(item), root, lent, frame)
        return taken, frame
    join_exclusive_paths(checker, [arm.body for arm in node.arms], enter=enter)
    if node.consumes:
        change_by_a_drop(checker, read_type(checker, node.scrutinee), node.loc,
                         "end the `match` that takes the value")


def _read_the_roots(checker: 'BorrowChecker', node: s.Match,
                    roots: Sequence[e.ShirExpr]) -> None:
    """Read each root of a scrutinee in the written order. `match nom r:` takes each one at
    its position. Any other match reads each leaf after the last one ran (`read_in_order`),
    a plain part of the answer of a call with a `peek` return too. A plain leaf that a `poke`
    binder writes stays where it is (`written_leaves`)."""
    if not node.consumes:
        read_in_order(checker, roots, lambda: "match (...)", written=written_leaves(node))
        return
    for root in roots:
        arms.check(checker, root)
        if is_lent_name(checker, root):
            # The `let` owns the iterator in its `Result`, so the match takes it.
            consume_named(checker, root, Provenance.OWNED, root.loc)
        else:
            consume(checker, root)


def _positions(node: s.Match, pattern: p.ShirPattern, roots: tuple[Part, ...]
               ) -> list[tuple[e.ShirExpr, p.ShirPattern | p.PatBinding]]:
    """Each scrutinee that an arm reads, with the item of the pattern at it: the scrutinee
    and the whole pattern, or each leaf of an in-place tuple literal with the item at its
    path (the alternatives of `|` give each leaf the alternatives of its own path). A
    pattern with no variant and no tuple takes nothing, and has no position."""
    alternatives = pattern.alternatives if isinstance(pattern, p.Or) else [pattern]
    if not any(isinstance(alt, (p.Variant, p.Tuple)) for alt in alternatives):
        return []
    if not roots:
        return [(node.scrutinee, pattern)]
    positions: list[tuple[e.ShirExpr, p.ShirPattern | p.PatBinding]] = []
    for root, found in leaf_items(roots, pattern):
        items = [item for item, _holder in found]
        if len(items) == 1:
            positions.append((root, items[0]))
        elif items:
            positions.append((root, p.Or(pattern.shir_id, pattern.loc, items)))
    return positions


def _binder_roots(node: s.Match, pattern: p.ShirPattern, roots: tuple[Part, ...]
                  ) -> list[tuple[LocalId, e.ShirExpr, Place]]:
    """Each binder of an arm with a root that it views and its place under that root, once
    for each alternative of `|`: the leaf of an in-place tuple literal that holds it, else
    the scrutinee. A `nom` binder views nothing."""
    read = {local for local, _at in bare_binders(pattern, node.loc) or ()}
    read |= {local for local, _mode, _at in reference_binders(pattern)}
    found = ([(root, item) for root, items in leaf_items(roots, pattern)
              for item, _holder in items] if roots else [(node.scrutinee, pattern)])
    return [(local, root, part) for root, item in found
            for local, part in binder_parts(item) if local in read]


def roots_of_binder(node: s.Match, pattern: p.ShirPattern, local: LocalId
                    ) -> tuple[e.ShirExpr, ...]:
    """Each root of the match `node` that the binder `local` of an arm views."""
    return tuple(root for binder, root, _part
                 in _binder_roots(node, pattern, in_place_parts(node)) if binder == local)


def _note_lent_roots(checker: 'BorrowChecker', node: s.Match, pattern: p.ShirPattern,
                     roots: tuple[Part, ...]) -> None:
    """A binder into a lent iterator that the match holds (`match view(peek s):`,
    `match (xs.iter(), 1):`, `match nom r:`) borrows the owners of that iterator, and so does
    its clone."""
    for local, root, _part in _binder_roots(node, pattern, roots):
        state = checker.borrow_state.get(local)
        if (state is not None and (node.consumes or not isinstance(root, e.LocalRef))
                and _lent_in_match(checker, node, root) is not None):
            state.kind = BindingKind.LENT_BINDER


def _lent_in_match(checker: 'BorrowChecker', node: s.Match,
                   root: e.ShirExpr) -> Optional[tuple[Owner, ...]]:
    """The owners of the lent iterator in `root`, or None with no such iterator. A `match nom`
    takes it from a `let` only, and refuses any other one (CE2411)."""
    return (None if node.consumes and not is_lent_name(checker, root)
            else lent_owners(checker, root))


def _roots_by_binder(node: s.Match, pattern: p.ShirPattern, roots: tuple[Part, ...]
                     ) -> tuple[dict[LocalId, tuple[e.ShirExpr, ...]],
                                dict[tuple[LocalId, int], tuple[Place, ...]]]:
    """Each binder of an arm with every root that it views (`_binder_roots`), and its places
    under each root, by the identity of the root."""
    found: dict[LocalId, tuple[e.ShirExpr, ...]] = {}
    parts: dict[tuple[LocalId, int], tuple[Place, ...]] = {}
    for local, root, part in _binder_roots(node, pattern, roots):
        if (local, id(root)) not in parts:
            found[local] = (*found.get(local, ()), root)
        parts[local, id(root)] = (*parts.get((local, id(root)), ()), part)
    return found, parts


def _view_owners_of(checker: 'BorrowChecker', node: s.Match, root: e.ShirExpr) -> tuple:
    """The owners that a binder freezes: when the match takes its root, only those of a lent
    iterator in it."""
    if node.consumes:
        return _lent_in_match(checker, node, root) or ()
    return owners_of_root(checker, root)


def check_loop(checker: 'BorrowChecker', node: s.Loop) -> None:
    """`while (cond)`: the condition is the first step of each round of the fixed point,
    because it runs before the body on every iteration (#1271). A move in it comes round
    the back edge as a move in the body does, and a change of the owner of a view that it
    reads is CE2412 at the condition. A counted loop reads the bounds of its range once, at
    the entry, and its binder is a read-only view, as a bare binder of a match is. A direct
    walk has its own arm (`walks.py`), and so does a walk of a value: an `IteratorValue` or
    a `Protocol`."""
    source = node.source
    kind = checker.answers().loop_kind_of(node.shir_id)
    if isinstance(source, s.Cond):
        check_loop_body(checker, node.body, head=partial(_check_condition, checker, source.cond))
        return
    if isinstance(kind, (Cursor, HashMapCursor)):
        check_direct_walk(checker, node, source)
        return
    elif isinstance(kind, (IteratorValue, Protocol)):
        check_value_walk(checker, node, source)
        return
    elif isinstance(kind, CountedRange) and isinstance(source.iterable, e.Range):
        arms.check(checker, source.iterable.start)
        arms.check(checker, source.iterable.end)
        if not isinstance(source.binder, s.Discard):
            binder = checker.locals.get(source.binder)
            at = node.loc if binder is None or binder.loc is None else binder.loc
            declare_bare_binders(checker, [(source.binder, at)])
    else:
        arms.unhandled(checker, node)
    clear_borrows(checker)
    check_loop_body(checker, node.body)


def _check_condition(checker: 'BorrowChecker', cond: e.ShirExpr) -> None:
    """The condition of a `while` loop, at the start of one round."""
    arms.check(checker, cond)
    clear_borrows(checker)


def check_expand(checker: 'BorrowChecker', node: s.Expand) -> None:
    """An `expand` of a template check, one time for every length of the pack (ir.md 4.5).

    The body runs zero or more times, as the body of a loop does, so a move of an outer value
    in it is a move in a loop. It is no loop of its own: a `break` or a `continue` in it goes
    to the enclosing loop. The binder is one element of the value pack, a borrow of the value
    of the caller, because a value pack has no `nom` form."""
    binder = checker.locals[node.binder]
    checker.declare(BorrowState(name=binder.name, local=node.binder,
                                var_type=checker.local_type(node.binder),
                                declared_at_span=binder.loc or node.loc,
                                kind=BindingKind.BORROW_PARAM))
    check_loop_body(checker, node.body, per_round=frozenset({node.binder}), leaves_to_outer=True)


def read_views_again(checker: 'BorrowChecker', cond: e.ShirExpr) -> None:
    """The place of a walk in place, at the back edge: each local that it reads is a use
    again, so a view whose owner the body changed is CE2412, one time for each view."""
    seen: set[LocalId] = set()
    for _path, value in walk(cond, ""):
        if isinstance(value, e.LocalRef) and value.local not in seen:
            seen.add(value.local)
            reject_a_use_after_the_change(checker, value.local, value.loc)


def check_loop_body(checker: 'BorrowChecker', body: ShirBlock,
                    again: Optional[Callable[[], None]] = None,
                    *, per_round: frozenset[LocalId] = frozenset(),
                    walk: Optional[BorrowState] = None,
                    leaves_to_outer: bool = False,
                    head: Optional[Callable[[], None]] = None) -> None:
    """Check a loop body to a fixed point, so that the back edge is honoured.

    The discovery rounds find the facts that come round the back edge: they report no
    error, write no row and record no exit. One discovery round is enough for the facts
    that only grow. `owns_no_heap` only shrinks, and a binding that loses it at the back
    edge makes a move in the next round, so discovery runs again until `owns_no_heap`
    holds (#1479). The reporting round starts from the entry joined with the back edges,
    and reports. The code after the loop sees the fixed point
    (the condition is false) joined with each `break` path of the reporting round (#993).
    `head` is the condition of a `while` loop: it is the first step of each round, and the
    code after the loop sees the facts after it. `again` runs at the back edge of the reporting
    round.
    `per_round` holds the locals that each round makes again, so their facts do not go round
    the back edge. `walk` is the state of a direct walk (`walks.py`): when a move of its
    owner comes round the back edge, the walk reports it, one time. With `leaves_to_outer`
    (the body of an `expand`) a `break` and a `continue` belong to the enclosing loop.
    """
    outer = checker.loop_frames[-1] if leaves_to_outer and checker.loop_frames else None
    entry = snapshot_flow(checker)
    suppressed = checker.err.suppressed
    checker.err.suppressed = True
    checker.discovery_rounds += 1
    try:
        start = entry
        while True:
            restore_flow(checker, start)
            if head is not None:
                head()
            first_back, _first_breaks = _check_round(checker, body, per_round, leaves_to_outer)
            fixed_point = start if first_back is None else start | first_back
            if fixed_point.owns_no_heap == start.owns_no_heap:
                break
            start = fixed_point
    finally:
        checker.discovery_rounds -= 1
        checker.err.suppressed = suppressed
    restore_flow(checker, fixed_point)
    _leave_to_the_items(checker, walk, first_back, per_round)
    reported = _move_reported_by_walk(checker, walk, entry, first_back)
    if reported is not None and walk is not None:
        reported.move_reported_by = walk.local
    leaves = fixed_point
    if head is not None:
        head()
        leaves = snapshot_flow(checker)
    try:
        back, breaks = _check_round(checker, body, per_round, leaves_to_outer, outer)
    finally:
        if reported is not None:
            reported.move_reported_by = None
    if again is not None and back is not None:
        restore_flow(checker, back)
        again()
    restore_flow(checker, leaves if breaks is None else leaves | breaks)


def _leave_to_the_items(checker: 'BorrowChecker', walk: Optional[BorrowState],
                        first_back: FlowFacts | None, items: frozenset[LocalId]) -> None:
    """A change that does not reach the next round does not meet the walk again, so the walk
    covers no item for it: a use of the item after the change is CE2412 at that use. The
    container can be a view whose owner changed: the next round reads it, so the view then
    covers the items, and the change is one error."""
    if walk is None or (first_back is not None
                        and first_back.invalidation_of(walk.local) is not None):
        return
    view = (None if walk.views_storage_of is None
            else borrow_owner(checker, walk.views_storage_of))
    reaches = (view is not None and first_back is not None
               and first_back.invalidation_of(view) is not None)
    for local in items:
        checker.borrow_state[local].covered_by = view if reaches else None


def _move_reported_by_walk(checker: 'BorrowChecker', walk: Optional[BorrowState],
                           entry: FlowFacts, first_back: FlowFacts | None
                           ) -> Optional[BorrowState]:
    """The owner whose move came round the back edge and changed under `walk`, or None."""
    if walk is None or first_back is None:
        return None
    change = first_back.invalidation_of(walk.local)
    if change is None:
        return None
    _span, (owner, *_cause) = change
    if owner not in first_back.moved or owner in entry.moved:
        return None
    return checker.borrow_state.get(owner)


def _check_round(checker: 'BorrowChecker', body: ShirBlock,
                 per_round: frozenset[LocalId] = frozenset(),
                 leaves_to_outer: bool = False, outer: Optional[LoopFrame] = None
                 ) -> tuple[FlowFacts | None, FlowFacts | None]:
    """Check one round of a loop body: the join of the paths to the back edge, and the
    join of the `break` paths, with no fact about `per_round`. Each is None when no path of
    that kind exists, because `FlowFacts.join` of no path is no identity. With
    `leaves_to_outer`, the `break` and `continue` paths go to `outer` (none in a discovery
    round), and the round has only the path to its end."""
    frame = LoopFrame(len(checker.block_locals))
    checker.loop_frames.append(frame)
    try:
        check_block(checker, body, declared=tuple(per_round))
    finally:
        checker.loop_frames.pop()
    if leaves_to_outer:
        if outer is not None:
            outer.breaks.extend(path.without(per_round) for path in frame.breaks)
            outer.continues.extend(path.without(per_round) for path in frame.continues)
        frame = LoopFrame(frame.blocks)
    back = list(frame.continues)
    if not terminates(body, leaves_round=True, calls=checker.typeck):
        back.append(snapshot_flow(checker))
    return (FlowFacts.join(back).without(per_round) if back else None,
            FlowFacts.join(frame.breaks).without(per_round) if frame.breaks else None)


def check_break(checker: 'BorrowChecker', node: s.Break) -> None:
    """A `break` path leaves the loop: it joins the code after the loop."""
    _innermost_loop(checker, node).breaks.append(_leave_round(checker, node))


def check_continue(checker: 'BorrowChecker', node: s.Continue) -> None:
    """A `continue` path goes round the back edge to the next round."""
    _innermost_loop(checker, node).continues.append(_leave_round(checker, node))


def _leave_round(checker: 'BorrowChecker', node: s.Break | s.Continue) -> FlowFacts:
    """The exit of each block of the loop body, and the facts of the path."""
    blocks = _innermost_loop(checker, node).blocks
    record_exit(checker, blocks)
    change_by_the_end_of_blocks(checker, blocks, node.loc)
    return snapshot_flow(checker)


def _innermost_loop(checker: 'BorrowChecker', node: s.Break | s.Continue) -> LoopFrame:
    if not checker.loop_frames:
        er.raise_internal_error("CE0000", span=node.loc,
                                detail=f"a '{type(node).__name__}' outside a loop reached "
                                       f"the borrow pass; the typecheck pass refuses it")
    return checker.loop_frames[-1]
