"""The resolution of a user-written method: a perk implementation, then an extension.

The order of the rungs is `calls/dotcall.py:resolve_dotted`, and the SHIR arms of an
extension method and of a static are in `visit/calls.py`.
"""
from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Generic, Optional, TypeVar, overload

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import (
    answer_parameters, borrowed_return_of, owns_iterator_state, reject_iterator_answer)
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.param_modes import receiver_mode
from sushi_lang.semantics.typesys import EnumType, StructType
from sushi_lang.semantics.generics.types import TypeParameter
from sushi_lang.semantics.generics.constraints import target_bounds_hold
from sushi_lang.semantics.generics.extension_targets import (
    element_base_key, element_template_takes, target_element)
from sushi_lang.semantics.passes.collect.functions import GenericExtensionMethod
from sushi_lang.semantics.passes.collect.perks import refusal_keys
from ..utils import call_constraint_check, intern_signature

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.exprs import ShirExpr
    from .. import TypeValidator


def instantiate_array_extension(validator: 'TypeValidator', receiver_type, template,
                                site=None, report: bool = True):
    """Resolve a call on a `T[]` or an `Iterator@(T)` receiver against one template of
    its base (ruling 3; docs/design/iteration.md, ruling 13).

    Such a receiver has no instantiation the monomorphize pass could have collected --
    the CALL SITE is what names the element type -- so the call cuts the copy of the
    `$array` or `$iterator` template that it chose. The copy's receiver is the receiver
    type, the item mode included, and `T` is its element. The substituted signature
    enters the extension table (the next call site hits it directly, in this pass and in
    the backend), and the instantiation is queued for the analyzer's fixpoint round,
    which monomorphizes and checks the body copy after the per-unit loop.

    An element that the `peek T` return of the template cannot answer is CE2447, told
    only with `report` and a site to point at.
    """

    # The element as the tables know it: a receiver typed from a written `P[]` still
    # holds the bare name, and a copy for it checks a body over an unknown type (#1161).
    receiver_type = _resolved(validator, receiver_type)
    element = target_element(receiver_type)
    # An element that fails a target bound gets no copy; the last rung refuses the call.
    if not target_bounds_hold(template.target_bounds, (element,),
                              validator.tables.holds_bound):
        return None
    substitution = {template.type_params[0]: element}
    report = report and site is not None
    if refuses_iterator_answer(validator, template, receiver_type, substitution, site,
                               report):
        return RESOLUTION_REPORTED if report else None
    concrete = substituted_extension_signature(validator, template, receiver_type,
                                               substitution)
    # A template check answers the signature and writes nothing (#1070).
    if not validator.in_template_check:
        validator.extension_table.add_method(concrete)
        _queue_extension_instantiation(validator, template, receiver_type, (element,), (),
                                       site)
    return concrete


def instantiate_target_extension(validator: 'TypeValidator', receiver_type, template,
                                 report: bool = True, site: Optional[Span] = None):
    """Resolve a call on an instance of a generic type against one generic-target template.

    The `T[]` rung is the model (#1196). The substituted signature answers the call. The
    first call that reaches the method files the signature in the extension table, so
    the next call and the backend find it, and queues the body copy for the analyzer's
    fixpoint round. A question with no `site` (the `foreach` protocol asks for `next()`)
    gets the signature and writes nothing; the call that `foreach` then validates writes
    it. A template check and an early inference write nothing either.

    An instance that fails a target bound gets no copy, and the last rung refuses the
    call (CE4006). A type argument in an `E` position of the template is CE2084 at the
    call (E3), and one that a `peek T` return cannot answer is CE2447: each is told only
    with `report` and a site to point at.
    """
    from sushi_lang.semantics.generics.extensions import (
        bounds_hold_for, target_copy_args, target_copy_substitution)
    args = target_copy_args(template, receiver_type)
    if args is None or not bounds_hold_for(template, args, validator.tables):
        return None
    substitution = target_copy_substitution(template, receiver_type)
    report = report and site is not None
    if (_refuses_non_error_arguments(validator, template, receiver_type, substitution,
                                     site, report)
            or refuses_iterator_answer(validator, template, receiver_type, substitution,
                                       site, report)):
        return RESOLUTION_REPORTED if report else None
    concrete = target_copy_signature(validator, template, receiver_type)
    if site is not None and validator.queues_late_copies:
        validator.extension_table.add_method(concrete)
        _queue_extension_instantiation(validator, template, receiver_type, args, (), site)
    return concrete


def _element_templates(validator: 'TypeValidator', receiver_type, method_name: str,
                       method_generic: bool = False) -> list:
    """The `T[]` or `Iterator@(T)` templates of this method name that take the receiver
    by its item mode (`element_template_takes`), with no method-level parameter, or with
    one when `method_generic`.

    One for each unit that declares one (`docs/design/extension-visibility.md` C5).
    """
    from ..utils import settle_item_modes
    base = element_base_key(receiver_type)
    if base is None:
        return []
    templates = validator.generic_extension_table.declarations(base, method_name)
    return [t for t in templates
            if not t.target_key and bool(t.method_type_params) == method_generic
            and element_template_takes(t, receiver_type,
                                       lambda ty: settle_item_modes(validator, ty))]


def _element_template(validator: 'TypeValidator', receiver_type, method_name: str):
    """The `T[]` or `Iterator@(T)` template of this method name that the calling unit
    reads first, or None.

    Its own unit's template first, then a template that it may call, then any.
    """
    return next(iter(in_reach_order(
        validator, _element_templates(validator, receiver_type, method_name))), None)


