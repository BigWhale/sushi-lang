"""Call sites: which convention each argument has, and what that convention does.

`check_call` is the arm of a SHIR call of a free function, of `print`/`println`, of a
built-in method whose receiver the receiver partition reads or writes, and of an extension
method or a static, with the conventions that the typecheck pass gave (docs/design/ir.md
8.3). `check_interp` is the arm of an interpolation, one call of the intrinsic `interp`.
The other helpers read the AST of a built-in method call and of a call through a
function field: the groups that check those calls port them to SHIR (Phase 3 to 5).
"""

from __future__ import annotations
from contextlib import contextmanager
from dataclasses import replace
from typing import Callable, Collection, Iterator, Mapping, NamedTuple, Optional, Sequence, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.diagnostics import AfterAnError
from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import RECEIVER_POSITION, call_sources
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.lent_iterator_params import (
    TypeParameterSite, bound_type_parameter, holds_lent_iterator)
from sushi_lang.semantics.method_effects import (
    CONTRACT_FAMILIES, effect_of, receiver_convention)
from sushi_lang.semantics.ownership import Provenance, TypeClass
from sushi_lang.semantics.places import NAMED_PLACES, Step, walk_place
from sushi_lang.semantics.typesys import ArrayType, BorrowMode, Type, deref_type
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.source_text import source_text
from sushi_lang.semantics.shir.callee import (
    Builtin, BuiltinStatic, Callee, Extern, Free, Indirect, Intrinsic, Method, Static)

from . import arms, var_calls
from .borrowed_returns import settle_taken_iterators
from .borrows import (
    BY_ADDRESS, borrow_of_constant, borrow_receiver_place, check_borrow, end_receiver_borrow,
    register_implicit_borrow)
from .iterators import (
    hold_owners_for_the_call, is_lent_name, iterator_inputs, settle_borrowed_iterator,
    settle_iterator_call, take_lent_iterator)
from .loans import (
    borrowed_call, is_lent, loans_of, owner_of, owns_itself_and_borrows, place_of, read_walk)
from .consume import (
    StatementTakes, consume, consume_once, decide, read_through_receiver, source_class,
    source_provenance)
from .diagnostics import (
    CopyUse, ReadFault, change_during_the_call_fault, changed_place_fault, emit_change,
    emit_borrowing_value_at_type_parameter, ended_borrow_fault, report_of,
    settle_ended_binding, spelled)
from .reads import read_type, string_view_receiver, unknown, view_receiver
from .writes import check_owner_not_borrowed, reject_readonly_write
from .kinds import row_of
from .state import (
    ANY_SLOT, BorrowState, ChangeCause, ChangeReport, OwnerChange, is_poke_reference)

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId, ShirId

    from . import BorrowChecker


class ReadOperand(NamedTuple):
    """An operand that a call or a join reads, and the count of the logged changes of an
    owner after its read: a later change is at that index or after it. `in_place` is an
    operand that the call or the join reads where it is, at its end, and not as a copy at
    its position (`copied_at_its_position`). `written` is an `Inout` receiver, and `taken`
    an `Owned` operand, which moves into the callee when the call runs. `by_the_body` is an
    operand that the callee holds while its body makes the change (`var_calls.py`). `late` is
    a value that its reader reads where it is also when its type is plain: the base of an
    index or a slice, and the receiver of a built-in method. `moves_only` is the function
    value of a call: the call reads it after the arguments, so a change is legal and only a
    move ends it (#1620)."""
    value: e.ShirExpr
    mark: int
    in_place: bool = True
    written: bool = False
    taken: bool = False
    by_the_body: bool = False
    late: bool = False
    moves_only: bool = False


def check_call(checker: 'BorrowChecker', node: e.Call) -> None:
    """A call of a free function, of a C function, of a static of a primitive type name
    or of `print`/`println`, with the convention of each argument from the `TypeckResults`
    row of the call (docs/design/ir.md 8.3). A C function reads each argument, and writes a `poke` one; `string.from_bytes` takes its array.

    Each argument is read first: a `peek` or a `poke` argument borrows its place there, as
    the marker is written, so a borrow and a consuming use of one value in one call
    conflict in both orders (CE2401). A `poke` argument for a `peek` parameter has the
    `InGuaranteed` convention of the parameter, and its borrow is still the `poke` that the
    source writes (CE2408 for a read-only place). Then each argument with no borrow takes
    its convention by POSITION (`apply_convention`): first each implicit shared borrow,
    then each `Owned` argument, which the callee owns, and the pass decides its
    `Ownership`. So a take and an implicit borrow of one value conflict in both orders
    (CE2401). A callee that destroys its `poke` parameter
    destroys the caller's value (#168). The `nom` marker is compared against the declared
    mode by the typecheck pass (CE2427). A built-in method reads its receiver first. A
    family that has no arm is an internal error. A call of a function value reads the value
    first, and the modes of its function type gave the conventions. The receiver of an extension method is read
    before the arguments, and it takes the borrow of the convention of its `self` after the
    borrows of the arguments (`check_method_receiver`), so a receiver beside a `poke` of its
    owner is the second borrow (CE2407 at the receiver, as on `main`); a `poke self` change
    is a change of this call. A `poke self` receiver changes its
    owner, and a `nom self` receiver is taken, after the arguments, as an `Owned` argument
    is. The typecheck pass stops at every other
    callee, so one in this pass is an internal error.
    """
    resolved = checker.answers().callee_of(node.shir_id)
    callee = resolved.callee if resolved is not None else None
    if not isinstance(callee, (Builtin, Indirect, Free, Intrinsic, Method, Static, Extern,
                               BuiltinStatic)):
        er.raise_internal_error(
            "CE0000", span=node.loc,
            detail=f"the typecheck pass gave the borrow pass a call with the callee "
                   f"{type(callee).__name__}, and it stops at that call first")
    with logged_changes(checker) as changes:
        _check_call(checker, node, callee, LaterParts(
            checker, changes, reader=lambda: call_spelling(checker, node)))


