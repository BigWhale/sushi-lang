"""The change of a unit `var` by a body that runs inside this one (#1608).

This module names the bodies that a node runs, from the answers of typecheck. The summary
(`passes/var_changes.py`) gives their changes, and the pass writes them as the `var` rows of
the node (`OwnershipResults.var_changes_of`). The check of a view on SLIR reads the rows
(`slir/borrowck/`). The rule is in docs/design/unit-storage.md.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, Optional

from sushi_lang.semantics.generics.contracts import DISPLAY
from sushi_lang.semantics.generics.iterators import CONSUMERS, NEXT
from sushi_lang.semantics.method_effects import EFFECT_FAMILIES, ITERATOR_FAMILY, effect_of
from sushi_lang.semantics.passes.var_changes import (
    OPERATOR_CONTRACTS, FunctionCall, MethodCall, Target, ValueCall, VarChange, base_name,
    contracts_of_method)
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import (
    Builtin, Callee, Conversion, Free, Indirect, Intrinsic, Method, Static)
from sushi_lang.semantics.shir.loop_kind import IteratorValue, Protocol
from sushi_lang.semantics.shir.ownership import VarRow
from sushi_lang.semantics.conversions import CONVERSION_METHOD
from sushi_lang.semantics.shir.typeck import ResolvedCall
from sushi_lang.semantics.typesys import deref_type

from .reads import read_type

if TYPE_CHECKING:
    from sushi_lang.semantics.typesys import Type

    from . import BorrowChecker

_DISPLAY = frozenset({DISPLAY})
#: The expressions that can make a new value, which the statement drops when nothing takes it.
_NEW_VALUES = (e.Call, e.Try, e.Cast, e.StructInit, e.EnumInit, e.TupleInit, e.ArrayInit)


def change_by_the_call(checker: 'BorrowChecker', node: e.Call, callee: Callee) -> None:
    """The changes of the `var`s that the body of the callee makes."""
    if checker.var_changes.is_empty:
        return
    _change(checker, node, checker.var_changes.of(_bodies_of(checker, node, callee)))


def after_the_node(checker: 'BorrowChecker', node: object) -> None:
    """The bodies that the language calls for a node which is no call."""
    summary = checker.var_changes
    if isinstance(node, e.Binary) and node.op in OPERATOR_CONTRACTS:
        targets = _contracts(checker, OPERATOR_CONTRACTS[node.op], [read_type(checker, node.lhs)])
        _change(checker, node, summary.of(targets))
    elif isinstance(node, e.Interp):
        holes = [part for part in node.parts if not isinstance(part, str)]
        targets = _contracts(checker, _DISPLAY, [read_type(checker, hole) for hole in holes])
        _change(checker, node, summary.of(targets))
    elif (isinstance(node, e.Cast)
          and isinstance(checker.answers().conversion_of(node.shir_id), Conversion)):
        _change(checker, node, summary.of([MethodCall(CONVERSION_METHOD)]))


def change_by_the_walk(checker: 'BorrowChecker', node: s.Loop, iterable: e.ShirExpr) -> None:
    """Each round of a walk of a value calls a `next()`, or the functions of an iterator."""
    kind = checker.answers().loop_kind_of(node.shir_id)
    targets: list[Target] = []
    if isinstance(kind, Protocol):
        ty = deref_type(read_type(checker, iterable))
        targets = checker.var_changes.with_type_arguments([MethodCall(NEXT, base_name(ty))], [ty])
    elif isinstance(kind, IteratorValue):
        targets = _of_an_iterator(checker)
    _change(checker, iterable, checker.var_changes.of(targets))


def _bodies_of(checker: 'BorrowChecker', node: e.Call, callee: Callee) -> list[Target]:
    """Each body that the call runs. A C function calls none: Sushi gives no function to C
    (docs/ffi.md)."""
    summary = checker.var_changes
    resolved = checker.answers().callee_of(node.shir_id) or ResolvedCall(callee)
    types = [ty for arg in node.args
             if (ty := deref_type(read_type(checker, arg.value))) is not None]
    if isinstance(callee, Free):
        called: list[Target] = [FunctionCall(resolved.unit, _written_name(checker, node, callee))]
        return summary.with_type_arguments(called, (*resolved.type_args, *types))
    if isinstance(callee, (Method, Static)):
        owner = read_type(checker, callee.recv) if isinstance(callee, Method) else callee.ty
        name = checker.decl_name(callee.decl).rpartition(".")[2]
        called = [MethodCall(name, base_name(owner))]
        return summary.with_type_arguments(
            called, (deref_type(owner), *resolved.type_args, *types))
    if isinstance(callee, Indirect):
        return [ValueCall(len(node.args))]
    if isinstance(callee, Intrinsic):
        return _contracts(checker, _DISPLAY, types)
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
    found += _contracts(checker, contracts_of_method(method.name), (receiver, *arguments))
    if method.family == ITERATOR_FAMILY and (method.name == NEXT or method.name in CONSUMERS):
        found += _of_an_iterator(checker)
    elif method.name == "map_err":
        found.append(ValueCall())
    if method.family in EFFECT_FAMILIES and effect_of(method.name).drops_held:
        found += summary.drops_of(receiver)
    return found


def _of_an_iterator(checker: 'BorrowChecker') -> list[Target]:
    """An iterator hides its state, so each `next()` and each function value can run, with
    type arguments that no type here names."""
    return [*checker.var_changes.with_type_arguments([MethodCall(NEXT)], [None]), ValueCall()]


def _contracts(checker: 'BorrowChecker', perks: frozenset[str],
               types: Iterable[Optional[Type]]) -> list[Target]:
    """The contracts that a value of each type can run. A value with no type is a value with
    an error of typecheck, which adds no second fault."""
    return [target for ty in types if ty is not None
            for target in checker.var_changes.contracts_of(deref_type(ty), perks)]


def _written_name(checker: 'BorrowChecker', node: e.Call, callee: Free) -> str:
    """The name of the declaration. The callee of a template is an instance, so the source
    gives the name."""
    target = node.target
    if isinstance(target, e.Named) and isinstance(target.ref, e.LocalRef):
        return checker.name_of(target.ref.local)
    if isinstance(target, e.Named) and isinstance(target.ref, e.GlobalRef):
        return checker.decl_name(target.ref.decl).rpartition(".")[2]
    return checker.decl_name(callee.decl).rpartition(".")[2]


def _change(checker: 'BorrowChecker', node: e.ShirExpr, changes: tuple[VarChange, ...]) -> None:
    """Write `changes` as the `var` rows of `node`."""
    if changes:
        checker.table().record_var_changes(node.shir_id, tuple(
            VarRow(change.symbol, change.place.fields, change.moves_storage)
            for change in changes))