def in_reach_order(validator: 'TypeValidator', templates: list, target=None) -> list:
    """The templates in the order the calling unit reads them: its own, then the ones
    that it may call (`extension_reach`), then the rest.

    `target` is the type the templates extend; its home unit gives R5. A template of an
    array has no home unit, so it needs none.
    """
    from sushi_lang.semantics.passes.types.visibility import calling_unit, extension_reaches
    from sushi_lang.semantics.visibility import MethodReach
    asker = calling_unit(validator)
    ranked = [(template.unit_name != asker, reach is not MethodReach.VISIBLE, index)
              for index, (template, reach)
              in enumerate(extension_reaches(validator, templates, target))]
    return [templates[index] for *_, index in sorted(ranked)]


def substituted_extension_signature(validator: 'TypeValidator', template, receiver_type,
                                    substitution):
    """The signature of an extension template with `substitution` put through it.

    The ONE builder, for every rung that answers a call from a template: an array
    template, a method-generic template, and a generic-target template in a template
    check (#1070). It interns what the signature names (risk 1) and writes no table.
    """
    from sushi_lang.semantics.generics.iterators import receiver_entry
    from sushi_lang.semantics.generics.types import substitute_type_params
    from sushi_lang.semantics.passes.collect.functions import ExtensionMethod, Param

    substitution = {**substitution, **receiver_entry(template, receiver_type)}
    ret = (substitute_type_params(template.ret_type, substitution)
           if template.ret_type is not None else None)
    err = (substitute_type_params(template.err_type, substitution)
           if getattr(template, "err_type", None) is not None else None)
    params = [Param(
        name=p.name,
        ty=substitute_type_params(p.ty, substitution) if p.ty is not None else None,
        name_span=p.name_span, type_span=p.type_span, index=p.index,
        is_variadic=getattr(p, "is_variadic", False),
        is_nom=getattr(p, "is_nom", False),
    ) for p in template.params]
    intern_signature(validator, ret, err, *(p.ty for p in params))
    return ExtensionMethod(
        target_type=receiver_type, name=template.name, params=params, ret_type=ret,
        loc=template.loc, target_type_span=template.target_type_span,
        name_span=template.name_span, ret_span=template.ret_span,
        self_mode=template.self_mode, filename=template.filename,
        unit_name=template.unit_name,
        err_type=err, err_span=getattr(template, "err_span", None),
        is_static=bool(getattr(template, "is_static", False)),
        is_public=bool(getattr(template, "is_public", False)),
        borrowed_return=getattr(template, "borrowed_return", None))


def target_copy_signature(validator: 'TypeValidator', template, instance):
    """The signature of the copy of a generic-target template for `instance`.

    `substituted_extension_signature` with the template identity that each copy carries
    (`copy_identity`). The ONE builder for an instance method and a static alike.
    """
    from sushi_lang.semantics.generics.extensions import (
        copy_identity, target_copy_substitution)
    concrete = substituted_extension_signature(
        validator, template, instance, target_copy_substitution(template, instance))
    (concrete.template_id, concrete.template_target,
     concrete.template_header) = copy_identity(template)
    return concrete


def _resolved(validator: 'TypeValidator', ty):
    """The type with every name in it resolved to its table entry."""
    from sushi_lang.semantics.type_resolution import resolve_type_recursively
    return resolve_type_recursively(ty, validator.struct_table.by_name,
                                    validator.enum_table.by_name)


@dataclass
class CopyRequest:
    """One call-site extension copy that the analyzer's fixpoint round cuts.

    `key` names the copy, `parent` is the key of the copy whose body made the call (None
    for a written body), and `site` is the (span, file) of the call. The growth rule
    reads the three (`generics/instance_growth.py`).
    """
    template: object
    target_type: object
    receiver_args: tuple
    method_type_args: tuple
    key: tuple
    parent: object
    site: tuple


def _queue_extension_instantiation(validator: 'TypeValidator', template, target_type,
                                   receiver_args, method_type_args, site=None) -> None:
    """Queue one monomorphization request, deduped by (receiver, method, margs).

    The key holds the resolved TYPES, never their text: `P[]` with the element unknown
    and `P[]` with the element resolved print the same, and the first request hid the
    correct one (#1161). `site` is the span of the call.
    """
    key = (_resolved(validator, target_type), template.name,
           tuple(_resolved(validator, a) for a in method_type_args), template.unit_name)
    tables = validator.tables
    if validator.body_record is not None:
        validator.body_record.refuse(f"a call asks for a copy of the template {template.name}")
    tables.record_copy_asker(("method", *key), (site, validator.reporter.filename))
    if key in tables.queued_extension_keys:
        return
    tables.queued_extension_keys.add(key)
    tables.pending_extension_instantiations.append(CopyRequest(
        template, target_type, tuple(receiver_args), tuple(method_type_args),
        key=("method", *key), parent=getattr(validator, "body_instance_key", None),
        site=(site, validator.reporter.filename)))


# Returned when a rung found the template but the call cannot use it (the rung reported
# the fault): the caller must not add CE2008 on top.
RESOLUTION_REPORTED = object()

# Answered with no report when two or more visible extensions answer a call (C4): the call
# goes to the extension rungs, which report CE3023.
AMBIGUOUS = object()


@dataclass(frozen=True)
class ResolvedMethod:
    """A user-written method a receiver answers to, and which table answered."""
    method: object


RungResult = TypeVar("RungResult")


@dataclass(frozen=True)
class RungAnswer(Generic[RungResult]):
    """The answer of the ladder with the extension rung of a call site: the method of the
    perk rung, else the answer of that extension rung. One of the two is None. `refused`:
    the perk rung refused the call and reported it, and both are None."""
    perk: Optional[ResolvedMethod]
    extension: Optional[RungResult]
    refused: bool = False