def _check_call(checker: 'BorrowChecker', node: e.Call, callee: Callee,
                parts: LaterParts) -> None:
    """The body of `check_call`. `parts.changes` logs each change of an owner while the
    call reads its operands: an operand that a later operand changes is
    `report_changes_before_the_end`. The write of a built-in `Inout`
    receiver comes after every operand, so it is a later change for each temporary view
    among them (`_held_in_a_region`). An operand that CE2430 refuses gets no second error.

    An operand whose first later change comes from a later part, and not from a `peek` or
    a `poke` argument of this call, takes no shared borrow: the change ended before the
    call runs, so the fault is the read after the change (CE2412), not two borrows at one
    time (CE2407) (#1443).

    A lent iterator that the call takes walks its owners after the arguments ran: the call
    holds each owner before it takes any operand, so a take of the owner by the same call is
    CE2401 in both orders, and a change that an argument made is CE2412 (#1637).

    The call writes through a `poke` reference while it runs, so a view of the owner of the
    reference in any other operand is read while its storage changes, whatever the order of
    the operands (#1597). The borrows of the statement do not count the two on one owner."""
    changes = parts.changes
    offered = _errors_offered(checker)
    writes_receiver = False
    if isinstance(callee, Builtin):
        writes_receiver = _check_builtin_receiver(checker, callee)
    elif isinstance(callee, Indirect):
        arms.check(checker, callee.value)
    conventions = [_convention_of(checker, node, position)
                   for position in range(len(node.args))]
    lent_taken = _taken_lent_iterators(checker, node, callee, conventions)
    borrowed = _borrowed_args(checker, node, callee, conventions, lent_taken)
    kept = _kept_receiver(checker, node, callee) or _viewed_function(checker, callee)
    receiver = _read_receiver(callee) or kept
    in_place = receiver is not None and not _receiver_copied(checker, callee, receiver)
    late = (frozenset({receiver.shir_id}) if receiver is not None and in_place
            else frozenset())
    unchanged = unchanged_borrowed_roots(checker, borrowed, late)
    sites = _type_parameter_sites(checker, node, callee)
    refused_args: set[ShirId] = set()
    if isinstance(callee, Method):
        arms.check(checker, callee.recv)
        site = sites.get(RECEIVER_POSITION)
        if site is not None:
            reject_borrowing_value_at_type_parameter(checker, callee.recv, site.written,
                                                     site=site)
    if receiver is not None:
        parts.add(ReadOperand(receiver, len(changes), in_place, late=in_place))
    written = _receiver_of(callee, Convention.INOUT)
    if written is not None:
        parts.add(ReadOperand(written, len(changes), written=True))
    function = _function_value(callee)
    if function is not None and function is not kept:
        parts.add(ReadOperand(function, len(changes), moves_only=True))
    owned = _receiver_of(callee, Convention.OWNED)
    if owned is not None and owned is not kept:
        parts.add(_taken_operand(checker, owned, len(changes), lent_taken))
    modes = [_written_borrow(arg, convention)
             for arg, convention in zip(node.args, conventions, strict=True)]
    own: set[int] = set()
    for position, (arg, convention, mode) in enumerate(
            zip(node.args, conventions, modes, strict=True)):
        errors = checker.err.errors
        if mode is None:
            arms.check(checker, arg.value)
        site = sites.get(position)
        if (site is not None and checker.err.errors == errors
                and reject_borrowing_value_at_type_parameter(checker, arg.value, site.written,
                                                             site=site)):
            refused_args.add(arg.value.shir_id)
            continue
        if mode is None:
            if convention is not None and convention.read_only:
                parts.add(ReadOperand(arg.value, len(changes),
                                      not copied_at_its_position(checker, arg.value)))
            elif convention is Convention.OWNED:
                parts.add(_taken_operand(checker, arg.value, len(changes), lent_taken))
        else:
            first = len(changes)
            check_borrow(checker, arg.value, mode, arg.marker_loc or arg.value.loc,
                         node.shir_id)
            own.update(id(change) for change in changes[first:])
    end = len(changes)
    for arg, mode in zip(node.args, modes, strict=True):
        if (mode is BorrowMode.PEEK and arg.value.shir_id not in refused_args
                and not copied_at_its_position(checker, arg.value)):
            parts.add(ReadOperand(arg.value, end))
    later_parts = _changed_by_a_later_part(checker, parts, end, own)
    conflicts: set[ShirId] = set()
    changes_receiver = (isinstance(callee, Method)
                        and check_method_receiver(checker, node, callee, conflicts,
                                                  later_parts))
    if (kept is not None and not is_lent_name(checker, kept)
            and kept.shir_id not in later_parts
            and register_implicit_borrow(checker, kept, receiver_of=node.shir_id)):
        conflicts.add(kept.shir_id)
    if isinstance(callee, Builtin):
        settle_iterator_call(checker, node, callee)
    lent = var_calls.lent_operands(checker, node, callee)
    taken: StatementTakes = {}
    for arg, convention, mode in zip(node.args, conventions, modes, strict=True):
        if (mode is None and convention is not Convention.OWNED
                and arg.value.shir_id not in later_parts | refused_args
                and apply_convention(checker, arg.value, convention)):
            conflicts.add(arg.value.shir_id)
    refused = {value.shir_id for value in lent_taken.values()
            if not hold_owners_for_the_call(checker, value)}
    conflicts |= refused
    for arg, convention, mode in zip(node.args, conventions, modes, strict=True):
        if (mode is None and convention is Convention.OWNED
                and arg.value.shir_id not in refused_args
                and not take_lent_iterator(checker, callee, arg.value, taken,
                                           lent_position=arg.value.shir_id in lent_taken)):
            consume_once(checker, arg.value, arg.marker is Convention.OWNED, taken)
    if isinstance(callee, Method) and callee.receiver is Convention.OWNED:
        if not take_lent_iterator(checker, callee, callee.recv, taken,
                                  lent_position=callee.recv.shir_id in lent_taken):
            take_receiver(checker, node, callee.recv, _method_name(checker, callee), taken)
    elif isinstance(callee, Builtin) and receiver_convention(callee.method) is Convention.OWNED:
        _take_builtin_receiver(checker, node, callee, taken)
    if changes_receiver:
        _change_receiver_owner(checker, node, callee)
    receiver_write: list[OwnerChange] = []
    if writes_receiver:
        written_from = len(changes)
        conflicts |= _write_builtin_receiver(checker, node, callee)
        receiver_write = changes[written_from:]
    conflicts |= reject_borrow_read_by_the_change(
        checker, [value for value in borrowed if value.shir_id not in refused], unchanged,
        late=late)
    by_the_call = [change for at, change in enumerate(changes)
                   if change.through is not None and (at >= end or id(change) in own)]
    references = {id(change) for change in by_the_call}

    def later_of(operand: ReadOperand) -> list[OwnerChange]:
        later = changes[operand.mark:end]
        if operand.written:
            # The write of the receiver ends the reference, which is the one error.
            return [change for change in later if id(change) not in references]
        return later + by_the_call + (
            receiver_write if _held_in_a_region(operand.value) else [])

    parts.report(later_of, conflicts)
    skipped = conflicts | parts.reported
    var_calls.change_by_the_call(
        checker, node, callee, [value for value in borrowed if value.shir_id not in skipped],
        lent, [value for value in _written_operands(node, callee, modes)
               if value.shir_id not in skipped])
    end_receiver_borrow(checker, node.shir_id)
    if isinstance(callee, Free):
        apply_destroy_effects(checker, node, callee)
    settle_borrowed_iterator(checker, node)
    settle_taken_iterators(checker, node, _errors_offered(checker) != offered)


def reject_borrowing_value_at_type_parameter(checker: 'BorrowChecker', arg: e.ShirExpr,
                                             written: Type, *,
                                             site: Optional[TypeParameterSite] = None) -> bool:
    """CE2449 at `arg` when `written`, the written type of its parameter, binds a type
    parameter of the callee and `arg` owns itself and borrows (`owns_itself_and_borrows`).
    Answers whether it refused. A template is checked one time with `T` as a type that the
    check knows nothing about, so the rule is at the call, in the caller, and no call gives a
    copy of a template a value that borrows."""
    type_param = bound_type_parameter(written)
    if type_param is None or not owns_itself_and_borrows(checker, arg):
        return False
    emit_borrowing_value_at_type_parameter(checker, arg, type_param, site)
    return True


