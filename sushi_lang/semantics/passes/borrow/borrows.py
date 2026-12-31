"""The peek / poke borrow counters, and the borrow of a place for one statement
(docs/design/borrowing.md 3, docs/design/borrow-model.md 7). A borrow of a place in a `var` is
counted on the state of the `var` (`storage_state`). The counters clear at the end of each
statement (`clear_borrows`)."""

from __future__ import annotations
from typing import Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.errors.registry import ErrorMessage
from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import RECEIVER_POSITION
from sushi_lang.semantics.constant_borrow import reject_borrow_of_constant
from sushi_lang.semantics.ownership import TypeClass
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Method
from sushi_lang.semantics.typesys import BorrowMode
from . import arms
from .callees import callee_of
from .diagnostics import temporary_spelled
from .iterators import is_lent_name, iterator_inputs
from .loans import borrowed_call, owner_of, owner_state, place_of
from .reads import (
    read_type, storage_state, string_byte_view_receiver, view_receiver)
from .state import BorrowState, HeldBorrow, places_overlap
from .writes import reject_readonly_write

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import ShirId

    from . import BorrowChecker

#: The mode of the borrow that a value passed by address takes (docs/design/ir.md 8.3).
BY_ADDRESS = {Convention.IN_GUARANTEED: BorrowMode.PEEK, Convention.INOUT: BorrowMode.POKE}

def check_borrow(checker: 'BorrowChecker', place: e.ShirExpr, mode: BorrowMode,
                 span: Optional[Span], call: Optional[ShirId] = None) -> None:
    """Borrow `place` for the statement: `peek x`, `poke x`, `peek x.f`, `poke x.f.g`. The
    borrow is counted on the ROOT of the place, at its field place (`Place.fields`). A place
    with no stable address is CE2404, and a constant has its own gate (docs/design/ir.md 7.9).
    `call` is the call that `place` is a marked argument of, or None for a `Borrow` node."""
    is_poke = mode is BorrowMode.POKE
    if isinstance(place, e.Slice) or string_byte_view_receiver(checker, place) is not None:
        _borrow_slice(checker, place, span, is_poke=is_poke, call=call)
        return
    if borrow_of_constant(checker, place, mode):
        return
    root = walk_place(place, Step.MEMBER).node
    if isinstance(root, e.GlobalRef) and "." not in checker.decl_name(root.decl):
        return
    if isinstance(root, e.StorageRef):
        state = storage_state(checker, root)
        acquire_borrow(checker, state, span, is_poke=is_poke,
                       path=place_of(checker, place).fields, call=call,
                       ends_with_the_call=call is not None)
        return
    if not isinstance(root, e.LocalRef):
        checker.err.emit(er.ERR.CE2404, span, expr=temporary_spelled(checker, place))
        return

    state = checker.borrow_state.get(root.local)
    if state is None or root.local in checker.moved_in_statement:
        return

    if is_poke:
        # A `poke` of a read-only receiver hands the write to a callee, which upgrades
        # the borrow (CE2408 / CE2414 / CE2421). A `peek` stays legal.
        if reject_readonly_write(checker, root.local, span, "take a `poke` borrow"):
            return

    # A `poke` may mutate or free: a later use of a live view of the owner is the check of a
    # view on SLIR (CE2412, #242).
    acquire_borrow(checker, state, span, is_poke=is_poke, path=place_of(checker, place).fields,
                   call=call, ends_with_the_call=call is not None)


def _borrow_slice(checker: 'BorrowChecker', place: e.ShirExpr, span: Optional[Span], *,
                  is_poke: bool, call: Optional[ShirId]) -> None:
    """`peek data[a..b]` or `peek s.as_bytes()`: a pointer to the view descriptor, and a shared
    borrow of the owner of the storage. A `poke` is refused (CE2426, docs/design/slices.md S4)."""
    arms.check(checker, place)
    owner = owner_of(checker, place)
    if is_poke:
        reject_readonly_write(checker, owner, span, "take a `poke` borrow", receiver=place)
        return
    for viewed in _viewed_places(checker, place):
        state = owner_state(checker, viewed)
        if state is not None and not acquire_borrow(
                checker, state, span, is_poke=False, path=place_of(checker, viewed).fields,
                call=call):
            return


