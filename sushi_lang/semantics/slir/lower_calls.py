"""SHIR to SLIR: the arms of a call and of an interpolation (docs/design/ir.md 8.3, 8.9).

A call is ONE `Call` of its callee: the receiver of a method first, then each argument with
the convention of its typecheck row. `clone`, and `expect`, `realise` and `err` of a
`Result` or a `Maybe`, are no call (`lower_copies.py`), and `string.get` is no call either
(`lower_arrays.string_get`). `div_floor` and `rem_floor` of an integer have the checks
of `/` and `%` before the call (`lower_division.py`). A get-out whose answer owns
(`answers_view`) answers a view of its receiver, and a call with a `peek` return whose
answer owns answers a view of its source arguments (`lower_views.py`). At the root of a slice and
at the receiver of a call with a `peek` return, a plain answer of the two is such a view too
(`viewed_answer`). Each arm is a free function that takes the `Lowering` of `lower.py` first;
the tables of `lower.py` name them. This module reads `lower.py` for its types only.
"""
from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Optional

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import answered_item, answers_address, points_into
from sushi_lang.semantics.generics.name_mangling import method_symbol
from sushi_lang.semantics.generics.extension_targets import template_method_name
from sushi_lang.semantics.generics.perk_copies import template_base
from sushi_lang.semantics.generics.types import TypeParameter
from sushi_lang.semantics.generics.primitives import FLOOR_DIVISION_METHODS
from sushi_lang.semantics.generics.iterators import (
    ITERATOR_BASE, NEXT, answers_an_iterator, holds_an_iterator, is_lazy_adapter,
    produces_an_iterator)
from sushi_lang.semantics.method_effects import (
    CONTRACT_FAMILIES, ITERATOR_FAMILY, PRIMITIVE_FAMILY, answers_view, effect_of,
    is_string_get, maps_a_wrapper, receiver_convention)
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.body import TemplateCheck
from sushi_lang.semantics.shir.callee import (
    Builtin, BuiltinStatic, Callee, Extern, Free, Indirect, Intrinsic, Method, Static)
from sushi_lang.semantics.shir.ids import ShirId
from sushi_lang.semantics.shir.nodes import ShirNode
from sushi_lang.semantics.shir.typeck import ResolvedCall
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import lower_aggregate as agg
from sushi_lang.semantics.slir import lower_arrays as arrays
from sushi_lang.semantics.slir import lower_closures as closures
from sushi_lang.semantics.slir import lower_copies as copies
from sushi_lang.semantics.slir import lower_division as division
from sushi_lang.semantics.slir import lower_iterators as iters
from sushi_lang.semantics.slir import lower_variadic as variadic
from sushi_lang.semantics.slir import lower_views as views
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.function import STAGE
from sushi_lang.semantics.slir.lower_control import widen_index
from sushi_lang.semantics.slir.lower_generics import free_callee_name, unqualified
from sushi_lang.semantics.slir.lower_symbols import callee_symbol
from sushi_lang.semantics.slir.lower_values import CallValue, Value, ViewValue
from sushi_lang.semantics.slir.place_types import type_of_place
from sushi_lang.semantics.type_predicates import generic_base_of
from sushi_lang.semantics.typesys import BuiltinType, ReferenceType, Type, deref_type
from sushi_lang.semantics.unit_symbols import function_symbol

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.lower import Lowering