def _type_parameter_sites(checker: 'BorrowChecker', node: e.Call,
                          callee: Callee) -> dict[int, TypeParameterSite]:
    """The parameters of the callee whose written type binds a type parameter, by argument
    index (`RECEIVER_POSITION` for the receiver). A function value has the types of its
    function type as written."""
    if isinstance(callee, Indirect):
        called = deref_type(read_type(checker, callee.value))
        return {position: TypeParameterSite(position, "", ty, None, None)
                for position, ty in enumerate(getattr(called, "param_types", ()))
                if bound_type_parameter(ty) is not None}
    return {site.position: site for site in checker.answers().type_parameters_of(node.shir_id)}


def _errors_offered(checker: 'BorrowChecker') -> int:
    return sum(checker.reporter.errors_offered.values())


def _taken_operand(checker: 'BorrowChecker', value: e.ShirExpr, mark: int,
                   lent_taken: Mapping[ShirId, e.ShirExpr]) -> ReadOperand:
    """An operand that the call takes. A lent iterator that no `let` names is a view of its
    owners, which the callee walks, so a change of an owner reaches it (#1637)."""
    return ReadOperand(value, mark, not copied_at_its_position(checker, value),
                       taken=value.shir_id not in lent_taken or isinstance(value, e.LocalRef))


def _taken_lent_iterators(checker: 'BorrowChecker', node: e.Call, callee: Callee,
                          conventions: Sequence[Optional[Convention]]
                          ) -> dict[ShirId, e.ShirExpr]:
    """The lent iterators that the call takes at a `nom Iterator@(T)` parameter or receiver.
    The callee walks the storage of their owners after the arguments ran."""
    positions = checker.answers().lent_positions_of(node.shir_id)
    taken = [arg.value for position, (arg, convention) in enumerate(
                 zip(node.args, conventions, strict=True))
             if convention is Convention.OWNED and position in positions]
    if (isinstance(callee, Method) and callee.receiver is Convention.OWNED
            and _lent_receiver(checker, callee)):
        taken.append(callee.recv)
    return {value.shir_id: value for value in taken
            if is_lent(checker, value)}


def _written_operands(node: e.Call, callee: Callee,
                      modes: Sequence[Optional[BorrowMode]]) -> list[e.ShirExpr]:
    """The places that the callee writes: each `poke` argument, and the receiver of a
    `poke self` method."""
    receiver = _receiver_of(callee, Convention.INOUT) if isinstance(callee, Method) else None
    return ([] if receiver is None else [receiver]) + [
        arg.value for arg, mode in zip(node.args, modes, strict=True)
        if mode is BorrowMode.POKE]


def _changed_by_a_later_part(checker: 'BorrowChecker', parts: LaterParts, end: int,
                             own: set[int]) -> set[ShirId]:
    """The operands whose first change before `end` is not one of the `own` changes (the
    `peek` and `poke` arguments of the call itself): a later part made it, and it ended
    before the call runs."""
    found = ((operand, _first_change(checker, operand, parts.changes[operand.mark:end]))
             for operand in parts.operands)
    return {operand.value.shir_id for operand, first in found
            if first is not None and id(first.change) not in own}


def check_method_receiver(checker: 'BorrowChecker', node: e.Call, callee: Method,
                          conflicts: set[ShirId],
                          later_parts: set[ShirId] = frozenset()) -> bool:
    """The borrow of the receiver of an extension method, by the convention of its `self`
    (ir.md 8.3), after the borrows of the arguments. `check_call` read the receiver before
    the arguments: a use after a move is CE2405 there. A plain `self` is the shared
    borrow of an unmarked argument, and a `peek self` a `peek` of its owner, until the call
    returns (`end_receiver_borrow`), so a marked argument of the same call conflicts with it,
    and no other part of the statement does. A `poke self` writes its receiver
    (`_write_receiver`). A `nom self` receiver is taken after the arguments
    (`take_receiver`). True when the call changes the owner of its receiver: a `poke self`
    that the pass did not refuse. A shared borrow that conflicts (CE2407) puts the receiver
    in `conflicts`. A receiver in `later_parts` takes no shared borrow (`_check_call`).
    """
    receiver = callee.recv
    if receiver.shir_id in later_parts and callee.receiver in (Convention.GUARANTEED,
                                                               Convention.IN_GUARANTEED):
        return False
    if callee.receiver is Convention.GUARANTEED:
        if register_implicit_borrow(checker, receiver, receiver_of=node.shir_id):
            conflicts.add(receiver.shir_id)
    elif callee.receiver is Convention.IN_GUARANTEED:
        if borrow_receiver_place(checker, receiver, node.shir_id, is_poke=False):
            conflicts.add(receiver.shir_id)
    elif callee.receiver is Convention.INOUT:
        return _write_receiver(checker, node, callee, conflicts)
    return False


def _write_receiver(checker: 'BorrowChecker', node: e.Call, callee: Method,
                    conflicts: set[ShirId]) -> bool:
    """A `poke self` receiver: the call writes the place of its receiver (#327).

    A `poke` of a constant is CE2400. A receiver that does not reach the storage of a
    local, or that reaches it through a read-only name, is refused by the one gate of a
    write (`reject_readonly_write`, CE2429 for a temporary). Else the receiver takes the
    exclusive borrow of its owner for the statement; a conflict (CE2403, CE2407) puts the
    receiver in `conflicts`: that is the one error, and the call changes nothing. True when
    nothing refuses the write.
    """
    receiver = callee.recv
    if borrow_of_constant(checker, receiver, BorrowMode.POKE):
        return False
    what = f"call `.{_method_name(checker, callee)}()`"
    owner = owner_of(checker, receiver)
    if reject_readonly_write(checker, owner, node.loc, what, receiver=receiver):
        return False
    if borrow_receiver_place(checker, receiver, node.shir_id, is_poke=True):
        conflicts.add(receiver.shir_id)
        return False
    return True


def _change_receiver_owner(checker: 'BorrowChecker', node: e.Call, callee: Method) -> None:
    """The change of a `poke self` call: each `let`-borrow of the owner of the receiver is
    invalidated, after the arguments are read. A borrowed argument that reads one is read
    while the change runs (`reject_borrow_read_by_the_change`)."""
    what = f"call `.{_method_name(checker, callee)}()`"
    check_owner_not_borrowed(checker, owner_of(checker, callee.recv), node.loc, what,
                             place=callee.recv, call=node.shir_id)