def resolve_extension_method(validator: 'TypeValidator', receiver_type,
                             method_name: str, report: bool = True,
                             static: bool = False, site: Optional[Span] = None,
                             ambiguous: object = None, lent_receiver: bool = False):
    """The EXTENSION rungs, in the order every caller reads them.

    The extension table, then a `T[]` template instantiated at this call site, then a
    template of a generic target. Returns None, the method, or RESOLUTION_REPORTED when a
    rung reported the fault and the caller must not add CE2008 on top.

    `static` says which of the two callable shapes is being asked for (#542). The two
    share one table, keyed on (type, name), so ONE filter keeps them apart: an instance
    call may not reach a static, and a call on the type name may not reach an instance
    method. Without it a static was called with a receiver it never declared.

    Whatever a rung answers, the calling unit must be allowed to call it
    (`docs/design/extension-visibility.md`): `_choose_visible` reads the one predicate.
    A refusal stands at `site`. With no report, two visible extensions answer `ambiguous`.
    A `lent_receiver` (a `List@(T)` lent as a `T[]`) is not given to a template that writes
    or takes its `self`: such a template answers with no copy cut, and the lend rung refuses
    it.
    The method-generic rung does not run here: the arm of the call asks it after this
    answer (`visit/method_templates.py`).
    """
    records = validator.extension_table.declarations(receiver_type, method_name)
    templates = _uncut_templates(validator, receiver_type, method_name, records)
    if (validator.body_record is not None and not validator.in_template_check
            and _target_templates(validator, receiver_type, method_name)):
        validator.body_record.refuse(
            f"a template can answer the call of {method_name} on {receiver_type}")
    method = None
    if records or templates:
        matching = [record for record in [*records, *templates]
                    if bool(getattr(record, "is_static", False)) == static]
        if not matching:
            return None
        chosen = _choose_visible(validator, receiver_type, method_name, matching, site,
                                 report, ambiguous)
        if not isinstance(chosen, GenericExtensionMethod):
            return chosen
        if lent_receiver and not receiver_mode(chosen.self_mode).convention.read_only:
            return chosen
        if element_base_key(receiver_type) is not None:
            method = instantiate_array_extension(validator, receiver_type, chosen, site,
                                                 report)
        else:
            method = instantiate_target_extension(validator, receiver_type, chosen, report,
                                                  site)
        if method is RESOLUTION_REPORTED:
            return method
        if method is not None:
            return method

    if method is None:
        method = _answer_from_template(validator, receiver_type, method_name, site,
                                       report=report and site is not None, static=static)
        if method is RESOLUTION_REPORTED:
            return RESOLUTION_REPORTED

    if method is None or method is RESOLUTION_REPORTED:
        return method
    if bool(getattr(method, "is_static", False)) != static:
        return None
    return _choose_visible(validator, receiver_type, method_name, [method], site, report,
                           ambiguous)


def _uncut_templates(validator: 'TypeValidator', receiver_type, method_name: str,
                     records: list) -> list:
    """The templates of a unit that has no copy for this receiver yet.

    A `T[]` template, or a generic-target template of the receiver's base. A copy is cut
    at the call that reaches it, so the extension table holds only the copies that a
    call has cut. A unit with no copy yet is still a candidate of the call (C5). An
    instance over an opaque parameter has no copy; the last rung answers it.
    """
    cut = {record.unit_name for record in records}
    return [t for t in _target_templates(validator, receiver_type, method_name)
            if t.unit_name not in cut]


def _target_templates(validator: 'TypeValidator', receiver_type, method_name: str) -> list:
    """Every `T[]` or `Iterator@(T)` template, or every generic-target template of the
    receiver's base, that gives this method name, whether a call cut its copy or not."""
    from sushi_lang.semantics.generics.extensions import target_templates_of
    from sushi_lang.semantics.generics.opaque import holds_opaque
    if element_base_key(receiver_type) is not None:
        return _element_templates(validator, receiver_type, method_name)
    if isinstance(receiver_type, (StructType, EnumType)) and not holds_opaque(receiver_type):
        return target_templates_of(validator.generic_extension_table, receiver_type,
                                   method_name)
    return []


def _choose_visible(validator: 'TypeValidator', receiver_type, method_name: str,
                    records: list, site: Optional[Span], report: bool,
                    ambiguous: object = None):
    """The one extension of `records` that the calling unit calls, or a refusal.

    An own extension wins (C3, C5). One visible extension answers. Two or more visible
    ones are CE3023 at the call (C4). No visible one is CE3022 or CE3005. A refusal is
    reported only with `report` and a call site to point at, and answers RESOLUTION_REPORTED,
    so the caller adds no CE2008. With no report, two or more visible ones answer
    `ambiguous` (None unless the caller asks for a marker), and none answers None. A reader
    with no unit of its own takes the first.
    """
    from sushi_lang.semantics.passes.types.visibility import (
        calling_unit, extension_reaches, reject_ambiguous_extension,
        reject_unreachable_extension)
    from sushi_lang.semantics.visibility import MethodReach

    asker = calling_unit(validator)
    if asker is None:
        return records[0]
    reaches = extension_reaches(validator, records, receiver_type)
    visible = [record for record, reach in reaches if reach is MethodReach.VISIBLE]
    own = [record for record in visible if record.unit_name == asker]
    if own:
        return own[0]
    if len(visible) == 1:
        return visible[0]
    if not (report and site is not None):
        return ambiguous if len(visible) > 1 else None
    if visible:
        reject_ambiguous_extension(validator, receiver_type, method_name, visible, site)
    else:
        reject_unreachable_extension(validator, receiver_type, method_name, reaches, site)
    return RESOLUTION_REPORTED


