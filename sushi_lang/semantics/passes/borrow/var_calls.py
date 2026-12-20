"""The change of a unit `var` by a body that runs inside this one (#1608).

A call, an operator, an interpolation and a drop run a body that the walk does not enter. The
summary of the `effects` pass (`passes/var_changes.py`) gives the `var`s that the body can
change, and this module names the bodies from the answers of typecheck. Each change goes
through the seam of a write (`writes.check_place_not_borrowed`), so a view, a reference, a
binder and a walk end as for a write in this body. The change occurs DURING the call: an
operand that borrows the `var`, or that reads a view of it, is CE2412 at the call. An operand
that moves into the call, and a plain one that was copied, is independent of the `var`.

A program with no such change does no work here (`VarChangeSummary.is_empty`).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Iterable, Optional, Sequence

from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.iterators import CONSUMERS, NEXT
from sushi_lang.semantics.method_effects import EFFECT_FAMILIES, ITERATOR_FAMILY, effect_of
from sushi_lang.semantics.ownership import Provenance
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.passes.var_changes import (
    CALLS_NO_CONTRACT, COMPARISONS, FunctionCall, MethodCall, Target, ValueCall, VarChange,
    base_name, has_type_arguments)
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import (
    Builtin, Callee, Conversion, Free, Indirect, Intrinsic, Method, Static)
from sushi_lang.semantics.shir.loop_kind import IteratorValue, Protocol
from sushi_lang.semantics.conversions import CONVERSION_METHOD
from sushi_lang.semantics.shir.typeck import ResolvedCall
from sushi_lang.semantics.typesys import ReferenceType, deref_type

from . import calls
from .diagnostics import emit_change_of_read_place, spelled
from .iterators import lent_owners
from .reads import read_type
from .state import HeldPlace, OwnerChange
from .writes import check_place_not_borrowed

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId
    from sushi_lang.semantics.typesys import Type

    from . import BorrowChecker
    from .state import Owner

#: The expressions that can make a new value, which the statement drops when nothing takes it.
_NEW_VALUES = (e.Call, e.Try, e.Cast, e.StructInit, e.EnumInit, e.TupleInit, e.ArrayInit)


def lent_operands(checker: 'BorrowChecker', node: e.Call, callee: Callee
                  ) -> list[tuple[e.ShirExpr, tuple['Owner', ...]]]:
    """The lent iterators that the call takes, with their owners: the callee walks the
    storage of the owners. Read before the call takes them."""
    if checker.var_changes.is_empty:
        return []
    values = [arg.value for arg in node.args]
    if isinstance(callee, (Builtin, Method)):
        values.append(callee.recv)
    return [(value, owners) for value in values if (owners := lent_owners(checker, value))]


def change_by_the_call(checker: 'BorrowChecker', node: e.Call, callee: Callee,
                       operands: Sequence[e.ShirExpr],
                       lent: Sequence[tuple[e.ShirExpr, tuple['Owner', ...]]],
                       written: Sequence[e.ShirExpr]) -> None:
    """The changes of the `var`s that the body of the callee makes, after the call read its
    operands. `operands` are those that the call borrows, and `written` those that it
    writes."""
    if checker.var_changes.is_empty:
        return
    found = checker.var_changes.of(_bodies_of(checker, node, callee))
    _change(checker, node, f"call `{spelled(checker, node)}`", found, operands, lent, written,
            reader=lambda: calls.call_spelling(checker, node))


def after_the_node(checker: 'BorrowChecker', node: object) -> None:
    """The bodies that the language calls for a node which is no call, and the note of a new
    value that the end of the statement can drop."""
    summary = checker.var_changes
    if isinstance(node, e.Binary) and node.op in COMPARISONS:
        targets = _contracts(checker, [read_type(checker, node.lhs)])
        _change(checker, node, f"evaluate `{spelled(checker, node)}`", summary.of(targets),
                (node.lhs, node.rhs))
    elif isinstance(node, e.Interp):
        holes = [part for part in node.parts if not isinstance(part, str)]
        targets = _contracts(checker, [read_type(checker, hole) for hole in holes])
        _change(checker, node, "evaluate the interpolation", summary.of(targets), holes)
    elif (isinstance(node, e.Cast)
          and isinstance(checker.answers().conversion_of(node.shir_id), Conversion)):
        _change(checker, node, f"convert with `{spelled(checker, node)}`",
                summary.of([MethodCall(CONVERSION_METHOD)]))
    if isinstance(node, _NEW_VALUES) and _drops(checker, read_type(checker, node)):
        checker.new_values.append(node)


def change_by_the_walk(checker: 'BorrowChecker', node: s.Loop, iterable: e.ShirExpr) -> None:
    """Each round of a walk of a value calls a `next()`, or the functions of an iterator."""
    kind = checker.answers().loop_kind_of(node.shir_id)
    targets: list[Target] = []
    if isinstance(kind, Protocol):
        targets = [MethodCall(NEXT, base_name(read_type(checker, iterable)))]
    elif isinstance(kind, IteratorValue):
        targets = [MethodCall(NEXT), ValueCall()]
    _change(checker, iterable, f"walk `{spelled(checker, iterable)}`",
            checker.var_changes.of(targets))


def change_by_a_drop(checker: 'BorrowChecker', ty: Optional[Type], span: Optional[Span],
                     what: str) -> None:
    """A drop of a value of the type runs each `Drop` body in it."""
    _apply(checker, _drops(checker, ty), span, what)


def change_by_the_end_of_blocks(checker: 'BorrowChecker', first_block: int,
                                span: Optional[Span]) -> None:
    """The end of each block from `first_block` on drops the locals that still own a value."""
    if checker.var_changes.is_empty:
        return
    for block in reversed(checker.block_locals[first_block:]):
        for local in reversed(block):
            _drop_local(checker, local, span)


def _drop_local(checker: 'BorrowChecker', local: LocalId, span: Optional[Span]) -> None:
    state = checker.borrow_state.get(local)
    if (state is None or state.is_moved_on_every_path or state.is_borrow_param
            or state.is_destroyed or isinstance(state.var_type, ReferenceType)
            or (state.is_let_borrow or state.is_borrowed_binding) and not state.is_lent_iterator):
        return
    change_by_a_drop(checker, state.var_type, span, f"end the scope of '{state.name}'")


def drop_new_values(checker: 'BorrowChecker') -> None:
    """The end of a statement drops each new value that no position took."""
    values, taken = checker.new_values, checker.taken_values
    if not values:
        return
    from .consume import source_provenance
    checker.new_values, checker.taken_values = [], set()
    for value in values:
        if (value.shir_id not in taken
                and source_provenance(checker, value) is Provenance.FRESH):
            change_by_a_drop(checker, read_type(checker, value), value.loc,
                             f"evaluate `{spelled(checker, value)}`")


def _drops(checker: 'BorrowChecker', ty: Optional[Type]) -> tuple[VarChange, ...]:
    summary = checker.var_changes
    return () if summary.is_empty else summary.of(summary.drops_of(deref_type(ty)))


def _bodies_of(checker: 'BorrowChecker', node: e.Call, callee: Callee) -> list[Target]:
    """Each body that the call runs. A C function calls none: Sushi gives no function to C
    (docs/ffi.md)."""
    resolved = checker.answers().callee_of(node.shir_id) or ResolvedCall(callee)
    if isinstance(callee, Free):
        called: list[Target] = [FunctionCall(resolved.unit, _written_name(checker, node, callee))]
        return called + (_of_the_type_arguments(checker, node, callee, resolved.type_args)
                         if resolved.type_args else [])
    if isinstance(callee, (Method, Static)):
        owner = read_type(checker, callee.recv) if isinstance(callee, Method) else callee.ty
        name = checker.decl_name(callee.decl).rpartition(".")[2]
        called = [MethodCall(name, base_name(owner))]
        if resolved.type_args or has_type_arguments(deref_type(owner)):
            called += _of_the_type_arguments(checker, node, callee, resolved.type_args)
        return called
    if isinstance(callee, Indirect):
        return [ValueCall(len(node.args))]
    types = [read_type(checker, arg.value) for arg in node.args]
    if isinstance(callee, Intrinsic):
        return _contracts(checker, types)
    if not isinstance(callee, Builtin):
        return []
    return _of_a_builtin(checker, callee, types)


def _of_a_builtin(checker: 'BorrowChecker', callee: Builtin,
                  arguments: Iterable[Optional[Type]]) -> list[Target]:
    """A built-in method runs the contracts of what it compares, shows, hashes or clones, the
    function values and the `next()` of an iterator, and the `Drop` bodies of what it drops."""
    summary, method = checker.var_changes, callee.method
    receiver = deref_type(read_type(checker, callee.recv))
    found: list[Target] = []
    if method.name not in CALLS_NO_CONTRACT:
        found += _contracts(checker, (receiver, *arguments))
    if method.family == ITERATOR_FAMILY and (method.name == NEXT or method.name in CONSUMERS):
        found += [MethodCall(NEXT), ValueCall()]
    elif method.name == "map_err":
        found.append(ValueCall())
    if method.family in EFFECT_FAMILIES and effect_of(method.name).drops_held:
        found += summary.drops_of(receiver)
    return found


def _contracts(checker: 'BorrowChecker', types: Iterable[Optional[Type]]) -> list[Target]:
    """The contracts that a value of each type can run. A value with no type is a value with
    an error of typecheck, which adds no second fault."""
    return [target for ty in types if ty is not None
            for target in checker.var_changes.contracts_of(deref_type(ty))]


def _of_the_type_arguments(checker: 'BorrowChecker', node: e.Call, callee: Callee,
                           type_args: Iterable[Type]) -> list[Target]:
    """A template names no type argument, so its body has no `Drop` body of one in the
    summary: the types of the call give them. A borrowed value is not dropped."""
    types: list[Optional[Type]] = list(type_args)
    for position, arg in enumerate(node.args):
        convention = checker.answers().convention_of(node.shir_id, position)
        if convention in (Convention.OWNED, Convention.INOUT):
            types.append(read_type(checker, arg.value))
    if isinstance(callee, Method) and callee.receiver in (Convention.OWNED, Convention.INOUT):
        types.append(read_type(checker, callee.recv))
    return [target for ty in types for target in checker.var_changes.drops_of(deref_type(ty))]


def _written_name(checker: 'BorrowChecker', node: e.Call, callee: Free) -> str:
    """The name of the declaration. The callee of a template is an instance, so the source
    gives the name."""
    target = node.target
    if isinstance(target, e.Named) and isinstance(target.ref, e.LocalRef):
        return checker.name_of(target.ref.local)
    if isinstance(target, e.Named) and isinstance(target.ref, e.GlobalRef):
        return checker.decl_name(target.ref.decl).rpartition(".")[2]
    return checker.decl_name(callee.decl).rpartition(".")[2]


def _apply(checker: 'BorrowChecker', changes: Iterable[VarChange], span: Optional[Span],
           what: str) -> None:
    """Report each change of a `var` that this body names, as one fault."""
    fault = OwnerChange("", span, what)
    for change in changes:
        if change.symbol in checker.borrow_state:
            check_place_not_borrowed(checker, HeldPlace(change.symbol, change.place), span, what,
                                     moves_storage=change.moves_storage, through=fault)


def _change(checker: 'BorrowChecker', node: e.ShirExpr, what: str, changes: tuple[VarChange, ...],
            operands: Sequence[e.ShirExpr] = (),
            lent: Sequence[tuple[e.ShirExpr, tuple['Owner', ...]]] = (),
            written: Sequence[e.ShirExpr] = (), *,
            reader: Callable[[], str] = lambda: "") -> None:
    """Make `changes` while `operands` are read. One call is one fault: an operand that is a
    binding reports itself, and the other operands share one diagnostic."""
    if not changes:
        return
    with calls.logged_changes(checker) as log:
        unchanged = calls.unchanged_borrowed_roots(checker, (*operands, *written))
        mark = len(log)
        _apply(checker, changes, node.loc, what)
        calls.reject_borrow_read_by_the_change(checker, (*operands, *written), unchanged)
        made = log[mark:]
        calls.report_changes_before_the_end(
            checker,
            [(calls.ReadOperand(value, 0, not calls.copied_at_its_position(checker, value),
                                by_the_body=True), made) for value in operands]
            + [(calls.ReadOperand(value, 0, written=True, by_the_body=True), made)
               for value in written],
            reader=reader)
        for value, owners in lent:
            change = next((each for each in made if each.owner in owners), None)
            if change is not None:
                emit_change_of_read_place(checker, [(value, reader())], change, during=True)
                break