def take_receiver(checker: 'BorrowChecker', node: e.Call, receiver: e.ShirExpr,
                  method: str, taken: StatementTakes) -> None:
    """A `nom self` receiver is a consuming use of what the method was called on.

    The mode is a fact of the declaration, so nothing at the call says `nom`, and the
    diagnostic names the method (ruling R27): a later use is CE2435. The name is recorded
    on the state only when this call is the move: a receiver that an earlier move took
    keeps the facts of that move. `taken` holds what the arguments of the call moved
    (`consume_once`).
    """
    state = (checker.borrow_state.get(receiver.local)
             if isinstance(receiver, e.LocalRef) else None)
    already_moved = state is not None and state.is_moved
    arguments = _arguments_text(checker, [arg.value for arg in node.args])
    consume_once(checker, receiver, False, taken,
                 CopyUse(f"call '{method}' on the copy", f".{method}({arguments})"))
    if state is not None and state.is_moved and not already_moved:
        state.consumed_by_method = method


def _take_builtin_receiver(checker: 'BorrowChecker', node: e.Call, callee: Builtin,
                           taken: StatementTakes) -> None:
    """The `Owned` receiver of a built-in method that declares `nom self` (`map_err`,
    `or_err`; docs/design/ir.md 8.3) is taken as the receiver of a `nom self` extension
    method is (`take_receiver`): a borrowed owning `Result` under `map_err` is CE2411 with
    the help `r.clone().map_err(f)`. A borrowed owning `Maybe` under `or_err` is read
    through (`read_through_receiver`): the receiver is a borrowed view with no error, its
    `REJECT` row is on the receiver, and the call stands only as the operand of a `??`
    (CE2522)."""
    receiver = callee.recv
    if take_lent_iterator(checker, callee, receiver, taken):
        return
    if read_through_receiver(checker, node) is None:
        take_receiver(checker, node, receiver, callee.method.name, taken)
        return
    decide(checker, receiver, Provenance.BORROWED, TypeClass.MOVE)
    if node.shir_id in checker.try_operands:
        return
    spelled_receiver = spelled(checker, receiver)
    name = callee.method.name
    checker.err.emit_with(er.ERR.CE2522, node.loc,
                          maybe=display_type(deref_type(read_type(checker, receiver)))) \
        .help(f"put the call under '??': `{spelled_receiver}.{name}(...)??`, or take an "
              f"owned copy first: `{spelled_receiver}.clone().{name}(...)`").emit()


def _lent_receiver(checker: 'BorrowChecker', callee: Method) -> bool:
    """Does the `nom self` receiver of an iterator extension take a lent iterator? Only an
    `Iterator@(...)` target gives a receiver an iterator type, so the type is the written
    target (`holds_lent_iterator`)."""
    receiver_type = deref_type(checker.answers().type_of(callee.recv.shir_id))
    return holds_lent_iterator(receiver_type, consumes=True)


def _method_name(checker: 'BorrowChecker', callee: Method) -> str:
    """The name of the method that a `Method` callee names (`<type>.<method>`)."""
    return checker.decl_name(callee.decl).rpartition(".")[2]


def _check_builtin_receiver(checker: 'BorrowChecker', callee: Builtin) -> bool:
    """The receiver of a built-in method call: a read of its place. True when the call
    writes it.

    A `Guaranteed` receiver (`receiver_convention`, docs/design/ir.md 8.3) is read and
    stays the owner of its value. An `Inout` receiver (a method of an array that changes
    the array) is read too, and the call writes it after its arguments
    (`_write_builtin_receiver`). An `Owned` receiver (a `nom self` method: `map_err`,
    `or_err`) is read too, and the call takes it after its arguments
    (`_take_builtin_receiver`).
    """
    convention = receiver_convention(callee.method)
    arms.check(checker, callee.recv)
    return convention is Convention.INOUT


def _write_builtin_receiver(checker: 'BorrowChecker', node: e.Call,
                            callee: Builtin) -> set[ShirId]:
    """A built-in method that changes its receiver writes the place of the receiver, after
    its arguments are read (docs/design/ir.md 8.3).

    A receiver that does not reach the storage of a local, or that reaches it through a
    read-only name, is refused by the one gate of a write (`reject_readonly_write`: CE2408,
    CE2422, CE2426, CE2429, ...). Else each `let`-borrow of its owner is invalidated: a
    read of one after the change is CE2412. A bulk copy may not read the array that it
    grows (`reject_self_aliasing_copy`), and a refill may not read a slot of an owning
    array that it refills (`reject_refill_from_own_slot`). Answers the argument that
    either refuses (CE2430).
    """
    receiver = callee.recv
    name = callee.method.name
    what = f"call `.{name}()`"
    owner = owner_of(checker, receiver)
    if reject_readonly_write(checker, owner, node.loc, what, receiver=receiver):
        checker.refused_writes.add(node.shir_id)
    else:
        check_owner_not_borrowed(checker, owner, node.loc, what, place=receiver,
                                 moves_storage=effect_of(name).moves_storage)
        _hold_viewed_receiver(checker, node, receiver)
    if (reject_self_aliasing_copy(checker, node, callee)
            or reject_refill_from_own_slot(checker, node, callee)):
        return {node.args[0].value.shir_id}
    return set()


def _hold_viewed_receiver(checker: 'BorrowChecker', node: e.Call,
                          receiver: e.ShirExpr) -> None:
    """The answer of `it.next()` over a lent item views the iterator when the iterator owns
    storage (iteration.md ruling 12, `item_borrows_iterator`): the call keeps the exclusive
    borrow of the iterator for the statement, as a `poke self` call does, so a second
    `next()` in the statement is CE2403. Else the answer views the owners only, and the
    call keeps none. SLIR reads the same answer from its row."""
    from .iterators import item_borrows_iterator
    if checker.answers().sources_of(node.shir_id) is None:
        return
    viewed = item_borrows_iterator(checker, receiver)
    if not checker.discovery_rounds:
        checker.table().record_item_views_iterator(node.shir_id, viewed)
    if viewed:
        borrow_receiver_place(checker, receiver, node.shir_id, is_poke=True)


def reject_self_aliasing_copy(checker: 'BorrowChecker', node: e.Call, callee: Builtin) -> bool:
    """CE2430: a bulk write may not read the array it is writing. True when it refuses.

    Growing the destination may REALLOCATE its buffer, which leaves the source pointer
    dangling in the middle of the copy. The check compares PLACES rather than values,
    because `b.items.extend(b.items)` aliases exactly as `a.extend(a)` does, and a slice
    reads the storage of its array (`a.extend(a[0..2])`).
    """
    if not effect_of(callee.method.name).bulk_writes or not node.args:
        return False
    place = _place_of(callee.recv)
    source = node.args[0].value
    if place is None or place != _place_of(_viewed_array(source)):
        return False
    checker.err.emit(er.ERR.CE2430, source.loc, name=spelled(checker, source),
                     target=spelled(checker, callee.recv))
    return True


def _viewed_array(value: e.ShirExpr) -> e.ShirExpr:
    """The array a slice views: `a[0..2]` reads the storage of `a` (docs/design/slices.md).

    Only slice steps are seen through; an element step names no storage a second
    expression can share.
    """
    walked = walk_place(value, Step.INDEX)
    if walked.node is not None and all(isinstance(step, e.Slice) for step in walked.path):
        return walked.node
    return value