def _answer_from_template(validator: 'TypeValidator', receiver_type, method_name: str,
                          site, *, report: bool, static: bool = False):
    """The last rung: a template that applies to a receiver with no copy (#1070).

    An extension template of the receiver's base, or a perk template of it that gives
    the method. When the template's target bounds fail for the receiver, no copy was
    cut: with `report` the call is CE4006 at `site`, with the note at the bound (the
    rule of a free function), and the answer is RESOLUTION_REPORTED; without, None. In
    a template check, an extension template answers an instance over an opaque
    parameter with its substituted signature, and nothing is written. Every other
    receiver whose bounds hold has its copy already, so the answer is None.
    """
    from sushi_lang.semantics.generics.opaque import holds_opaque
    found = _template_for(validator, receiver_type, method_name)
    if found is None:
        return None
    template, args, is_static = found
    if is_static != static:
        return None
    if not target_bounds_hold(template.target_bounds, args, validator.tables.holds_bound):
        if not report:
            return None
        _refuses_unmet_bounds(validator, template, method_name, receiver_type, args, (),
                              site, report=True)
        return RESOLUTION_REPORTED
    if (not validator.in_template_check or not holds_opaque(receiver_type)
            or not isinstance(template, GenericExtensionMethod)):
        return None
    names = [p.name if hasattr(p, "name") else p for p in template.type_params]
    return substituted_extension_signature(validator, template, receiver_type,
                                           dict(zip(names, args, strict=True)))


def _extension_template(validator: 'TypeValidator', receiver_type, method_name: str,
                        args: tuple):
    """The extension template that gives this receiver the method: (template, its
    arguments, static), or None. A `T[]` or an `Iterator@(T)` reads the templates of its
    element; any other type reads the generic-target templates (`target_templates_of`),
    in the order that the calling unit reads them."""
    from sushi_lang.semantics.generics.extensions import target_copy_args, target_templates_of
    if element_base_key(receiver_type) is not None:
        template = _element_template(validator, receiver_type, method_name)
        if (template is not None and not template.method_type_params
                and len(template.type_params) == len(args)):
            return template, args, template.is_static
        return None
    candidates = target_templates_of(validator.generic_extension_table, receiver_type,
                                     method_name)
    template = next(iter(in_reach_order(validator, candidates, receiver_type)), None)
    if template is not None:
        return template, target_copy_args(template, receiver_type), template.is_static
    return None


def _template_for(validator: 'TypeValidator', receiver_type, method_name: str):
    """The template that gives this receiver the method: (template, its arguments, static).

    An extension template first (`_extension_template`), then a perk template of the base
    that `template_base` gives (#1500). A method-generic template is not one: its call
    solves the method arguments first.
    """
    from sushi_lang.semantics.generics.perk_copies import template_base
    base, args = template_base(receiver_type)
    if base is None:
        return None
    found = _extension_template(validator, receiver_type, method_name, args)
    if found is not None:
        return found
    perk_templates = validator.tables.generic_perk_impls
    for perk_template in perk_templates.templates(base):
        method = next(perk_templates.template_methods(perk_template, name=method_name), None)
        if len(perk_template.type_params) == len(args) and method is not None:
            return perk_template, args, method.is_static
    return None


def perk_rung(validator: 'TypeValidator', receiver_type, method_name: str, *,
              static: bool = False, site: Optional[Span] = None):
    """The method of a perk implementation that a written call at `site` may call.

    Returns the method, None, or RESOLUTION_REPORTED. With no `site`, the table answers
    for the whole build: a bound, the `foreach` protocol and a help read it so. A written
    call on a concrete type follows R5 and R6 by the unit that wrote the implementation
    (`docs/design/extension-visibility.md` R8, #1522), through the one predicate
    `extension_reach`. A refusal is CE3022 at `site`, and its help names the import.
    """
    method = validator.perk_impl_table.get_method(receiver_type, method_name, static=static)
    if method is None or site is None or not _reads_perk_reach(validator, receiver_type):
        return method
    from sushi_lang.semantics.passes.types.visibility import (
        extension_reaches, reject_unreachable_extension)
    from sushi_lang.semantics.visibility import MethodReach, PerkImplementationClaim
    table = validator.perk_impl_table
    held = table.answering_impl(receiver_type, method_name, static=static)
    if held is None:
        return method
    claim = PerkImplementationClaim(
        held.unit_name, table.file_of(held.type_name, held.perk_name),
        held.impl.perk_name_span or held.impl.loc)
    reaches = extension_reaches(validator, [claim], receiver_type)
    if reaches[0][1] is MethodReach.VISIBLE:
        return method
    reject_unreachable_extension(validator, receiver_type, method_name, reaches, site)
    return RESOLUTION_REPORTED


def _reads_perk_reach(validator: 'TypeValidator', receiver_type) -> bool:
    """Does a call in the body being checked read the reach of a perk implementation?

    A receiver over a type parameter calls through its bound. A template copy and a
    synthesized body (a default copy lives in the unit of the perk, PC18) were written
    for another type, and a library body was checked when the library was built.
    """
    from sushi_lang.semantics.generics.opaque import holds_opaque
    return not (isinstance(receiver_type, TypeParameter) or holds_opaque(receiver_type)
                or validator.in_template_copy
                or getattr(validator, "in_synthesized_body", False)
                or validator.in_library_unit)


@overload
def resolve_method(validator: 'TypeValidator', receiver_type, method_name: str,
                   report: bool = True, static: bool = False,
                   extension_rung: None = None, site: Optional[Span] = None) -> Any: ...


@overload
def resolve_method(validator: 'TypeValidator', receiver_type, method_name: str,
                   report: bool = True, static: bool = False, *,
                   extension_rung: Callable[[], RungResult],
                   site: Optional[Span] = None) -> RungAnswer[RungResult]: ...