def call(low: Lowering, node: e.Call) -> Value:
    resolved = low.typeck.callee_of(node.shir_id)
    if resolved is None:
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="a call with no callee reached SLIR")
    if isinstance(resolved.callee, Builtin) and copies.lowers_inline(resolved.callee.method):
        return copies.lower(low, node, resolved.callee)
    if isinstance(resolved.callee, Builtin) and is_string_get(resolved.callee.method):
        return arrays.string_get(low, node, views.borrowed_wrapper(low, resolved.callee.recv)[0])
    if isinstance(resolved.callee, Builtin):
        method = resolved.callee.method
        if produces_an_iterator(method.family, method.name, len(node.args)):
            return iters.producer_value(low, node, resolved.callee)
        if is_lazy_adapter(method.family, method.name):
            return iters.adapter_value(low, node, resolved.callee)
    if isinstance(resolved.callee, BuiltinStatic) and is_iterator_static(resolved.callee):
        next_row = low.typeck.iterator_next_of(node.shir_id)
        if next_row is None:
            er.raise_internal_error("CE0000", span=node.loc,
                                    detail="an Iterator.new with no next() reached SLIR")
        return iters.new_value(low, node, next_row, callee(low, node, next_row))
    target = callee(low, node, resolved)
    if isinstance(target, st.Direct) and answers_address(
            low.typeck.sources_of(node.shir_id) is not None, low.type_of(node)):
        target = replace(target, answers_address=True)
    args = receiver(low, resolved.callee, node) + arguments(low, node, resolved)
    value = CallValue(target, _kept_sources(low, node, resolved.callee, args),
                      views.var_change_places(
                          low, low.answers.ownership.var_changes_of(node.shir_id), node.loc),
                      destroys_receiver=_destroys_receiver(low, resolved.callee))
    if isinstance(resolved.callee, Builtin) and divides(resolved.callee):
        division.check_division(low, value.args[0][0], value.args[1][0], low.type_of(node),
                                node.loc)
    if _views_its_receiver(resolved) and low.owns(low.type_of(node)):
        return views.view_of(low, value, value.args[0][0])
    sources = low.typeck.sources_of(node.shir_id)
    if (sources is not None and low.owns(low.type_of(node))
            and isinstance(resolved.callee, Builtin) and reads_an_item(resolved.callee)):
        return views.view_of_item(low, node, value, resolved.callee.recv, node.loc)
    if (sources is not None and low.owns(low.type_of(node))
            and not answers_an_iterator(low.type_of(node))):
        return _view_of_its_sources(low, node, value, sources)
    if sources is not None and answers_an_iterator(low.type_of(node)):
        return replace(value, lent_owners=_walked_by_the_answer(
            low, node, value, sources, isinstance(resolved.callee, Method)))
    if (isinstance(resolved.callee, Builtin) and maps_a_wrapper(resolved.callee.method)
            and holds_an_iterator(low.type_of(node))):
        return replace(value, lent_owners=tuple(dict.fromkeys(
            owner for operand, _ in value.args if isinstance(operand, p.Move)
            for owner in low.taken_owners(operand.place))))
    return value


def viewed_answer(low: Lowering, node: e.ShirExpr) -> Value:
    """The value of `node`, which a view can hold an address of: the root of a slice, or the
    receiver of a call with a `peek` return. The answer of a call with a `peek` return is a view
    of its sources there, and the answer of a get-out a view of its receiver, also when its type
    owns nothing. Any other read of a plain answer is a copy. The payload of an `Own` in a place
    and the answer of a `peek T[N]` return are read where they are (`ViewValue.by_address`). The
    payload of a `??` is in the `Result` of the call, so the `Result` is the view there."""
    if isinstance(node, e.Call):
        payload = views.payload_in_place(low, node)
        if payload is not None:
            return payload
    if isinstance(node, e.Try):
        low.viewed.add(node.inner.shir_id)
    value = low.value(node)
    if isinstance(value, ViewValue):
        return replace(value, by_address=_is_an_address(value.value))
    if not isinstance(node, e.Call) or not isinstance(value, CallValue):
        return value
    sources = low.typeck.sources_of(node.shir_id)
    if sources is not None:
        return replace(_view_of_its_sources(low, node, value, sources),
                       by_address=_is_an_address(value))
    if _views_its_receiver(low.typeck.callee_of(node.shir_id)):
        return views.view_of(low, value, value.args[0][0])
    return value


def _is_an_address(value: object) -> bool:
    return (isinstance(value, CallValue) and isinstance(value.callee, st.Direct)
            and value.callee.answers_address)


def _views_its_receiver(resolved: Optional[ResolvedCall]) -> bool:
    """Whether the callee is a built-in get-out, whose answer is a view of its receiver."""
    return (resolved is not None and isinstance(resolved.callee, Builtin)
            and answers_view(resolved.callee.method))


def _kept_sources(low: Lowering, node: e.Call, callee: Callee,
                  args: tuple[tuple[p.Operand, Convention], ...]
                  ) -> tuple[tuple[p.Operand, Convention], ...]:
    """The operands of a call. The answer of a `peek` return can hold an address in an operand
    that goes by address, so a temporary there is kept for the view (`kept_for_a_view`),
    at the place in the source of the receiver or the argument."""
    if low.typeck.sources_of(node.shir_id) is None:
        return args
    item = answered_item(low.type_of(node), True)
    received = [callee.recv.loc] if isinstance(callee, (Method, Builtin)) else []
    # A variadic tail with no argument has no place of its own.
    spans = [*received, *(arg.value.loc for arg in node.args), node.loc]
    return tuple(
        (p.Copy(views.kept_for_a_view(low, operand.place, span), operand.span), convention)
        if convention is Convention.IN_GUARANTEED and isinstance(operand, p.Copy)
        and points_into(item, type_of_place(low, operand.place)) else (operand, convention)
        for (operand, convention), span in zip(args, spans, strict=False))