def _place_of(value: e.ShirExpr) -> Optional[tuple]:
    """The storage that a value names: its root local and the name of each field, or None
    when it names none. A call result, a literal and an element name no storage that a
    second expression can share. The root of a `var` is its declaration."""
    walked = walk_place(value, Step.MEMBER)
    root = walked.node.decl if isinstance(walked.node, e.StorageRef) else walked.local
    if root is None:
        return None
    return (root, *(step.name for step in reversed(walked.path)))


def _held_in_a_region(value: e.ShirExpr) -> bool:
    """Is `value` a temporary that SLIR holds to the end of the call, in a view local in a
    region over its owners when it is a view (a slice, a view call, a `??`)? A place of
    the program (`NAMED_PLACES`) is read when the call starts, before the call writes its
    receiver. A constant is no view, and the view rule passes it by."""
    return not isinstance(value, NAMED_PLACES)


def _written_borrow(arg: e.Arg, convention: Optional[Convention]) -> Optional[BorrowMode]:
    """The mode of the borrow that an argument takes for the statement, or None when it
    takes none: its written `peek` or `poke` marker, else a by-address convention. A marked
    argument of `print` and `println` has the `Guaranteed` convention and borrows as it is
    written."""
    if arg.marker in BY_ADDRESS:
        return BY_ADDRESS[arg.marker]
    return BY_ADDRESS.get(convention)


def _convention_of(checker: 'BorrowChecker', node: e.Call,
                   position: int) -> Optional[Convention]:
    """The convention of an argument. In a body with an error of typecheck, an argument with
    no convention is unknown (None): it borrows as its marker is written, and it takes no
    convention (docs/design/ir.md 7.9). A bloom that typecheck did not refuse is
    `Guaranteed`."""
    convention = checker.answers().convention_of(node.shir_id, position)
    if convention is None and not checker.typecheck_failed:
        er.raise_internal_error(
            "CE0000", span=node.loc,
            detail=f"the typecheck pass gave the argument {position + 1} of a call no "
                   f"convention")
    return convention


def apply_convention(checker: 'BorrowChecker', value: e.ShirExpr,
                     convention: Optional[Convention]) -> bool:
    """Apply the convention of ONE argument to its value.

    An `Owned` argument is a consuming use. A `Guaranteed` argument is the implicit
    shared borrow of an unmarked argument. An `InGuaranteed` and an `Inout` argument took
    their borrow when they were read. True when the shared borrow conflicts (CE2407).
    """
    if convention is Convention.OWNED:
        consume(checker, value)
    elif convention is Convention.GUARANTEED:
        return register_implicit_borrow(checker, value)
    return False


def check_interp(checker: 'BorrowChecker', node: e.Interp) -> None:
    """An interpolation is one call of the intrinsic `interp` with a `Guaranteed` operand
    for each hole (docs/design/ir.md 8.9): it reads each hole when it joins the holes,
    after every hole ran. So each hole is read in the written order, and then a view in a
    hole whose owner a later hole changed is read after the change: CE2412 (#1404). A
    binding has its own check (`reject_borrow_read_by_the_change`). A view that no `let`
    names (an element, a field, a get-out) ends at the join, so the change of an owner that
    a later hole logs is the fault (`report_changes_before_the_end`).

    A hole that is unknown (`reads.unknown`) is read through its own arm, and the join does
    not read it, so the known holes keep their checks beside a hole with an error (#1463)."""
    holes = [part for part in node.parts if not isinstance(part, str)]
    known = [hole for hole in holes if not unknown(checker, hole)]
    unchanged = unchanged_borrowed_roots(checker, known)
    with logged_changes(checker) as changes:
        parts = LaterParts(checker, changes, at_the_join=True)
        for hole in holes:
            arms.check(checker, hole)
            if not unknown(checker, hole):
                parts.add(ReadOperand(hole, len(changes)))
        reported = reject_borrow_read_by_the_change(checker, known, unchanged,
                                                    at_the_join=True)
        parts.report(lambda operand: changes[operand.mark:], reported)


@contextmanager
def logged_changes(checker: 'BorrowChecker') -> Iterator[list[OwnerChange]]:
    """The log of each change of an owner while an expression reads its parts: the log of
    the outer expression when there is one, so a change in a part of a part is a change of
    the whole expression too. The outermost log also holds the reports of the log
    (`report_changes_before_the_end`) and gives them at its end, so a change that two
    frames find is one diagnostic (#1458). The walk that ends after an error
    (`AfterAnError`) gives them too; an internal error does not."""
    if checker.owner_changes is not None:
        yield checker.owner_changes
        return
    changes: list[OwnerChange] = []
    reports: dict[int, ChangeReport] = {}
    checker.owner_changes, checker.change_reports = changes, reports
    try:
        yield changes
    except AfterAnError:
        _emit_reports(checker, reports)
        raise
    finally:
        checker.owner_changes = checker.change_reports = None
    _emit_reports(checker, reports)


def read_in_order(checker: 'BorrowChecker', values: Sequence[e.ShirExpr],
                  reader: Callable[[], str],
                  read: Optional[Callable[['BorrowChecker', e.ShirExpr], None]] = None,
                  *, late: Callable[[e.ShirExpr], bool] = lambda _value: False,
                  written: frozenset[ShirId] = frozenset()) -> None:
    """Read `values` with `read`, from left to right: the base of an index or a slice and
    then its index or bounds, the value of a repeat and then its count, the two operands of
    an operator, the parts of a tuple literal that a match reads. The expression reads each
    value that owns, or that views what owns, where it is, at its end. So a later value that
    changes an owner of it is CE2412, and one that moves it is CE2401: the place itself
    (#1408), the owner of a view that no `let` names (#1425), or the owner of a binding or a
    reference that the value reads (`reject_borrow_read_by_the_change`, #1609). A plain value
    is a copy taken at its position, unless it is `late` (`ReadOperand`). A plain value in
    `written` is a part that a `poke` binder points into: it is read where it is, and only a
    move of its owner or a change that frees its storage reaches it (`_moves_with_its_array`).
    `reader` gives the short spelling of the expression. `read` is `arms.check` when None."""
    in_place: list[tuple[e.ShirExpr, frozenset, frozenset[ShirId]]] = []
    with logged_changes(checker) as changes:
        parts = LaterParts(checker, changes, reader=reader)
        for value in values:
            (read or arms.check)(checker, value)
            at_the_end = late(value)
            plain = copied_at_its_position(checker, value)
            if at_the_end or not plain or value.shir_id in written:
                ids = frozenset({value.shir_id}) if at_the_end else frozenset()
                in_place.append((value, unchanged_borrowed_roots(checker, (value,), ids), ids))
                parts.add(ReadOperand(value, len(changes), written=plain and not at_the_end,
                                      late=at_the_end))
        reported: set[ShirId] = set()
        for value, unchanged, ids in in_place:
            reported |= reject_borrow_read_by_the_change(checker, (value,), unchanged,
                                                         after_the_change=True, late=ids)
        parts.report(lambda operand: [
            change for change in changes[operand.mark:] if change.is_move
            or not operand.written or _moves_with_its_array(checker, operand.value)], reported)


