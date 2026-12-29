"""The peek / poke borrow counters, and the borrow of a place for one statement.

A `peek x` or a `poke x` argument (an `InGuaranteed` or an `Inout` argument,
docs/design/ir.md 8.3) and a `Borrow` node borrow their place for the statement
(`check_borrow`). An unmarked argument of an owning local is the shared borrow it now is
(`register_implicit_borrow`). A borrow of a place in a `var` is counted on the state of
the `var` (`storage_state`). The borrow that a call makes of its read-only receiver ends when
the call returns (`end_receiver_borrow`). The other counters clear at the end of each
statement (`clear_borrows`).
"""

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
from .borrowed_returns import borrowed_call
from .diagnostics import emit_use_after_move, temporary_spelled
from .iterators import is_lent_name, iterator_inputs
from .reads import (
    borrow_owner, field_path, owner_state, read_type, storage_state, string_byte_view_receiver,
    view_receiver)
from .kinds import row_of
from .state import BorrowState, HeldBorrow, places_overlap
from .writes import check_owner_not_borrowed, reject_readonly_write

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import ShirId

    from . import BorrowChecker

#: The mode of the borrow that a value passed by address takes (docs/design/ir.md 8.3).
BY_ADDRESS = {Convention.IN_GUARANTEED: BorrowMode.PEEK, Convention.INOUT: BorrowMode.POKE}

def check_borrow(checker: 'BorrowChecker', place: e.ShirExpr, mode: BorrowMode,
                 span: Optional[Span], call: Optional[ShirId] = None) -> None:
    """Borrow `place` for the statement: `peek x`, `poke x`, `peek x.f`, `poke x.f.g`.

    A borrow of a field is counted on the ROOT of the place, at its field place
    (`field_path`): a borrow of a sibling field is no conflict (#1461). A constant is read-only storage that the program keeps, so it
    has an address and no borrow state: a `peek` of it or of its field or element reads it,
    and a `poke` is CE2400 at the name of the constant, bare or behind an alias. A stdlib
    constant has no record and no storage, so both modes are CE2400
    (`reject_borrow_of_constant`). A `var` is storage with an address: a borrow of it or
    of its field is counted on its state (`storage_state`), and a `poke` of it changes it
    for each `let`-borrow of it. A call result, a literal and a
    construction are temporaries and have no address, and nor does a field of one: CE2404.
    An element of an array that is no constant has no stable address either, because a growth
    of its array can move it: CE2404. A slice is a view of its array (`_borrow_slice`). The scope pass refuses a borrow
    of the bare name of a function (CE2400). `call` is the call that `place` is a marked
    argument of, or None for a `Borrow` node.
    """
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
        if acquire_borrow(checker, state, span, is_poke=is_poke, path=field_path(checker, place),
                          call=call) and is_poke:
            check_owner_not_borrowed(checker, state.local, span, "take `poke`", place=place,
                                     call=call)
        return
    if not isinstance(root, e.LocalRef):
        checker.err.emit(er.ERR.CE2404, span, expr=temporary_spelled(checker, place))
        return

    state = checker.borrow_state.get(root.local)
    if state is None:
        return

    if state.is_moved:
        emit_use_after_move(checker, state.name, span, state)
        return

    if row_of(state).owns_value_and_borrows:
        # A borrow of a lent iterator reads the storage of its owners: a use (#1259).
        from .expressions import reject_a_use_after_the_change
        if reject_a_use_after_the_change(checker, root.local, span):
            return

    if is_poke:
        # A `poke` of a read-only receiver hands the write to a callee, which upgrades
        # the borrow (CE2408 / CE2414 / CE2421). A `peek` stays legal.
        if reject_readonly_write(checker, root.local, span, "take a `poke` borrow"):
            return

    if acquire_borrow(checker, state, span, is_poke=is_poke, path=field_path(checker, place),
                      call=call) and is_poke:
        # A `poke` may mutate or free, so it conflicts with a live `let`-borrow like a
        # mutating method (#242). CE2412 not CE2407: the user wrote no `peek`. A `poke` that
        # a borrow of the statement refuses has its one error, and it changes nothing.
        check_owner_not_borrowed(checker, root.local, span, "take `poke`", place=place,
                                 call=call)