def _view_of_its_sources(low: Lowering, node: e.Call, value: CallValue,
                         sources: tuple[int, ...]) -> ViewValue:
    resolved = low.typeck.callee_of(node.shir_id)
    return views.view_of_answer(low, node, value, sources,
                                resolved is not None and isinstance(resolved.callee, Method))


def _walked_by_the_answer(low: Lowering, node: e.Call, value: CallValue,
                          sources: tuple[int, ...], method: bool) -> tuple[p.Place, ...]:
    """The owners that a lent iterator which a call answers walks: the owners of its
    sources, and of each lent iterator that the call takes (a `nom Iterator@(T)` parameter),
    which the answer can hold."""
    owners = views.view_of_answer(low, node, value, sources, method).owners
    offset = 1 if method else 0
    taken = [value.args[at + offset][0] for at in sorted(low.typeck.lent_positions_of(node.shir_id))
             if at + offset < len(value.args)]
    return tuple(dict.fromkeys((*owners, *(
        owner for operand in taken
        if isinstance(operand, p.Move) and isinstance(operand.place, p.Local)
        for owner in low.owners_of_a_lent(operand.place.id)))))


def divides(callee: Builtin) -> bool:
    """Whether `callee` is `div_floor` or `rem_floor` of an integer: the checks of `/` and
    `%` come before the call."""
    return (callee.method.family == PRIMITIVE_FAMILY
            and callee.method.name in FLOOR_DIVISION_METHODS)


def reads_an_item(callee: Builtin) -> bool:
    """Whether `callee` is `it.next()` of the iterator family."""
    return callee.method.family == ITERATOR_FAMILY and callee.method.name == NEXT


def is_iterator_static(callee: BuiltinStatic) -> bool:
    return generic_base_of(callee.ty) == ITERATOR_BASE or callee.method.family == ITERATOR_FAMILY


def receiver(low: Lowering, callee: Callee,
             node: e.Call) -> tuple[tuple[p.Operand, Convention], ...]:
    """The receiver of a method call, the first operand: a contract call with a read before
    each later argument that can call, any other built-in method with the answer of the
    receiver partition, an extension method with the convention of its `self`. A lent
    `List@(T)` is its whole-list view (`lower_arrays.lent`). Any other callee has none."""
    if isinstance(callee, Method):
        viewed = arrays.lent(low, callee.recv)
        if viewed is not None:
            return ((viewed, callee.receiver),)
    if isinstance(callee, Builtin):
        viewed = arrays.lent(low, callee.recv)
        if viewed is not None:
            return ((viewed, receiver_convention(callee.method)),)
    if isinstance(callee, Builtin) and callee.method.family in CONTRACT_FAMILIES:
        return ((_by_convention(low, callee.recv, Convention.GUARANTEED, node.args, node),
                 Convention.GUARANTEED),)
    later = [arg.value for arg in node.args]
    if isinstance(callee, Builtin):
        convention = receiver_convention(callee.method)
        operand = _taken_by(low, callee.recv, low.operand(callee.recv, in_place=True),
                            callee.method.name)
        return ((agg.held_receiver(low, callee.recv, operand, convention, later,
                                   built_in=True), convention),)
    if isinstance(callee, Method):
        if callee.receiver.by_address and low.typeck.sources_of(node.shir_id) is not None:
            root: object = walk_place(callee.recv, Step.MEMBER | Step.INDEX).node
            if isinstance(root, ShirNode):
                low.viewed.add(root.shir_id)
        operand = _taken_by(low, callee.recv,
                            _by_convention(low, callee.recv, callee.receiver, node.args, node),
                            low.decls.name_of(callee.decl).rpartition(".")[2])
        return ((agg.held_receiver(low, callee.recv, operand, callee.receiver, later,
                                   built_in=False), callee.receiver),)
    return ()


def _destroys_receiver(low: Lowering, callee: Callee) -> bool:
    """A `destroy` method that the program declares (an extension or a perk method), called
    on a whole local with a `poke self` receiver. A `peek self` method only reads it."""
    return (isinstance(callee, Method) and isinstance(callee.recv, e.LocalRef)
            and callee.receiver is Convention.INOUT
            and low.decls.name_of(callee.decl).rpartition(".")[2] == "destroy")