def _moves_with_its_array(checker: 'BorrowChecker', place: e.ShirExpr) -> bool:
    """Whether a change of the owner of `place` can free its storage: an element of a dynamic
    array. A field and an element of a fixed array stay in the storage of the owner."""
    return any(isinstance(step, e.Index)
               and not isinstance(deref_type(read_type(checker, step.base)), ArrayType)
               for step in walk_place(place, Step.MEMBER | Step.INDEX).path)


def call_spelling(checker: 'BorrowChecker', node: e.Call) -> str:
    """The short spelling of a call for a diagnostic: its text up to its first argument,
    then `...)`: `x.find(...)`."""
    head = None
    if node.args:
        start = node.loc
        first = node.args[0].marker_loc or node.args[0].value.loc
        if start is not None and first is not None:
            head = source_text(checker.source, Span(start.line, start.col,
                                                    first.line, first.col))
    if not head:
        return spelled(checker, node)
    return f"{head.rstrip()}...)"


def _read_receiver(callee: Callee) -> Optional[e.ShirExpr]:
    """The receiver that a call reads and does not write or take: a `Guaranteed` or an
    `InGuaranteed` receiver of a built-in or an extension method."""
    return (_receiver_of(callee, Convention.GUARANTEED)
            or _receiver_of(callee, Convention.IN_GUARANTEED))


def _receiver_of(callee: Callee, convention: Convention) -> Optional[e.ShirExpr]:
    """The receiver of a built-in or an extension method when it has `convention`."""
    if isinstance(callee, Builtin):
        own: Optional[Convention] = receiver_convention(callee.method)
    elif isinstance(callee, Method):
        own = callee.receiver
    else:
        return None
    return callee.recv if own is convention else None


class _Finding(NamedTuple):
    """The first change of `later` that reaches an operand (`_first_change`). `view` is
    the state of a view that no `let` names, or None for a place that the operand reads
    where it is."""
    change: OwnerChange
    view: Optional[BorrowState] = None


class ChangedRead(NamedTuple):
    """A read that a change reaches. `view` is the state of the borrow that the change ended,
    or None for a place. The reader is None for a hole of an interpolation, else the short
    spelling of the call, index, slice or repeat. `during` is a read of the call that makes
    the change. `operand` is None for a binding."""
    span: Optional[Span]
    change: OwnerChange
    view: Optional[BorrowState]
    reader: Optional[str]
    during: bool = False
    operand: Optional[ReadOperand] = None


def report_changes_before_the_end(checker: 'BorrowChecker',
                                  reads: Sequence[tuple[ReadOperand, Sequence[OwnerChange]]],
                                  *, at_the_join: bool = False,
                                  reader: Callable[[], str] = lambda: "") -> set[ShirId]:
    """Report each operand of `reads` that the first change of its `later` changes before
    the end of its call, join, index, slice or repeat (`_first_change`). A binding has its own
    check, and its report goes to the same log (`report_ended_binding`). One change is one
    fault: it gives one diagnostic, with a note at each operand that it reaches, of each kind
    (#1443, #1640), in each frame that shares the log (#1458). The report waits for the end of
    the log (`logged_changes`). `at_the_join` is a hole of an interpolation; `reader` gives the
    short spelling of any other reader. Answers the operands that it reported."""
    reported: set[ShirId] = set()
    for operand, later in reads:
        found = _first_change(checker, operand, later)
        if found is not None:
            add_changed_read(checker, ChangedRead(
                operand.value.loc, found.change, found.view, None if at_the_join else reader(),
                operand.by_the_body, operand))
            reported.add(operand.value.shir_id)
    return reported


def report_ended_binding(checker: 'BorrowChecker', span: Optional[Span], state: BorrowState, *,
                         by_the_change: bool = False, at_the_join: bool = False) -> None:
    """CE2412 for a use at `span` of the binding `state`, whose owner changed: one more read
    of the change when the open expression made it, else a diagnostic of its own."""
    logged = report_of(checker, state.invalidated_by.owner, state.invalidated_at)
    if logged is None:
        emit_change(checker, state.invalidated_at, [ended_borrow_fault(
            checker, span, state, by_the_change=by_the_change, at_the_join=at_the_join)])
    else:
        add_changed_read(checker, ChangedRead(span, logged[0], replace(state),
                                              None if at_the_join else "", by_the_change))
    settle_ended_binding(checker, state)


def add_changed_read(checker: 'BorrowChecker', read: ChangedRead) -> None:
    """Keep `read` in the open log, with the other reads of its change."""
    checker.change_reports.setdefault(read.change.fault, ChangeReport()).reads.append(read)


def _emit_reports(checker: 'BorrowChecker', reports: Mapping[int, ChangeReport]) -> None:
    """One diagnostic for each change that reaches a read, with the notes in the source order.
    The first read gives the code, the message and the help. The changes that a write through
    a `poke` reference makes behind it are one fault with the write. A use after a move is a
    diagnostic of its own only when the move reaches no read."""
    for report in reports.values():
        if not report.reads:
            for emit in report.uses_after_move:
                emit()
            continue
        reads = sorted(report.reads, key=lambda read: _position(read.span))
        after = ("the interpolation" if all(read.reader is None for read in reads)
                 else "the statement")
        emit_change(checker, reads[0].change.span,
                    [_fault_of(checker, read, after) for read in reads])


def _fault_of(checker: 'BorrowChecker', read: ChangedRead, after: str) -> ReadFault:
    if read.view is not None:
        return ended_borrow_fault(checker, read.span, read.view, by_the_change=read.during,
                                  at_the_join=read.reader is None)
    operand = read.operand
    if read.during:
        return change_during_the_call_fault(checker, operand.value, read.reader, read.change,
                                            written=operand.written)
    return changed_place_fault(checker, operand.value, read.reader, read.change, after=after,
                               written=operand.written, taken=operand.taken)


def _position(span: Optional[Span]) -> tuple[int, int]:
    return (0, 0) if span is None else (span.line, span.col)


