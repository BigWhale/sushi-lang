"""Call sites: which convention each argument has, and what that convention does.

`check_call` is the arm of a SHIR call of a free function, of `print`/`println`, of a
built-in method whose receiver the receiver partition reads or writes, and of an extension
method or a static, with the conventions that the typecheck pass gave (docs/design/ir.md
8.3). `check_interp` is the arm of an interpolation, one call of the intrinsic `interp`.
The other helpers read the AST of a built-in method call and of a call through a
function field: the groups that check those calls port them to SHIR (Phase 3 to 5).
"""

from __future__ import annotations
from typing import Callable, Optional, Sequence, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.semantics.borrowed_return import RECEIVER_POSITION
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.lent_iterator_params import (
    TypeParameterSite, bound_type_parameter, holds_lent_iterator)
from sushi_lang.semantics.method_effects import (
    effect_of, receiver_convention)
from sushi_lang.semantics.ownership import Provenance, TypeClass
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.typesys import BorrowMode, Type, deref_type
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import (
    Builtin, BuiltinStatic, Callee, Extern, Free, Indirect, Intrinsic, Method, Static)

from . import arms, var_calls
from .borrowed_returns import settle_taken_iterators
from .borrows import (
    BY_ADDRESS, borrow_of_constant, borrow_receiver_place, check_borrow, end_receiver_borrow,
    register_implicit_borrow)
from .iterators import (
    hold_owners_for_the_call, is_lent_name, settle_borrowed_iterator,
    settle_iterator_call, take_lent_iterator)
from .loans import (
    borrowed_call, is_lent, owner_of, owns_itself_and_borrows, read_walk)
from .consume import (
    StatementTakes, consume, consume_once, decide, read_through_receiver)
from .diagnostics import (
    CopyUse, emit_borrowing_value_at_type_parameter, spelled)
from .reads import read_type, string_view_receiver, view_receiver
from .writes import reject_readonly_write
from .state import (
    ANY_SLOT)

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import ShirId

    from . import BorrowChecker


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
    owner is the second borrow (CE2407 at the receiver, as on `main`). A `nom self` receiver
    is taken, after the arguments, as an `Owned` argument is. Whether a change that the call
    makes reaches a live view is the check of a view on SLIR. The typecheck pass stops at every other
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
    _check_call(checker, node, callee)


def _check_call(checker: 'BorrowChecker', node: e.Call, callee: Callee) -> None:
    """The body of `check_call`. An operand that CE2430 refuses gets no second error. A
    lent iterator that the call takes walks its owners after the arguments ran: the call
    holds each owner before it takes any operand, so a take of the owner by the same call
    is CE2401 in both orders (#1637)."""
    offered = _errors_offered(checker)
    writes_receiver = False
    if isinstance(callee, Builtin):
        writes_receiver = _check_builtin_receiver(checker, callee)
    elif isinstance(callee, Indirect):
        arms.check(checker, callee.value)
    conventions = [_convention_of(checker, node, position)
                   for position in range(len(node.args))]
    lent_taken = _taken_lent_iterators(checker, node, callee, conventions)
    kept = _kept_receiver(checker, node, callee) or _viewed_function(checker, callee)
    sites = _type_parameter_sites(checker, node, callee)
    refused_args: set[ShirId] = set()
    if isinstance(callee, Method):
        arms.check(checker, callee.recv)
        site = sites.get(RECEIVER_POSITION)
        if site is not None:
            reject_borrowing_value_at_type_parameter(checker, callee.recv, site.written,
                                                     site=site)
    modes = [_written_borrow(arg, convention)
             for arg, convention in zip(node.args, conventions, strict=True)]
    for position, (arg, mode) in enumerate(zip(node.args, modes, strict=True)):
        errors = checker.err.errors
        if mode is None:
            arms.check(checker, arg.value)
        site = sites.get(position)
        if (site is not None and checker.err.errors == errors
                and reject_borrowing_value_at_type_parameter(checker, arg.value, site.written,
                                                             site=site)):
            refused_args.add(arg.value.shir_id)
            continue
        if mode is not None:
            check_borrow(checker, arg.value, mode, arg.marker_loc or arg.value.loc,
                         node.shir_id)
    if isinstance(callee, Method):
        check_method_receiver(checker, node, callee)
    if kept is not None and not is_lent_name(checker, kept):
        register_implicit_borrow(checker, kept, receiver_of=node.shir_id)
    if isinstance(callee, Builtin):
        settle_iterator_call(checker, node, callee)
    taken: StatementTakes = {}
    for arg, convention, mode in zip(node.args, conventions, modes, strict=True):
        if (mode is None and convention is not Convention.OWNED
                and arg.value.shir_id not in refused_args):
            apply_convention(checker, arg.value, convention, node.shir_id)
    for value in lent_taken.values():
        hold_owners_for_the_call(checker, value, node.shir_id)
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
    if writes_receiver:
        _write_builtin_receiver(checker, node, callee)
    var_calls.change_by_the_call(checker, node, callee)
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