def resolve_method(validator: 'TypeValidator', receiver_type, method_name: str,
                   report: bool = True, static: bool = False,
                   extension_rung: Optional[Callable[[], Any]] = None,
                   site: Optional[Span] = None) -> Any:
    """The whole ladder for a USER-written method: a perk implementation, then extensions.

    A perk implementation is the sanctioned override and wins
    (`docs/design/method-resolution.md`), so it is asked first. Built-in methods are NOT
    on this ladder: each family resolves its own before the ladder is reached, and the
    claims of the families are disjoint (`tests/unit/test_method_family_dispatch_is_one.py`).

    Returns a `ResolvedMethod`, None, or RESOLUTION_REPORTED. The `foreach` protocol, the
    static call and the helps of CE2008 and CE2102 read it, and the point of one function
    is that a second order cannot drift (#1499, `tests/unit/test_static_ladder_is_one.py`).

    `static` asks for the other callable shape, a call written on the type name: the
    perk rung answers a static perk method (#1475), then the extension statics.

    `extension_rung` is the call-site form of the extension rungs (the report at the site
    and the copy of a method-generic template). With it, the ladder answers a
    `RungAnswer`: the perk rung's `ResolvedMethod`, else the answer of `extension_rung`.
    `report` is not read when `extension_rung` is given.

    `site` is the written call: the perk rung reads the reach of the implementation
    there (`perk_rung`). A refusal answers `RungAnswer.refused`, or RESOLUTION_REPORTED.
    """
    perk_method = perk_rung(validator, receiver_type, method_name, static=static, site=site)
    if extension_rung is not None:
        if perk_method is RESOLUTION_REPORTED:
            return RungAnswer(perk=None, extension=None, refused=True)
        if perk_method is not None:
            return RungAnswer(perk=ResolvedMethod(method=perk_method), extension=None)
        return RungAnswer(perk=None, extension=extension_rung())
    if perk_method is RESOLUTION_REPORTED:
        return RESOLUTION_REPORTED
    if perk_method is not None:
        return ResolvedMethod(method=perk_method)

    method = resolve_extension_method(validator, receiver_type, method_name,
                                      report=report, static=static)
    if method is RESOLUTION_REPORTED:
        return RESOLUTION_REPORTED
    if method is None:
        return None
    return ResolvedMethod(method=method)


def find_method_generic_template(validator: 'TypeValidator', receiver_type,
                                 method_name: str, site: Optional[Span], report: bool,
                                 ambiguous: object = None):
    """The method-generic template a receiver answers to, plus its receiver substitution.

    Three receiver shapes: a `T[]` or an `Iterator@(T)` (the `$array` or `$iterator`
    templates, element substitution), an instantiation of a generic base (`List<i32>` --
    base-name lookup, args from the interned type), and any concrete type (its display
    name is the base key, empty substitution). Returns (None, None) when no margs
    template answers.

    Each unit can declare one template of a name (C5), so the calling unit chooses
    among them through `_choose_visible`: its own, else the one it may call. Two that
    it may call are CE3023 (C4), and the answer is (RESOLUTION_REPORTED, None).
    """
    def margs_templates(declarations, target_key=""):
        return [t for t in declarations
                if getattr(t, "method_type_params", ())
                and not (t.target_key and t.target_key != target_key)]

    def choose(templates):
        return _choose_visible(validator, receiver_type, method_name, templates, site, report,
                               ambiguous)

    table = validator.generic_extension_table
    if element_base_key(receiver_type) is not None:
        templates = _element_templates(validator, receiver_type, method_name,
                                       method_generic=True)
        if templates:
            template = choose(templates)
            if not isinstance(template, GenericExtensionMethod):
                return template, None
            subst = ({template.type_params[0]: target_element(receiver_type)}
                     if template.type_params else {})
            return template, subst
        # A concrete-element template files under its display name below.

    generic_base = getattr(receiver_type, "generic_base", None)
    if generic_base is not None:
        templates = margs_templates(table.declarations(generic_base, method_name),
                                    target_key=getattr(receiver_type, "name", ""))
        if templates:
            template = choose(templates)
            if not isinstance(template, GenericExtensionMethod):
                return template, None
            names = [p.name if hasattr(p, "name") else p for p in template.type_params]
            args = getattr(receiver_type, "generic_args", None) or ()
            subst = dict(zip(names, args, strict=False)) if not template.target_key else {}
            return template, subst

    templates = margs_templates(table.declarations(display_type(receiver_type), method_name))
    if templates:
        template = choose(templates)
        if not isinstance(template, GenericExtensionMethod):
            return template, None
        return template, {}
    return None, None


def extension_answering(validator: 'TypeValidator', receiver_type, method_name: str,
                        site: Optional[Span] = None, ambiguous: object = None,
                        lent_receiver: bool = False):
    """The extension method or the method-generic template that answers `method_name` on a
    receiver, asked with no report: the method, the template, RESOLUTION_REPORTED,
    `ambiguous` when two or more visible ones answer (C4), or None. `lent_receiver` is that
    of `resolve_extension_method`."""
    method = resolve_extension_method(validator, receiver_type, method_name, report=False,
                                      site=site, ambiguous=ambiguous,
                                      lent_receiver=lent_receiver)
    if method is not None:
        return method
    return find_method_generic_template(validator, receiver_type, method_name, site, False,
                                        ambiguous)[0]



def unsolved_margs_help(bare_lambda: bool, count: int) -> str:
    """The help of CE2063, from its cause: a bare-param lambda, or no argument at all."""
    if bare_lambda:
        return ("annotate the lambda's parameter types ('|i32 x| ...'), or pass a named "
                "function -- a bare-param lambda has no type of its own to infer from")
    pronoun = "them" if count > 1 else "it"
    return (f"no argument of this call has a type that holds {pronoun}; a method call has "
            f"no '@(...)' slot, so write the type parameter in a parameter type")


def reject_unsolved_margs(validator: 'TypeValidator', method: str, unsolved, site,
                          help_text: str) -> None:
    """CE2063: the arguments of the call solve no method-level type parameter of `unsolved`."""
    names = ", ".join(f"'{n}'" for n in unsolved)
    er.emit_with(validator.reporter, er.ERR.CE2063, site,
                 plural="s" if len(unsolved) > 1 else "", names=names, method=method) \
        .help(help_text).emit()