def _first_change(checker: 'BorrowChecker', operand: ReadOperand,
                  later: Sequence[OwnerChange]) -> Optional[_Finding]:
    """The first change in `later` of an owner of `operand`, when the operand is a view
    that no `let` names (a read through an owner whose value owns): the view ends at the
    end of the call, the join, the index, the slice or the repeat that consumes it, and
    `later` are the changes before that end (docs/design/ir.md 7.9). A binding has its own
    check (`reject_borrow_read_by_the_change`).

    A place operand that the call, the join, the index, the slice or the repeat reads
    where it is (`in_place`) is read at its end too, so a later operand that changes the
    place is CE2412, and one that moves it is CE2401 (#1408). A `taken` operand moves
    into the callee at the end, so only a later move reaches it: a later `poke` is the
    borrow that the move meets (CE2401 at the take).

    An `Inout` receiver (`written`) is written where it is, when the call runs, so a later
    operand that moves its owner is CE2401. One that changes its owner is CE2412 when the
    receiver is an element or a field: its address goes with the owner (#1406). A change
    of a bare local or `var` keeps its address and stays legal.

    A change reaches an operand only when their field paths under the owner overlap
    (`OwnerChange.reaches`): a write of a sibling field is no change of the operand. The
    answer of a call with a `peek` return reads the places of its operands (`loans_of`)."""
    value, written = operand.value, operand.written
    if operand.moves_only:
        later = [change for change in later if change.is_move]
    if not later:
        return None
    a_place = written or _reads_a_place(checker, value)
    if a_place or operand.taken:
        if not (a_place and operand.in_place):
            return None
        owner = owner_of(checker, value)
        path = place_of(checker, value).fields
        keeps_address = (written and not operand.by_the_body
                         and isinstance(value, (e.LocalRef, e.StorageRef)))
        change = next((change for change in later if change.reaches(owner, path)
                       and (change.is_move or (not keeps_address and not operand.taken))),
                      None)
        return None if change is None else _Finding(change)
    if (isinstance(value, (e.LocalRef, e.StorageRef, e.ConstRef, e.Lit))
            or source_provenance(checker, value) is not Provenance.BORROWED
            or (source_class(checker, value) is not TypeClass.MOVE and not (
                operand.late and isinstance(value, (e.Field, e.Index))))):
        return None
    read = [place for place in _places_read(checker, value, operand.late)
            if not _is_a_binding(_arg_root(checker, place)[1])]
    places = [held for place in read for held in loans_of(checker, place)]
    owners = {held.owner for held in places}
    for change in later:
        paths = [held.place.steps for held in places if held.owner == change.owner] or [()]
        if change.owner in owners and any(change.reaches(change.owner, path) for path in paths):
            name = spelled(checker, value)
            return _Finding(change, BorrowState(name=name, var_type=read_type(checker, value),
                                                invalidated_at=change.span,
                                                invalidated_by=ChangeCause(change.owner, change.what)))
    return None


class LaterParts:
    """The operands that one call or one join reads where it is, at its end, and the
    changes that its later operands log (#1408)."""

    def __init__(self, checker: 'BorrowChecker', changes: list[OwnerChange], *,
                 at_the_join: bool = False, reader: Callable[[], str] = lambda: ""):
        self.checker = checker
        self.changes = changes
        self.at_the_join = at_the_join
        self.reader = reader
        self.operands: list[ReadOperand] = []
        self.reported: set[ShirId] = set()

    def add(self, operand: ReadOperand) -> None:
        self.operands.append(operand)

    def report(self, later_of: Callable[[ReadOperand], Sequence[OwnerChange]],
               skipped: set[ShirId] = frozenset()) -> None:
        """Report each operand that is not `skipped`, against the changes that `later_of`
        gives for it."""
        self.reported |= report_changes_before_the_end(
            self.checker,
            [(operand, later_of(operand)) for operand in self.operands
             if operand.value.shir_id not in skipped],
            at_the_join=self.at_the_join, reader=self.reader)