def _taken_by(low: Lowering, recv: e.ShirExpr, operand: p.Operand, method: str) -> p.Operand:
    """A receiver that a `nom self` method takes names the method, for the text of a use
    after the move (CE2435). An iterator receiver is taken as a `nom` argument is: it can
    hold a lent iterator, which the callee takes whole (CE2405)."""
    if not isinstance(operand, p.Move) or answers_an_iterator(deref_type(low.type_of(recv))):
        return operand
    return replace(operand, method=method)


def callee(low: Lowering, node: e.Call, resolved: ResolvedCall) -> st.SlirCallee:
    """A free function by its symbol and its source name; an extension method and a
    static by their symbol and their written name `<type>.<method>`, and a perk method by
    the perk symbol of the implementation of the receiver type; a C function by its link name
    and its name, with no module; an intrinsic with
    the display type of each argument (L7); a static of a primitive type name or of a
    built-in container as the intrinsic of its written name (`f64.from_bits`, `List.new`),
    with the type of each argument; a built-in method by
    its family and its name, with no types: the receiver is the first operand of the
    call (`receiver_convention`); a contract call as the intrinsic of its method, with the
    type of each operand; a function value through `lower_closures.py`."""
    callee = resolved.callee
    if isinstance(callee, Indirect):
        return closures.indirect(low, node, callee)
    if isinstance(callee, Free):
        name = free_callee_name(low.decls, node, callee)
        return _in_template(low, st.Direct(
            callee_symbol(resolved, partial(function_symbol, name)), name), resolved)
    if isinstance(callee, (Method, Static)):
        return _in_template(low, user_method(low, callee, resolved), resolved,
                            callee.ty if isinstance(callee, Static)
                            else arrays.used_type(low, callee.recv))
    if isinstance(callee, Extern):
        alias, _, name = low.decls.name_of(callee.decl).rpartition(".")
        return st.Direct(callee.symbol, name, block=(resolved.unit, alias))
    if isinstance(callee, Intrinsic):
        return st.Builtin(callee, tuple(display_type(low, node.shir_id, index, node.loc)
                                        for index in range(len(node.args))))
    if isinstance(callee, BuiltinStatic):
        type_name = generic_base_of(callee.ty) or str(callee.ty)
        return st.Builtin(Intrinsic(f"{type_name}.{callee.method.name}"),
                          tuple(low.type_of(arg.value) for arg in node.args))
    if isinstance(callee, Builtin) and callee.method.family in CONTRACT_FAMILIES:
        received = low.type_of(callee.recv)
        operand_type = (received.referenced_type if isinstance(received, ReferenceType)
                        else received)
        return st.Builtin(Intrinsic(callee.method.name),
                          (operand_type,) * (1 + len(node.args)))
    if isinstance(callee, Builtin):
        return st.Builtin(callee.method, ())
    er.raise_internal_error("CE0000", span=node.loc,
                            detail=f"the {STAGE} stage does not handle the callee "
                                   f"'{type(callee).__name__}'")


def _in_template(low: Lowering, callee: st.Direct, resolved: ResolvedCall,
                 owner: Optional[Type] = None) -> st.Direct:
    """`callee` with its declaration in a template body, where a generic callee has no
    instance (`Direct.template`)."""
    if not isinstance(low.answers.body.origin, TemplateCheck):
        return callee
    held = None if owner is None else deref_type(owner)
    if isinstance(held, TypeParameter):
        return callee
    base = None if held is None else template_base(held)[0]
    written = callee.name if base is None else template_method_name(
        base, unqualified(callee.name))
    return replace(callee, template=(resolved.unit, written))


def user_method(low: Lowering, callee: Method | Static, resolved: ResolvedCall) -> st.Direct:
    """An extension method or a static by its symbol and its written name `<type>.<method>`,
    and a perk method, instance or static, by the perk symbol of the implementation of the
    type."""
    static = isinstance(callee, Static)
    owner: Optional[Type]
    if isinstance(callee, Static):
        owner = callee.ty
    else:
        owner = deref_type(arrays.used_type(low, callee.recv))
    name = low.decls.name_of(callee.decl)
    method = unqualified(name)
    if (owner is not None
            and low.tables.perk_impls.get_method(owner, method, static=static) is not None):
        return st.Direct(method_symbol(owner, method, None), name)

    def in_unit(unit: Optional[str]) -> str:
        return method_symbol(owner, method, unit, resolved.type_args)

    return st.Direct(callee_symbol(resolved, in_unit), name)