def method_generic_copy(validator: 'TypeValidator', template, receiver_type, receiver_subst,
                        solved, site, report: bool):
    """The signature of the copy of a method-generic template at the solved method arguments.

    The receiver substitution and the method-parameter unification COMPOSE: the receiver
    names T, the arguments solve U. The signature is never added to the ExtensionTable,
    which keys on (type, name) alone. It holds the method arguments (the half of the symbol
    identity that a call reads), and the copy is queued for the analyzer's fixpoint round.
    A type argument that a rule refuses answers RESOLUTION_REPORTED, or None with no
    `report`.
    """
    from sushi_lang.semantics.type_resolution import resolve_unknown_type

    margs_names = list(template.method_type_param_names)
    margs = tuple(
        resolve_unknown_type(solved[n], validator.struct_table.by_name,
                             validator.enum_table.by_name)
        for n in margs_names)

    full_subst = dict(receiver_subst)
    full_subst.update(dict(zip(margs_names, margs, strict=True)))

    # E3 and CE2447 at the call, which is the instance: no copy is cut for a refused
    # argument.
    if (_refuses_non_error_arguments(validator, template, receiver_type, full_subst,
                                     site, report)
            or refuses_iterator_answer(validator, template, receiver_type, full_subst,
                                       site, report)):
        return RESOLUTION_REPORTED if report else None

    receiver_names = [p.name if hasattr(p, "name") else p for p in template.type_params]
    receiver_args = tuple(receiver_subst[n] for n in receiver_names)
    if _refuses_unmet_bounds(validator, template, template.name, receiver_type,
                             receiver_args, margs, site, report=report):
        return RESOLUTION_REPORTED if report else None

    concrete = substituted_extension_signature(validator, template, receiver_type,
                                               full_subst)
    concrete.method_type_args = margs

    # A template check cuts no copy (#1070).
    if not validator.in_template_check:
        validator.extension_table.add_method_generic_copy(concrete)
        _queue_extension_instantiation(validator, template, receiver_type,
                                       receiver_args, margs, site)
    return concrete


def _refuses_unmet_bounds(validator: 'TypeValidator', template, method_name: str,
                          receiver_type, receiver_args, margs, site, *,
                          report: bool) -> bool:
    """CE4006 for a type argument of one call that breaks a bound, at the call.

    The TARGET bounds of the template (#1070) against the receiver's type arguments, and
    the method-level bounds (#1191) against the solved method arguments, in one call of
    the analyzer's `check_call_constraints` hook: the path of a free function. Each
    parameter that fails is reported, with the note at its bound. `report=False` asks
    the one predicate and emits nothing: an inference before the monomorphize stage
    asks too, and the hook does not exist yet.
    """
    method_params = (template.method_type_params
                     if isinstance(template, GenericExtensionMethod) else ())
    target_bounds = tuple(template.target_bounds)
    params = (*target_bounds, *method_params)
    if not any(tp.constraints for tp in params):
        return False
    args = (*receiver_args, *margs)
    if not report:
        return not target_bounds_hold(params, args, validator.tables.holds_bound)
    check = call_constraint_check(validator)
    key = ("method", _resolved(validator, receiver_type), method_name,
           tuple(_resolved(validator, arg) for arg in margs))
    return not check(params, args, key, site, validator.reporter.filename,
                     template.filename, report)


def _refuses_non_error_arguments(validator: 'TypeValidator', template, receiver_type,
                                 substitution, site, report: bool) -> bool:
    """CE2084 for a type argument of this call in an `E` position of the template (E3).

    docs/design/error-conversion.md section 2.5, item 2: the call that solves the
    arguments is the instance, and the note is at the template. One instance is
    reported one time, at its first call. `report=False` asks the same question and
    emits nothing.
    """
    from sushi_lang.semantics.error_types import non_error_type, reject_non_error_type
    from sushi_lang.semantics.generics.monomorphize.functions import (
        callable_error_parameters)

    structs = validator.struct_table.by_name
    enums = validator.enum_table.by_name
    positions = callable_error_parameters(
        template.ret_type, template.err_type, template.err_span or template.ret_span,
        template.params, template.body, template.name_span, substitution)
    key = (_resolved(validator, receiver_type), template.name,
           tuple(_resolved(validator, substitution[name]) for name in sorted(positions)),
           template.unit_name)
    refused_keys = getattr(validator.tables, "refused_extension_keys", None)
    if refused_keys is not None and key in refused_keys:
        return True
    if not report:
        return any(non_error_type(substitution[name], structs, enums) is not None
                   for name in positions)
    refused = False
    for name, note_span in positions.items():
        note = (f"the template uses the type parameter '{name}' as an error type here",
                note_span, template.filename)
        if reject_non_error_type(validator.reporter, substitution[name], site,
                                 structs, enums, note=note):
            refused = True
    if refused and refused_keys is not None:
        refused_keys.add(key)
    return refused


def refuses_iterator_answer(validator: 'TypeValidator', template, receiver_type,
                            substitution, site, report: bool) -> bool:
    """CE2447 for a type argument of this call that the `peek T` return of the template
    cannot answer: an iterator, or a `Result` of one.

    One instance is reported one time, at its first call that is not muted; a later call
    offers the code again. `report=False` asks the same question and emits nothing.
    """
    refused = {name: span for name, span in answer_parameters(
                   borrowed_return_of(template), template.ret_type, substitution).items()
               if owns_iterator_state(substitution[name])}
    if not refused or not report:
        return bool(refused)
    reporter = validator.reporter
    keys = validator.tables.refused_extension_keys
    key = ("peek return", _resolved(validator, receiver_type), template.name,
           tuple(_resolved(validator, substitution[name]) for name in sorted(substitution)),
           template.unit_name)
    if key in keys:
        reporter.offer_again(Counter({er.ERR.CE2447.code: 1}))
        return True
    for name, span in refused.items():
        reject_iterator_answer(reporter, name, substitution[name], site,
                               (span, template.filename))
    if not reporter.muted:
        keys.add(key)
    return True