def _reads_a_place(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Whether `value` reads a place of a local or of a `var`: the name itself, or a field
    or an element of a plain type under it. A field or an element that owns is a view, and
    the view rule of `_first_change` covers it."""
    if isinstance(value, (e.LocalRef, e.StorageRef)):
        return True
    return (isinstance(value, (e.Field, e.Index))
            and isinstance(walk_place(value, Step.MEMBER | Step.INDEX).node,
                           (e.LocalRef, e.StorageRef))
            and checker.types.type_class(read_type(checker, value)) is TypeClass.PLAIN)


def copied_at_its_position(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Whether a `Guaranteed` operand of a call is a copy taken at its position: a value of
    a plain type. SLIR copies it before a later operand that can call runs
    (`slir/lower_aggregate.settled`), so a later change of its place does not reach it. A
    value that owns is read where it is, when the call runs."""
    return checker.types.type_class(read_type(checker, value)) is TypeClass.PLAIN


def _receiver_copied(checker: 'BorrowChecker', callee: Callee, receiver: e.ShirExpr) -> bool:
    """Whether the receiver that a call reads is a copy taken at its position: a
    `Guaranteed` receiver of a plain type of an extension method or of a contract call.
    SLIR reads any other built-in receiver where it is (`slir/lower_calls.receiver`)."""
    if isinstance(callee, Builtin):
        if (receiver_convention(callee.method) is not Convention.GUARANTEED
                or callee.method.family not in CONTRACT_FAMILIES):
            return False
    elif not isinstance(callee, Method) or callee.receiver is not Convention.GUARANTEED:
        return False
    return copied_at_its_position(checker, receiver)


def unchanged_borrowed_roots(checker: 'BorrowChecker',
                             values: Sequence[e.ShirExpr],
                             late: Collection[ShirId] = ()) -> frozenset:
    """The roots of the borrowed `values` (of a call, or the holes of an interpolation) that
    no change has invalidated yet. The answer of a call with a `peek` return has the roots of
    its sources (`_places_read`). `late` are the ones that are read at the end also when
    they are plain (`ReadOperand.late`).

    Taken at the ENTRY of the call or of the interpolation, before its values are read, so
    that `reject_borrow_read_by_the_change` can tell an invalidation that they made from an
    older one.
    """
    roots = (_arg_root(checker, place) for value in values
             for place in _places_read(checker, value, value.shir_id in late))
    return frozenset(local for local, state in roots
                     if local is not None and state is not None
                     and state.invalidated_at is None)


def reject_borrow_read_by_the_change(checker: 'BorrowChecker', values: Sequence[e.ShirExpr],
                                     unchanged: frozenset, *, at_the_join: bool = False,
                                     after_the_change: bool = False,
                                     late: Collection[ShirId] = ()) -> set[ShirId]:
    """CE2412: a borrowed value is read DURING the call that changes its owner, or when the
    interpolation joins its holes (`at_the_join`), after a later hole changed its owner, or at
    the end of another expression that reads its parts in order (`after_the_change`,
    `read_in_order`).

    Every argument of a call is live while the callee runs (#888, #920). The call changes
    an owner through a `poke` argument or a `nom` argument, and each of them invalidates
    every binding that reads out of that owner. A binding that is also a borrowed argument
    of that call, or that a view in such an argument reads, is used while the change runs,
    whatever the order of the arguments. A consumed argument has its own refusal (CE2411). A
    hole of an interpolation is read at the join, so the order of its holes does not matter
    either (#1404). Answers the values that it reported.
    """
    reported: set[ShirId] = set()
    for value in values:
        for place in _places_read(checker, value, value.shir_id in late):
            local, state = _arg_root(checker, place)
            # Only the invalidation THIS call made: an older one is the ordinary later use,
            # and a read after the change in the walk was already reported and cleared.
            if state is None or local not in unchanged or state.invalidated_at is None:
                continue
            report_ended_binding(checker, place.loc, state, at_the_join=at_the_join,
                                 by_the_change=not (at_the_join or after_the_change))
            reported.add(value.shir_id)
    return reported


def _places_read(checker: 'BorrowChecker', value: e.ShirExpr,
                 late: bool = False) -> tuple[e.ShirExpr, ...]:
    """The values whose storage `value` reads: the sources of the call with a `peek` return
    that it reads out of, the inputs of the iterator that it makes (`iterator_inputs`), and
    the same of each of them, else `value` itself. An answer of a plain type is a copy, and
    reads none. A plain part of an answer (`s.sleft(3)[0]`) is a copy taken at its position
    too, unless its reader is `late` (`ReadOperand`)."""
    call = borrowed_call(checker, value)
    if call is None:
        sources = iterator_inputs(checker, value)
        if not sources:
            return (value,)
    elif copied_at_its_position(checker, call) or (
            not late and copied_at_its_position(checker, value)):
        return ()
    else:
        sources = tuple(source for _, source in call_sources(checker.answers(), call))
    return tuple(place for source in sources for place in _places_read(checker, source))


def _is_a_binding(state: Optional[BorrowState]) -> bool:
    """Is `state` a `let`-borrow or a binder? A change of its owner invalidates it, so
    `reject_borrow_read_by_the_change` has the error."""
    return (state is not None and row_of(state).reads_a_borrow
            and not row_of(state).declared_as_a_borrow)


def _arg_root(checker: 'BorrowChecker',
              value: e.ShirExpr) -> tuple[Optional[LocalId], Optional[BorrowState]]:
    """The local an argument reads out of, and its borrow state."""
    local = owner_of(checker, value)
    if local is None:
        return None, None
    return local, checker.borrow_state.get(local)


def _borrowed_args(checker: 'BorrowChecker', node: e.Call, callee: Callee,
                   conventions: Sequence[Optional[Convention]],
                   lent_taken: Mapping[ShirId, e.ShirExpr]) -> list[e.ShirExpr]:
    """The values that a call uses without taking them: the receiver that it reads
    (`_read_receiver`), each argument with no written `poke`, each `poke` of a lent
    iterator, which reads the storage of its owners, and each receiver and argument that it
    writes through a `poke` reference, which points into the storage of its owner. A lent
    iterator that it takes is one too: the receiver of an adapter, and each of `lent_taken`.
    So is the function value that it calls."""
    receiver = _read_receiver(callee) or _kept_receiver(checker, node, callee)
    if receiver is None:
        receiver = _function_value(callee)
    if receiver is None and isinstance(callee, Method) and callee.recv.shir_id in lent_taken:
        receiver = callee.recv
    if receiver is None:
        written = _receiver_of(callee, Convention.INOUT)
        receiver = written if _through_a_reference(checker, written) else None
    return ([] if receiver is None else [receiver]) + [
        arg.value for arg, convention in zip(node.args, conventions, strict=True)
        if convention is not None and (
            convention.read_only and arg.marker is not Convention.INOUT
            or arg.value.shir_id in lent_taken
            or arg.marker is Convention.INOUT and (
                _lent_iterator(checker, arg.value)
                or _through_a_reference(checker, arg.value)))]


def _kept_receiver(checker: 'BorrowChecker', node: e.Call,
                   callee: Callee) -> Optional[e.ShirExpr]:
    """The `nom self` receiver of a built-in method that reads storage which an owner keeps: a
    lent iterator under an adapter, and a borrowed wrapper under `or_err`
    (`read_through_receiver`). The call reads it after the arguments ran, and so does its
    answer."""
    receiver = _receiver_of(callee, Convention.OWNED) if isinstance(callee, Builtin) else None
    if receiver is not None and (is_lent(checker, receiver)
                                 or read_through_receiver(checker, node) is not None):
        return receiver
    return None


def _function_value(callee: Callee) -> Optional[e.ShirExpr]:
    """The function value of an indirect call: the one place that reads it."""
    return callee.value if isinstance(callee, Indirect) else None


def _viewed_function(checker: 'BorrowChecker', callee: Callee) -> Optional[e.ShirExpr]:
    """The function value that a call reads out of the answer of a call with a `peek` return
    (`p.same().f(x)`). The call reads it after the arguments ran, as it reads a receiver."""
    function = _function_value(callee)
    if function is not None and borrowed_call(checker, function) is not None:
        return function
    return None


def _through_a_reference(checker: 'BorrowChecker', value: Optional[e.ShirExpr]) -> bool:
    """Is the root of `value` a `poke` reference?"""
    return value is not None and is_poke_reference(_arg_root(checker, value)[1])


def _lent_iterator(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Is `value` a name of a `let` that holds a lent iterator?"""
    _, state = _arg_root(checker, value)
    return state is not None and row_of(state).owns_value_and_borrows


def reject_refill_from_own_slot(checker: 'BorrowChecker', node: e.Call,
                                callee: Builtin) -> bool:
    """CE2430: a refill may not read a slot of the array it refills, when the slot owns.
    True when it refuses.

    The refill frees each slot before it stores the copy, so the slot that is the argument
    is freed and every later slot is copied from freed memory. A plain element is read by
    value and nothing aliases, so only an element type that owns a resource is refused.
    """
    if not effect_of(callee.method.name).refills or not node.args or checker.types.type_class(
            checker.types.element_type(read_type(checker, callee.recv))) is not TypeClass.MOVE:
        return False
    target = _slot_path(checker, callee.recv)
    source = _slot_path(checker, node.args[0].value)
    if target is None or source is None or source[:len(target)] != target:
        return False
    checker.err.emit(er.ERR.CE2430, node.args[0].value.loc,
                     name=spelled(checker, node.args[0].value),
                     target=spelled(checker, callee.recv))
    return True


def _slot_path(checker: 'BorrowChecker', value: e.ShirExpr) -> Optional[tuple]:
    """The storage that a value names, root first, with every slot read as ANY slot, on the
    one owner walk (`loans.read_walk`).

    Two index steps may name one slot, so an index and a container get-out both read as
    `ANY_SLOT`, and a place off a slot is judged as if it were off every slot. A slice, a
    string view method and a read-through `or_err` name the storage of their receiver.
    """
    def get_out(step: e.ShirExpr) -> bool:
        receiver = view_receiver(checker, step)
        return receiver is not None and string_view_receiver(checker, step) is None

    walked = read_walk(checker, value)
    if walked.local is None:
        return None
    return (walked.local, *(step.name if isinstance(step, e.Field) else ANY_SLOT
                            for step in reversed(walked.path)
                            if isinstance(step, (e.Field, e.Index)) or get_out(step)))


def _arguments_text(checker: 'BorrowChecker', args) -> str:
    """The arguments of a call as source text, or `...` when one has no short spelling."""
    texts = [spelled(checker, arg) for arg in args or ()]
    return "..." if "<expression>" in texts else ", ".join(texts)


def apply_destroy_effects(checker: 'BorrowChecker', node: e.Call, callee: Free) -> None:
    """Mark each argument the callee destroys through a `poke` parameter (#168).

    The summary of the `effects` pass is keyed by the written name of the function.
    """
    for index in checker.destroy_effects.get(checker.decl_name(callee.decl), ()):
        if index >= len(node.args):
            continue
        value = node.args[index].value
        if isinstance(value, e.LocalRef) and value.local in checker.borrow_state:
            checker.borrow_state[value.local].is_destroyed = True