def arguments(low: Lowering, node: e.Call,
              resolved: ResolvedCall) -> tuple[tuple[p.Operand, Convention], ...]:
    """Each argument of the fixed prefix, then the one operand of a variadic tail
    (`lower_variadic.py`)."""
    tail = resolved.tail
    fixed = node.args if tail is None else node.args[:tail.position]
    operands = tuple(argument(low, node, index, arg) for index, arg in enumerate(fixed))
    return operands if tail is None else operands + (variadic.tail_argument(low, node, tail),)


def argument(low: Lowering, node: e.Call, index: int,
             arg: e.Arg) -> tuple[p.Operand, Convention]:
    """An argument with the convention of its typecheck row (L8). The value of an index
    position is widened to `i64` (docs/adr/0001). A lent `List@(T)` is its whole-list view
    (`lower_arrays.lent_view`)."""
    convention = low.typeck.convention_of(node.shir_id, index)
    if convention is None:
        er.raise_internal_error("CE0000", span=arg.value.loc,
                                detail="an argument with no convention reached SLIR")
    viewed = arrays.lent(low, arg.value)
    if viewed is not None:
        return viewed, convention
    operand = _by_convention(low, arg.value, convention, node.args[index + 1:], node)
    if convention is Convention.OWNED and _writes_a_place(low, node):
        operand = agg.read_out_of_view(low, arg.value, operand)
    if low.typeck.is_index_position(arg.value.shir_id):
        operand = widen_index(low, operand, low.type_of(arg.value), arg.value.loc)
    return operand, convention


def _reads_while_it_writes(low: Lowering, node: e.Call) -> bool:
    """Whether the callee can read an argument after it writes a place through an `Inout`
    operand: a user function, and a built-in method that grows its receiver from a borrowed
    source (`bulk_writes`). Any other built-in method reads its arguments first."""
    resolved = low.typeck.callee_of(node.shir_id)
    target = None if resolved is None else resolved.callee
    if isinstance(target, Builtin):
        return effect_of(target.method.name).bulk_writes and _writes_a_place(low, node)
    return _writes_a_place(low, node)


def _writes_a_place(low: Lowering, node: e.Call) -> bool:
    """Whether the receiver or an argument of the call is an `Inout` operand."""
    resolved = low.typeck.callee_of(node.shir_id)
    target = None if resolved is None else resolved.callee
    received = (receiver_convention(target.method) if isinstance(target, Builtin)
                else target.receiver if isinstance(target, Method) else None)
    return received is Convention.INOUT or any(
        low.typeck.convention_of(node.shir_id, index) is Convention.INOUT
        for index in range(len(node.args)))


def _by_convention(low: Lowering, value: e.ShirExpr, convention: Convention,
                   later: list[e.Arg], node: e.Call) -> p.Operand:
    """The operand of an argument: by address where it is, else by value, read before
    each later argument that can call (`settled`), or in a view local when the call writes a
    place through another operand (`read_beside_a_writer`) or changes its `var`
    (`read_by_a_changing_call`)."""
    changed = frozenset(row.symbol for row in low.answers.ownership.var_changes_of(node.shir_id))
    if convention.by_address:
        return low.operand(value, in_place=True)
    operand = agg.settled(low, value, low.operand(value), [arg.value for arg in later])
    if _reads_while_it_writes(low, node):
        operand = agg.read_beside_a_writer(low, value, operand)
    return agg.read_by_a_changing_call(low, value, operand, changed)


def interp(low: Lowering, node: e.Interp) -> Value:
    """ONE call of the intrinsic `interp`: a `Guaranteed` operand for each part, with
    its display type; an empty text part gives none (L17)."""
    args: list[tuple[p.Operand, Convention]] = []
    types: list[Type] = []
    for index, part in enumerate(node.parts):
        if isinstance(part, str):
            if not part:
                continue
            args.append((p.Const(k.text(part)), Convention.GUARANTEED))
            types.append(BuiltinType.STRING)
        else:
            later = [each for each in node.parts[index + 1:] if not isinstance(each, str)]
            operand = low.operand(part, in_place=agg.any_calls(low, later))
            args.append((agg.settled(low, part, operand, later, read_at_the_end=True),
                         Convention.GUARANTEED))
            types.append(display_type(low, node.shir_id, index, part.loc))
    return CallValue(st.Builtin(Intrinsic("interp"), tuple(types)), tuple(args),
                     views.var_change_places(
                          low, low.answers.ownership.var_changes_of(node.shir_id), node.loc))


def display_type(low: Lowering, node: ShirId, part: int, span: Span) -> Type:
    ty = low.typeck.display_type_of(node, part)
    if ty is None:
        er.raise_internal_error("CE0000", span=span,
                                detail="a value with no display type reached SLIR")
    return ty


