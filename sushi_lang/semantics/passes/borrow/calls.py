"""Call sites: which convention each argument and the receiver have, and what that convention
does (docs/design/ir.md 7.9, 8.3). `check_call` is the arm of a call, and `check_interp` the arm
of an interpolation, which is one call of the intrinsic `interp`."""

from __future__ import annotations
from typing import Optional, Sequence, TYPE_CHECKING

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
    record_builtin_write, register_implicit_borrow)
from .iterators import (
    hold_owners_for_the_call, is_lent_name, settle_borrowed_iterator,
    settle_iterator_call, take_lent_iterator)
from .loans import (
    borrowed_call, is_lent, owner_of, owns_itself_and_borrows, read_walk)
from .callees import callee_of
from .consume import (
    consume, consume_argument, decide, read_through_receiver)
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
    """A call of any callee, with the convention that the `TypeckResults` row gives to each
    argument. The order of the reads, the borrows and the takes is in docs/design/ir.md 7.9. A
    callee that the typecheck pass does not record is an internal error."""
    callee = callee_of(checker, node)
    if not isinstance(callee, (Builtin, Indirect, Free, Intrinsic, Method, Static, Extern,
                               BuiltinStatic)):
        er.raise_internal_error(
            "CE0000", span=node.loc,
            detail=f"the typecheck pass gave the borrow pass a call with the callee "
                   f"{type(callee).__name__}, and it stops at that call first")
    _check_call(checker, node, callee)


def _check_call(checker: 'BorrowChecker', node: e.Call, callee: Callee) -> None:
    """The body of `check_call`. An operand that CE2430 refuses gets no second error. The call
    holds each owner of a lent iterator before it takes any operand, so a take of the owner by
    the same call is CE2401 in both orders."""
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
    for arg, convention, mode in zip(node.args, conventions, modes, strict=True):
        if (mode is None and convention is Convention.GUARANTEED
                and arg.value.shir_id not in refused_args):
            register_implicit_borrow(checker, arg.value, of_call=node.shir_id)
    for value in lent_taken.values():
        hold_owners_for_the_call(checker, value, node.shir_id)
    for arg, convention, mode in zip(node.args, conventions, modes, strict=True):
        if (mode is None and convention is Convention.OWNED
                and arg.value.shir_id not in refused_args
                and not take_lent_iterator(checker, callee, arg.value,
                                           lent_position=arg.value.shir_id in lent_taken)):
            consume_argument(checker, arg)
    if isinstance(callee, Method) and callee.receiver is Convention.OWNED:
        if not take_lent_iterator(checker, callee, callee.recv,
                                  lent_position=callee.recv.shir_id in lent_taken):
            take_receiver(checker, node, callee.recv, _method_name(checker, callee))
    elif isinstance(callee, Builtin) and receiver_convention(callee.method) is Convention.OWNED:
        _take_builtin_receiver(checker, node, callee)
    if writes_receiver:
        _write_builtin_receiver(checker, node, callee)
    var_calls.change_by_the_call(checker, node, callee)
    end_receiver_borrow(checker, node.shir_id)
    settle_borrowed_iterator(checker, node)
    settle_taken_iterators(checker, node, _errors_offered(checker) != offered)


def reject_borrowing_value_at_type_parameter(checker: 'BorrowChecker', arg: e.ShirExpr,
                                             written: Type, *,
                                             site: Optional[TypeParameterSite] = None) -> bool:
    """CE2449 at `arg` when `written`, the written type of its parameter, binds a type parameter
    of the callee and `arg` owns itself and borrows (`owns_itself_and_borrows`). Answers whether
    it refused. The rule is ruling 10 of docs/design/iteration.md, "A type parameter"."""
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
    """The borrow or the take of the receiver of an extension method, by the convention of its
    `self`, after the borrows of the arguments. `check_call` read the receiver before the
    arguments. The borrow of a read-only receiver ends when the call returns
    (`end_receiver_borrow`)."""
    receiver = callee.recv
    if callee.receiver is Convention.GUARANTEED:
        register_implicit_borrow(checker, receiver, receiver_of=node.shir_id)
    elif callee.receiver is Convention.IN_GUARANTEED:
        borrow_receiver_place(checker, receiver, node.shir_id, is_poke=False)
    elif callee.receiver is Convention.INOUT:
        _write_receiver(checker, node, callee)


def _write_receiver(checker: 'BorrowChecker', node: e.Call, callee: Method) -> None:
    """A `poke self` receiver: the call writes the place of its receiver, so the receiver passes
    the one gate of a write and takes the exclusive borrow of its owner for the statement. A
    `poke` of a constant is CE2400."""
    receiver = callee.recv
    if borrow_of_constant(checker, receiver, BorrowMode.POKE):
        return
    what = f"call `.{_method_name(checker, callee)}()`"
    owner = owner_of(checker, receiver)
    if reject_readonly_write(checker, owner, node.loc, what, receiver=receiver):
        return
    borrow_receiver_place(checker, receiver, node.shir_id, is_poke=True)