def borrow_of_constant(checker: 'BorrowChecker', place: e.ShirExpr, mode: BorrowMode) -> bool:
    """Is the root of `place` a constant? The walk crosses a field and an element, because
    both are parts of the one read-only object. A `peek` of it reads it, and a `poke` is
    CE2400 at the name of the constant (`reject_borrow_of_constant`). True when the root is
    one."""
    root = walk_place(place, Step.MEMBER | Step.INDEX).node
    if not isinstance(root, e.ConstRef):
        return False
    name = checker.decl_name(root.const_id).rpartition(".")[2]
    reject_borrow_of_constant(checker.err, name, checker.constant_record(root), root.loc,
                              mode=mode.value)
    return True


def acquire_borrow(checker: 'BorrowChecker', state: BorrowState, span: Optional[Span],
                   *, is_poke: bool, path: tuple[str, ...] = (),
                   call: Optional[ShirId] = None, by_receiver: bool = False,
                   ends_with_the_call: bool = False, read_after_it: bool = False) -> bool:
    """Take a borrow of `state` at the field place `path` (empty for the whole owner), or report
    the conflict that blocks it. This is THE place where the counters move, and the emit site of
    the pass for CE2403 and CE2407. Only a marked argument of the same `call` conflicts with the
    borrow of its read-only receiver (`by_receiver`). The rules are in
    docs/design/borrow-model.md 7."""
    blocking = [held for held in state.statement_borrows
                if (is_poke or held.is_poke) and places_overlap(held.path, path)
                and (not by_receiver or held.call == call)
                and (is_poke or not held.read_after_it or held.call == call)]
    pokes = [held for held in blocking if held.is_poke]
    if is_poke and pokes:
        return _conflict(checker, er.ERR.CE2403, state, span, pokes[0].span)
    if blocking:
        return _conflict(checker, er.ERR.CE2407, state, span, (pokes or blocking)[0].span)
    state.statement_borrows.append(HeldBorrow(path, is_poke, span, call, by_receiver,
                                              ends_with_the_call and is_poke,
                                              read_after_it and is_poke))
    if is_poke:
        state.lend_for_write()
    if state.local is not None:
        checker.active_borrows.add(state.local)
    return True


def _conflict(checker: 'BorrowChecker', code: ErrorMessage, state: BorrowState,
              span: Optional[Span], held_at: Optional[Span]) -> bool:
    """Report a borrow the live borrows forbid, pointing at the one already held."""
    diag = checker.err.emit_with(code, span, name=state.name)
    if held_at is not None:
        diag.note_at("first borrowed here", held_at)
    diag.emit()
    return False


def register_implicit_borrow(checker: 'BorrowChecker', arg: e.ShirExpr, *,
                             receiver_of: Optional[ShirId] = None,
                             of_call: Optional[ShirId] = None) -> None:
    """Count an unmarked argument as the shared borrow of each place that it reads
    (`_viewed_places`), when its value owns; a plain field and a plain element are a copy. With
    `receiver_of`, `arg` is the plain receiver of that call, and `of_call` is the call that
    `arg` is an argument of. A conflict is reported one time: the places after it take no
    borrow."""
    for place in _viewed_places(checker, arg):
        if _share(checker, arg, place, receiver_of, of_call):
            return


def _share(checker: 'BorrowChecker', arg: e.ShirExpr, place: e.ShirExpr,
           receiver_of: Optional[ShirId], of_call: Optional[ShirId] = None) -> bool:
    """The shared borrow that `arg` takes of `place`, which it reads. True when it
    conflicts."""
    walked = walk_place(place, Step.MEMBER | Step.INDEX | Step.CALL,
                        crosses_call=lambda call: view_receiver(checker, call) is not None)
    if isinstance(walked.node, e.StorageRef):
        if checker.answers().global_of(walked.node.shir_id) is None:
            return False
        state: Optional[BorrowState] = storage_state(checker, walked.node)
    elif walked.local is None:
        return False
    else:
        state = checker.borrow_state.get(walked.local)
    if state is None or state.local in checker.moved_in_statement:
        return False
    owns = (checker.types.type_class(read_type(checker, arg))
            if walked.path or place is not arg
            else checker.types.type_class_of_source(state, state.var_type))
    if owns is not TypeClass.MOVE:
        return False
    return not acquire_borrow(checker, state, arg.loc, is_poke=False,
                              path=place_of(checker, place).fields,
                              call=receiver_of if receiver_of is not None else of_call,
                              by_receiver=receiver_of is not None)