def _borrow_slice(checker: 'BorrowChecker', place: e.ShirExpr, span: Optional[Span], *,
                  is_poke: bool, call: Optional[ShirId]) -> None:
    """`peek data[a..b]` or `peek s.as_bytes()`: a pointer to the view descriptor.

    A `peek` takes a shared borrow of the owner of the storage, so a `poke` of the same
    owner in one call is CE2407. A `poke` is refused (S4, CE2426).
    """
    arms.check(checker, place)
    owner = borrow_owner(checker, place)
    if is_poke:
        reject_readonly_write(checker, owner, span, "take a `poke` borrow", receiver=place)
        return
    for viewed in _viewed_places(checker, place):
        state = owner_state(checker, viewed)
        if state is not None and not acquire_borrow(
                checker, state, span, is_poke=False, path=field_path(checker, viewed),
                call=call, read=viewed):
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
                   read: Optional[e.ShirExpr] = None) -> bool:
    """Take a borrow of `state` at the field place `path` (empty for the whole owner), or
    report the conflict that blocks it.

    THE place the counters move and the only emit site for CE2403 and CE2407, so an
    explicit `poke x` and an unmarked argument's implicit borrow cannot drift apart. Two
    borrows conflict only when their places overlap (`places_overlap`).
    Forwarding a whole `poke` parameter (`inner(poke cur)`) is silent, like forwarding a
    field of one: the borrow ends with the statement, and a real conflict is an error.

    The borrow of a read-only receiver (`by_receiver`) is the borrow that `call` makes while
    it runs, so only a marked argument of the same call conflicts with it: the call of any
    other `poke` of the statement ended before this one, or runs after it.

    `read` is the value that a shared borrow reads. A `poke` whose change of that value has a
    CE2412 in this statement does not block the borrow: one fault is one error (#1623).
    """
    blocking = [held for held in state.statement_borrows
                if (is_poke or held.is_poke) and places_overlap(held.path, path)
                and (not by_receiver or held.call == call)
                and not (held.is_poke and _change_is_reported(checker, state, held, read))]
    pokes = [held for held in blocking if held.is_poke]
    if is_poke and pokes:
        return _conflict(checker, er.ERR.CE2403, state, span, pokes[0].span)
    if blocking:
        return _conflict(checker, er.ERR.CE2407, state, span, (pokes or blocking)[0].span)
    state.statement_borrows.append(HeldBorrow(path, is_poke, span, call, by_receiver))
    if is_poke:
        state.lend_for_write()
    if state.local is not None:
        checker.active_borrows.add(state.local)
    return True


def _change_is_reported(checker: 'BorrowChecker', state: BorrowState, poke: HeldBorrow,
                        read: Optional[e.ShirExpr]) -> bool:
    """Does the log hold a report (`calls.report_changes_before_the_end`) of the change that
    `poke` made, for each place of the owner that `read` reads? A report for another place of
    the owner, or for another `poke`, is another fault."""
    from .calls import _places_read
    if read is None or poke.call is None or not checker.change_reports:
        return False
    told = {place.shir_id
            for report in checker.change_reports.values() for each in report.reads
            if each.operand is not None
            and (each.change.owner, each.change.call, each.change.path)
            == (state.local, poke.call, poke.path)
            for place in _places_read(checker, each.operand.value)}
    places = [place for place in _places_read(checker, read)
              if borrow_owner(checker, place) == state.local]
    return bool(places) and all(place.shir_id in told for place in places)


def _conflict(checker: 'BorrowChecker', code: ErrorMessage, state: BorrowState,
              span: Optional[Span], held_at: Optional[Span]) -> bool:
    """Report a borrow the live borrows forbid, pointing at the one already held."""
    diag = checker.err.emit_with(code, span, name=state.name)
    if held_at is not None:
        diag.note_at("first borrowed here", held_at)
    diag.emit()
    return False