def take_receiver(checker: 'BorrowChecker', node: e.Call, receiver: e.ShirExpr,
                  method: str) -> None:
    """A `nom self` receiver is a consuming use of what the method was called on. Nothing at the
    call says `nom`, so the diagnostic of a later use names the method (CE2435)."""
    arguments = _arguments_text(checker, [arg.value for arg in node.args])
    consume(checker, receiver,
            CopyUse(f"call '{method}' on the copy", f".{method}({arguments})"))


def _take_builtin_receiver(checker: 'BorrowChecker', node: e.Call, callee: Builtin,
                           ) -> None:
    """The `Owned` receiver of a built-in method (`map_err`, `or_err`) is taken as the receiver
    of a `nom self` extension method is. A borrowed owning `Maybe` under `or_err` is read
    through (`read_through_receiver`): its `REJECT` row is no error (docs/design/ir.md 7.9)."""
    receiver = callee.recv
    if take_lent_iterator(checker, callee, receiver):
        return
    if read_through_receiver(checker, node) is None:
        take_receiver(checker, node, receiver, callee.method.name)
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
    """The receiver of a built-in method call: a read of its place, for each convention. True
    when the call writes it after its arguments (`_write_builtin_receiver`). The call takes an
    `Owned` one after its arguments too (`_take_builtin_receiver`)."""
    convention = receiver_convention(callee.method)
    arms.check(checker, callee.recv)
    return convention is Convention.INOUT


def _write_builtin_receiver(checker: 'BorrowChecker', node: e.Call, callee: Builtin) -> None:
    """A built-in method that changes its receiver writes the place of the receiver, after its
    arguments are read, through the one gate of a write (`reject_readonly_write`) and the two
    gates of CE2430. The statement keeps the write as a change of the place
    (`record_builtin_write`)."""
    receiver = callee.recv
    what = f"call `.{callee.method.name}()`"
    owner = owner_of(checker, receiver)
    if reject_readonly_write(checker, owner, node.loc, what, receiver=receiver):
        checker.refused_writes.add(node.shir_id)
    else:
        record_builtin_write(checker, receiver, node.shir_id)
        _hold_viewed_receiver(checker, node, receiver)
    if not reject_self_aliasing_copy(checker, node, callee):
        reject_refill_from_own_slot(checker, node, callee)


def _hold_viewed_receiver(checker: 'BorrowChecker', node: e.Call,
                          receiver: e.ShirExpr) -> None:
    """The answer of `it.next()` over a lent item views the iterator when the iterator owns
    storage (`item_borrows_iterator`): the call then keeps the exclusive borrow of the iterator
    for the statement, so a second `next()` in the statement is CE2403."""
    from .iterators import item_borrows_iterator
    if checker.answers().sources_of(node.shir_id) is None:
        return
    viewed = item_borrows_iterator(checker, receiver)
    if not checker.discovery_rounds:
        checker.table().record_item_views_iterator(node.shir_id, viewed)
    if viewed:
        borrow_receiver_place(checker, receiver, node.shir_id, is_poke=True)


def reject_self_aliasing_copy(checker: 'BorrowChecker', node: e.Call, callee: Builtin) -> bool:
    """CE2430: a bulk write may not read the array that it writes. True when it refuses. The
    check compares PLACES and not values: `b.items.extend(b.items)` aliases as `a.extend(a)`
    does, and `a.extend(a[0..2])` too (docs/design/array-representation.md)."""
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
    """The array that a slice views: `a` for `a[0..2]`. It crosses slice steps only: an element
    step names no storage that a second expression can share."""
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


def check_interp(checker: 'BorrowChecker', node: e.Interp) -> None:
    """An interpolation is one call of the intrinsic `interp` with a `Guaranteed` operand for
    each hole: it reads each hole in the written order, and then reads them all when it joins
    the holes. An unknown hole (`reads.unknown`) is read through its own arm."""
    for part in node.parts:
        if not isinstance(part, str):
            arms.check(checker, part)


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
                                callee: Builtin) -> None:
    """CE2430: a refill may not read a slot of the array that it refills, when the element owns
    a resource (docs/design/ir.md 7.9)."""
    if not effect_of(callee.method.name).refills or not node.args or checker.types.type_class(
            checker.types.element_type(read_type(checker, callee.recv))) is not TypeClass.MOVE:
        return
    target = _slot_path(checker, callee.recv)
    source = _slot_path(checker, node.args[0].value)
    if target is None or source is None or source[:len(target)] != target:
        return
    checker.err.emit(er.ERR.CE2430, node.args[0].value.loc,
                     name=spelled(checker, node.args[0].value),
                     target=spelled(checker, callee.recv))


def _slot_path(checker: 'BorrowChecker', value: e.ShirExpr) -> Optional[tuple]:
    """The storage that a value names, root first, on the one owner walk (`loans.read_walk`). An
    index and a container get-out both read as `ANY_SLOT`, because two of them can name one
    slot. A slice, a string view method and a read-through `or_err` name the storage of their
    receiver."""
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