def reject_uncloneable(validator: 'TypeValidator', call: 'ShirExpr', value_type) -> bool:
    """CE4018 or CE2431 when a value of `value_type` has no deep copy. True when refused.

    The one rule of `.clone()`, read by `.clone()` itself and by `clone_each`, which
    clones each lent item of an iterator (#1228).
    """
    from sushi_lang.semantics.typesys import holds_declared_resource

    def resolve(ty):
        from sushi_lang.semantics.type_resolution import resolve_unknown_type
        return resolve_unknown_type(ty, validator.struct_table.by_name,
                                    validator.enum_table.by_name)

    # One predicate (`holds_declared_resource`), and the type that answers it picks the
    # code: an opaque type parameter with no `Clone` (CE4018, #1070), or a handle.
    held: list = []
    if not holds_declared_resource(value_type, validator.drop_type_names,
                                   resolve=resolve, found=held):
        return False
    unpromised = [ty for ty in held if isinstance(ty, TypeParameter)]
    if unpromised:
        _reject_clone_of_opaque(validator, call, value_type, unpromised[0])
        return True

    er.emit_with(validator.reporter, er.ERR.CE2431, call.loc,
                 type=display_type(value_type)) \
        .help("a second owner of a handle is '.share()'; for a value that holds "
              "handles, build a new one from a '.share()' of each handle") \
        .emit()
    return True


def _reject_clone_of_opaque(validator: 'TypeValidator', call: 'ShirExpr',
                            receiver_type, param: TypeParameter) -> None:
    """CE4018: the receiver holds a type parameter that does not promise `Clone`.

    In a template check (#1070, R5) the parameter MAY hold a resource, so the body can
    clone a value that holds it only when the parameter promises `Clone`.
    """
    from sushi_lang.semantics.generics.opaque import explain_unpromised
    diagnostic = er.emit_with(validator.reporter, er.ERR.CE4018, call.loc,
                              type=display_type(receiver_type), param=param.written())
    explain_unpromised(diagnostic, "Clone", [param]).emit()


def extension_call_result_type(validator: 'TypeValidator', method):
    """What a resolved method call YIELDS: the bare return, or its channel Result.

    `resolution.call_yield`, the rule every callee kind reads. A perk-implementation
    method spells its return `ret` and an ExtensionMethod spells it `ret_type`.
    """
    from ..resolution import call_yield
    declared = getattr(method, "ret_type", None)
    if declared is None:
        declared = getattr(method, "ret", None)
    err_type = getattr(method, "err_type", None)
    intern_signature(validator, declared, err_type)
    return call_yield(validator, declared, err_type)


def _unhandled_channel_payload(receiver_type):
    """The payload when the receiver is a `Result` or a `Maybe` instance, else None.

    It reads the type identity, never the variant names: a user enum with `Ok`/`Err`
    variants is not a `Result` (docs/design/error-conversion.md section 4).
    """
    from sushi_lang.semantics.generics.results import is_result_enum, result_ok_err
    from sushi_lang.semantics.type_predicates import is_instance_of

    if is_result_enum(receiver_type):
        return result_ok_err(receiver_type)[0]
    if isinstance(receiver_type, EnumType) and is_instance_of(receiver_type, "Maybe"):
        some_variant = receiver_type.get_variant("Some")
        if some_variant is not None and len(some_variant.associated_types) == 1:
            return some_variant.associated_types[0]
    return None


def reject_unhandled_channel_chain(validator: 'TypeValidator', method: str, receiver_type,
                                   loc, receiver_loc, called: Optional[str]) -> bool:
    """CE2515, the resolution FALLBACK of ruling 5.

    Fires only when resolution missed on a Result/Maybe receiver AND the method exists
    on the payload type -- which is what tells an unhandled channel from a typo. The
    diagnostic is relational: the primary names the missing method, the note points at
    the call that returned the wrapper (`receiver_loc`; `called` is its method name), and
    the help spells the fix: `??` for a Result, `.or_err(nom e)??` for a Maybe, because
    `??` takes a Result only.
    """
    from sushi_lang.semantics.type_predicates import is_instance_of

    payload = _unhandled_channel_payload(receiver_type)
    if payload is None or not _method_exists_on(validator, payload, method):
        return False

    diag = er.emit_with(validator.reporter, er.ERR.CE2515, loc,
                        method=method, wrapper=display_type(receiver_type))
    if receiver_loc is not None:
        diag.note_at("the unhandled channel comes from this call", receiver_loc)
    if is_instance_of(receiver_type, "Maybe"):
        fix = (f" -- e.g. '{called}().or_err(nom <error value>)??.{method}()'"
               if called else "")
        diag.help("handle the Maybe first: match on it, '.realise(default)', or give it "
                  f"an error value and propagate with '.or_err(nom e)??'{fix}").emit()
        return True
    fix = f" -- e.g. '{called}()??.{method}()'" if called else ""
    diag.help("handle the channel first: match on it, '.realise(default)', or "
              f"propagate with '??'{fix}").emit()
    return True


def reject_call_of_drop(validator: 'TypeValidator', loc: Span, receiver_type,
                        method: str) -> bool:
    """CE4020: a written call of the `drop` method of the predefined `Drop` perk (#1198).

    The compiler runs `drop()` at the scope exit, one time for each value, and the
    contract's `poke self` cannot end the receiver's life. The rule reads the PERK that
    gives the method, so a `drop` of a user perk stays an ordinary method.
    """
    from sushi_lang.semantics.passes.collect.perks import PerkCollector
    perk = validator.perk_impl_table.providing_perk(receiver_type, method)
    if perk != PerkCollector.DROP_PERK:
        return False
    er.emit_with(validator.reporter, er.ERR.CE4020, loc,
                 type=display_type(receiver_type)) \
        .help("to end the value early, let it leave its scope, give it to a function "
              "with 'nom', or declare a 'nom self' method on the type (as 'close()' "
              "on a stdlib handle)") \
        .emit()
    return True