def register_implicit_borrow(checker: 'BorrowChecker', arg: e.ShirExpr, *,
                             receiver_of: Optional[ShirId] = None) -> bool:
    """Count an unmarked argument of an owning local as the shared borrow it now is.

    A field read, an element read and a slice whose value owns a resource are a shared
    borrow of their ROOT owner by the same rule, at their field place (`field_path`): the
    callee reads storage that a `poke` of the owner or of that place can move. A view that a
    method with a `peek` return answers, and a lent iterator, are a shared borrow of each
    place that they read (`_viewed_places`). A plain field and a plain element are a copy. A
    `var` that owns is counted on its state (`storage_state`). With `receiver_of`, `arg` is the
    plain receiver of that call, and not an argument. True when the borrow conflicts with a
    live one, and the conflict is reported one time (CE2407).
    """
    return any(_share(checker, arg, place, receiver_of)
               for place in _viewed_places(checker, arg))


def _share(checker: 'BorrowChecker', arg: e.ShirExpr, place: e.ShirExpr,
           receiver_of: Optional[ShirId]) -> bool:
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
    if state is None or state.is_moved:
        return False
    owns = (checker.types.type_class(read_type(checker, arg))
            if walked.path or place is not arg
            else checker.types.type_class_of_source(state, state.var_type))
    if owns is not TypeClass.MOVE:
        return False
    return not acquire_borrow(checker, state, arg.loc, is_poke=False,
                              path=field_path(checker, place), call=receiver_of,
                              by_receiver=receiver_of is not None, read=place)


def borrow_receiver_place(checker: 'BorrowChecker', receiver: e.ShirExpr, call: ShirId, *,
                          is_poke: bool) -> bool:
    """The borrow of the place of a receiver that `call` takes by address, when its owner is a
    local that still holds its value, or a `var`. A receiver and an argument whose field
    places overlap conflict as two arguments do (CE2403, CE2407); a sibling field is no
    conflict (#1456). A `poke` lasts for the statement, and a `peek` for the call. True when
    the conflict is reported."""
    places = (receiver,) if is_poke else _viewed_places(checker, receiver)
    return any(not acquire_borrow(checker, state, receiver.loc, is_poke=is_poke,
                                  path=field_path(checker, place), call=call,
                                  by_receiver=not is_poke)
               for place in places
               if (state := owner_state(checker, place)) is not None and not state.is_moved)


def end_receiver_borrow(checker: 'BorrowChecker', call: ShirId) -> None:
    """`call` returned: the borrow of its read-only receiver ends. An answer that views the
    receiver is a view that no `let` names, and the position that consumes it borrows the
    receiver (`register_implicit_borrow`) or reads the log of the changes
    (`calls.report_changes_before_the_end`)."""
    for owner in checker.active_borrows:
        state = checker.borrow_state.get(owner)
        if state is not None:
            state.statement_borrows = [held for held in state.statement_borrows
                                       if not held.by_receiver or held.call != call]


def _viewed_places(checker: 'BorrowChecker', value: e.ShirExpr) -> tuple[e.ShirExpr, ...]:
    """The places that `value` reads for as long as it lives, and that no borrow of the
    statement holds yet. The answer of a method with a `peek` return and a read-only receiver
    reads what the receiver reads. Every other source of a call with a `peek` return, an
    argument or a `poke self` receiver, has its borrow for the statement already. A lent
    iterator reads what each of its inputs reads (`iterator_inputs`), and the name of one is a
    binding: a change of an owner ends it (`calls.reject_borrow_read_by_the_change`). Any
    other value is itself."""
    call = borrowed_call(checker, value)
    while call is not None:
        resolved = checker.answers().callee_of(call.shir_id)
        callee = resolved.callee if resolved is not None else None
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
    """Clear all active borrows (called at the end of each statement), and drop each new
    value that no position of the statement took."""
    from .var_calls import drop_new_values
    for state in [checker.borrow_state.get(owner) for owner in checker.active_borrows]:
        if state is not None:
            state.statement_borrows.clear()
    checker.active_borrows.clear()
    drop_new_values(checker)