def check_method_receiver(checker: 'BorrowChecker', node: e.Call, callee: Method) -> None:
    """The borrow of the receiver of an extension method, by the convention of its `self`
    (ir.md 8.3), after the borrows of the arguments. `check_call` read the receiver before
    the arguments: a use after a move is CE2405 there. A plain `self` is the shared
    borrow of an unmarked argument, and a `peek self` a `peek` of its owner, until the call
    returns (`end_receiver_borrow`), so a marked argument of the same call conflicts with it,
    and no other part of the statement does. A `poke self` writes its receiver
    (`_write_receiver`). A `nom self` receiver is taken after the arguments
    (`take_receiver`)."""
    receiver = callee.recv
    if callee.receiver is Convention.GUARANTEED:
        register_implicit_borrow(checker, receiver, receiver_of=node.shir_id)
    elif callee.receiver is Convention.IN_GUARANTEED:
        borrow_receiver_place(checker, receiver, node.shir_id, is_poke=False)
    elif callee.receiver is Convention.INOUT:
        _write_receiver(checker, node, callee)


def _write_receiver(checker: 'BorrowChecker', node: e.Call, callee: Method) -> None:
    """A `poke self` receiver: the call writes the place of its receiver (#327).

    A `poke` of a constant is CE2400. A receiver that does not reach the storage of a
    local, or that reaches it through a read-only name, is refused by the one gate of a
    write (`reject_readonly_write`, CE2429 for a temporary). Else the receiver takes the
    exclusive borrow of its owner for the statement (CE2403, CE2407 for a conflict).
    """
    receiver = callee.recv
    if borrow_of_constant(checker, receiver, BorrowMode.POKE):
        return
    what = f"call `.{_method_name(checker, callee)}()`"
    owner = owner_of(checker, receiver)
    if reject_readonly_write(checker, owner, node.loc, what, receiver=receiver):
        return
    borrow_receiver_place(checker, receiver, node.shir_id, is_poke=True)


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


def _write_builtin_receiver(checker: 'BorrowChecker', node: e.Call, callee: Builtin) -> None:
    """A built-in method that changes its receiver writes the place of the receiver, after
    its arguments are read (docs/design/ir.md 8.3).

    A receiver that does not reach the storage of a local, or that reaches it through a
    read-only name, is refused by the one gate of a write (`reject_readonly_write`: CE2408,
    CE2422, CE2426, CE2429, ...). A bulk copy may not read the array that it grows
    (`reject_self_aliasing_copy`), and a refill may not read a slot of an owning array that
    it refills (`reject_refill_from_own_slot`), CE2430.
    """
    receiver = callee.recv
    what = f"call `.{callee.method.name}()`"
    owner = owner_of(checker, receiver)
    if reject_readonly_write(checker, owner, node.loc, what, receiver=receiver):
        checker.refused_writes.add(node.shir_id)
    else:
        _hold_viewed_receiver(checker, node, receiver)
    if not reject_self_aliasing_copy(checker, node, callee):
        reject_refill_from_own_slot(checker, node, callee)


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
                     convention: Optional[Convention], call: Optional[ShirId] = None) -> bool:
    """Apply the convention of ONE argument to its value.

    An `Owned` argument is a consuming use. A `Guaranteed` argument is the implicit
    shared borrow of an unmarked argument. An `InGuaranteed` and an `Inout` argument took
    their borrow when they were read. True when the shared borrow conflicts (CE2407).
    """
    if convention is Convention.OWNED:
        consume(checker, value)
    elif convention is Convention.GUARANTEED:
        return register_implicit_borrow(checker, value, of_call=call)
    return False


def check_interp(checker: 'BorrowChecker', node: e.Interp) -> None:
    """An interpolation is one call of the intrinsic `interp` with a `Guaranteed` operand
    for each hole (docs/design/ir.md 8.9): it reads each hole in the written order, and then
    reads them all when it joins the holes. A view in a hole whose owner a later hole changed
    is the check of a view on SLIR (CE2412, #1404). A hole that is unknown (`reads.unknown`)
    is read through its own arm (#1463)."""
    for part in node.parts:
        if not isinstance(part, str):
            arms.check(checker, part)


def read_in_order(checker: 'BorrowChecker', values: Sequence[e.ShirExpr],
                  read: Optional[Callable[['BorrowChecker', e.ShirExpr], None]] = None) -> None:
    """Read `values` with `read`, from left to right: the base of an index or a slice and
    then its index or bounds, the value of a repeat and then its count, the two operands of
    an operator, the parts of a tuple literal that a match reads. A later value that changes
    an owner of an earlier one is the check of a view on SLIR (#1408, #1425, #1609). `read`
    is `arms.check` when None."""
    for value in values:
        (read or arms.check)(checker, value)


def _receiver_of(callee: Callee, convention: Convention) -> Optional[e.ShirExpr]:
    """The receiver of a built-in or an extension method when it has `convention`."""
    if isinstance(callee, Builtin):
        own: Optional[Convention] = receiver_convention(callee.method)
    elif isinstance(callee, Method):
        own = callee.receiver
    else:
        return None
    return callee.recv if own is convention else None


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