def borrow_receiver_place(checker: 'BorrowChecker', receiver: e.ShirExpr, call: ShirId, *,
                          is_poke: bool) -> None:
    """The borrow of the place of a receiver that `call` takes by address, when its owner is a
    local that still holds its value, or a `var`. A `poke` lasts for the statement, but a read
    of the owner after its call is no second borrow (`HeldBorrow.read_after_it`), and a `peek`
    lasts for the call. The places after a conflict take no borrow."""
    for place in (receiver,) if is_poke else _viewed_places(checker, receiver):
        state = owner_state(checker, place)
        if state is None or state.local in checker.moved_in_statement:
            continue
        if not acquire_borrow(checker, state, receiver.loc, is_poke=is_poke,
                              path=place_of(checker, place).fields, call=call,
                              by_receiver=not is_poke, read_after_it=is_poke):
            return


def record_builtin_write(checker: 'BorrowChecker', receiver: e.ShirExpr, call: ShirId) -> None:
    """A built-in method wrote its receiver: the statement keeps the change as an ended `poke`
    of the place (`BorrowState.ended_pokes`), because an earlier operand can move the owner
    after it (`consume.consume_named`, CE2401). The call holds no borrow of the receiver, so a
    second write in the statement is no conflict."""
    state = owner_state(checker, receiver)
    if state is None or state.local is None or state.local in checker.moved_in_statement:
        return
    state.ended_pokes.append(HeldBorrow(place_of(checker, receiver).fields, True,
                                        receiver.loc, call))
    checker.active_borrows.add(state.local)


def end_receiver_borrow(checker: 'BorrowChecker', call: ShirId) -> None:
    """`call` returned: the borrow of its read-only receiver ends, and so does the `poke` of
    each marked argument (`HeldBorrow.ends_with_the_call`). The statement keeps the ended
    `poke`, because an earlier operand can move the owner after it (`consume.consume_named`,
    CE2401)."""
    for owner in checker.active_borrows:
        state = checker.borrow_state.get(owner)
        if state is not None:
            state.ended_pokes.extend(held for held in state.statement_borrows
                                     if held.call == call and held.ends_with_the_call)
            state.statement_borrows = [held for held in state.statement_borrows
                                       if held.call != call
                                       or not (held.by_receiver or held.ends_with_the_call)]


def _viewed_places(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple[e.ShirExpr, ...]:
    """The places that `value` reads for as long as it lives, and that no borrow of the
    statement holds yet: what the receiver reads, for a method with a `peek` return and a
    read-only receiver, and what each input reads, for a lent iterator (`iterator_inputs`). Any
    other value is itself."""
    call = borrowed_call(checker, value)
    while call is not None:
        callee = callee_of(checker, call)
        if (not isinstance(callee, Method) or not callee.receiver.read_only
                or RECEIVER_POSITION not in (checker.answers().sources_of(call.shir_id) or ())):
            return ()
        value = callee.recv
        call = borrowed_call(checker, value)
    inputs = iterator_inputs(checker, value)
    if not inputs:
        return (value,)
    return tuple(place for each in inputs if not is_lent_name(checker, each)
                 for place in _viewed_places(checker, each))


def clear_borrows(checker: 'BorrowChecker') -> None:
    """Clear all active borrows (called at the end of each statement)."""
    for state in [checker.borrow_state.get(owner) for owner in checker.active_borrows]:
        if state is not None:
            state.statement_borrows.clear()
            state.ended_pokes.clear()
    checker.active_borrows.clear()
    checker.moved_in_statement.clear()