def explain_unpromised_method(validator: 'TypeValidator', diag, receiver_type,
                               method_name: str) -> None:
    """The note and the help of CE2008 on an opaque type parameter (#1070).

    The body knows the methods its constraints promise and nothing more, so the fix is a
    constraint: the help names the perks that declare a method of this name.
    """
    from sushi_lang.semantics.generics.opaque import (
        bound_hint, bound_word, note_opaque, providing_perks)
    if not (isinstance(receiver_type, TypeParameter) and receiver_type.is_opaque):
        return
    note_opaque(diag, receiver_type)
    perks = providing_perks(validator.perk_table, method_name)
    statics = providing_perks(validator.perk_table, method_name, static=True)
    if perks:
        choices = " or ".join(bound_hint(receiver_type, perk) for perk in perks)
        diag.help(f"add a {bound_word(receiver_type)} that provides '{method_name}': "
                  f"{choices}")
    elif statics:
        owners = " and ".join(f"'{perk}'" for perk in statics)
        diag.help(f"'{method_name}' is a static method of {owners}: call it as "
                  f"'{display_type(receiver_type)}.{method_name}(...)'")
    else:
        diag.help(f"no perk declares '{method_name}'; a type parameter has the methods "
                  f"of its constraints and nothing more")


def _marker_refused(validator: 'TypeValidator', receiver_type, method_name: str) -> bool:
    """An implementation gives the type `method_name` with the other static marker than
    the contract of its perk: the contract check refused it (CE4014) and said so there.
    The same is true after CE0101, which drops a second contract method of one name: the
    kept method can have the other marker.
    A call that asks for the contract's marker (in a copy of a template whose constraint
    promised it) adds nothing (#1475). Read from the tables, so the order of the checks
    does not matter."""
    from sushi_lang.semantics.generics.types import TypeParameter
    if isinstance(receiver_type, TypeParameter):
        return False
    table = validator.perk_impl_table
    for static in (True, False):
        if table.get_method(receiver_type, method_name, static=static) is None:
            continue
        perk = validator.perk_table.get(
            table.providing_perk(receiver_type, method_name, static=static) or "")
        if perk is not None and any(m.name == method_name and m.is_static != static
                                    for m in perk.methods):
            return True
    return False


def declaration_was_refused(validator: 'TypeValidator', receiver_type,
                            method_name: str) -> bool:
    """The collect pass refused this method's declaration, and said so there.

    An extension (#808) and a perk implementation (#860, #864) keep one record each,
    by the same key. A refused `T[]` or `Iterator@(T)` template is recorded under its
    element base key, which every array or iterator receiver can reach (#1442). A
    refused concrete perk implementation is recorded under its instance name, so the
    instance is asked first and the base second (#1492).
    """
    if (_marker_refused(validator, receiver_type, method_name)
            or _bound_names_no_perk(receiver_type)
            or _contract_missed(validator, receiver_type, method_name)):
        return True
    return any(record.was_refused(key, method_name)
               for key in refusal_keys(receiver_type)
               for record in (validator.generic_extension_table,
                              validator.tables.generic_perk_impls))


def _bound_names_no_perk(receiver_type) -> bool:
    """A constraint of the opaque parameter names no perk: CE4003 at the bound is the one
    fault, and a call on the parameter reads a promise that does not exist."""
    return isinstance(receiver_type, TypeParameter) and receiver_type.bound_names_no_perk


def _contract_missed(validator: 'TypeValidator', receiver_type, method_name: str) -> bool:
    """An implementation that the type has misses `method_name`, which its contract
    declares, or misses a method and omits the default `method_name`: CE4005 at the
    implementation is the one diagnostic, and the call is the same fault. A template answers only for an instance that meets its target bounds, so a call
    on an instance that fails a bound keeps its own fault. Read from the tables, so the
    order of the checks does not matter."""
    from sushi_lang.semantics.generics.perk_copies import template_base
    from sushi_lang.semantics.passes.collect.perks import perk_type_name
    if isinstance(receiver_type, TypeParameter):
        return False
    table = validator.perk_impl_table
    type_name = perk_type_name(receiver_type)
    impls = [held.impl for held in table.held(type_name=type_name)
             if not held.is_default] if type_name else []
    base, args = template_base(receiver_type)
    if base and args and validator.tables.generic_perk_impls:
        impls += [template.impl
                  for template in validator.tables.generic_perk_impls.templates(base)
                  if len(template.type_params) == len(args)
                  and target_bounds_hold(template.target_bounds, args,
                                         validator.tables.holds_bound)]
    return any(_misses(table, impl, method_name) for impl in impls)


def _misses(table, impl, method_name: str) -> bool:
    """`impl` misses `method_name`, or misses another method and so gets no copy of the
    default `method_name` (`materialize_default_methods`)."""
    missing = table.missing_methods(impl)
    if method_name in missing:
        return True
    return bool(missing) and any(sig.name == method_name
                                 for sig in table.omitted_defaults(impl))


# The validation half of each built-in family, in the table's order. The claim is the
# registry's and is written once; what stands here is the CHECK that follows it.


def _method_exists_on(validator: 'TypeValidator', payload, method_name: str) -> bool:
    """Whether a method of this name would resolve on the payload type."""
    from sushi_lang.semantics.generics.builtin_methods import builtin_method_exists

    if builtin_method_exists(payload, method_name, validator.derived_methods):
        return True
    if validator.extension_table.get_method(payload, method_name) is not None:
        return True
    if validator.perk_impl_table.get_method(payload, method_name) is not None:
        return True
    if (_element_templates(validator, payload, method_name)
            or _element_templates(validator, payload, method_name, method_generic=True)):
        return True
    base_name = getattr(payload, "generic_base", None)
    if base_name is not None:
        if validator.generic_extension_table.find_applicable(
                base_name, method_name, payload.name) is not None:
            return True
    return False
