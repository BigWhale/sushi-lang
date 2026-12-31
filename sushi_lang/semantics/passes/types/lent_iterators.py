"""The typecheck half of the parameter that takes a lent iterator: the lent row of a call.

The row holds the argument index of each parameter of the callee that takes a lent
iterator (docs/design/ir.md 7.3). The rule is `semantics/lent_iterator_params.py`'s, and
it reads the parameters as written. A copy of a generic template has the substituted
types, so the row of a call of a copy reads the parameters of its template: an extension
template or a generic perk implementation. The type parameter row reads them too.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from sushi_lang.semantics.generics.extension_targets import perk_template_id
from sushi_lang.semantics.borrowed_return import RECEIVER_POSITION
from sushi_lang.semantics.lent_iterator_params import (
    TypeParameterSite, bound_type_parameter, holds_lent_iterator, lent_iterator_positions,
    type_parameter_sites)
from sushi_lang.semantics.passes.collect.functions import ExtensionMethod
from sushi_lang.semantics.typesys import FunctionType

if TYPE_CHECKING:
    from . import TypeValidator


def record_call_lent_positions(validator: 'TypeValidator', call: Any, callee: Any) -> None:
    """The lent row of the SHIR `call` of `callee`: a declaration or a signature, or the
    template of a generic function. A copy of a template reads the template."""
    written = _written_callee(validator, callee)
    positions = lent_iterator_positions(getattr(written, "params", None) or ())
    validator.body_answers().record_lent_positions(call.shir_id, positions)


def record_value_lent_positions(validator: 'TypeValidator', call: Any,
                                called: FunctionType) -> None:
    """The lent row of the SHIR `call` of a function value: the declared modes and the
    parameter types of its function type."""
    positions = frozenset(
        index for index, (ty, mode) in enumerate(zip(called.param_types, called.modes,
                                                     strict=True))
        if holds_lent_iterator(ty, mode.consumes))
    validator.body_answers().record_lent_positions(call.shir_id, positions)


def record_call_type_parameters(validator: 'TypeValidator', call: Any, callee: Any,
                                template: Any) -> None:
    """The type parameter row of the SHIR `call` of `callee`: each parameter, and the
    receiver, whose written type binds a type parameter. A parameter of a copy of a function
    has its written type, and a parameter of a copy of a method has the type of its template.
    `template` is the generic function that `callee` is a copy of, or `callee`."""
    written = _written_callee(validator, callee)
    file = getattr(template if written is callee else written, "filename", None)
    sites = type_parameter_sites(getattr(written, "params", None) or (), file)
    target = getattr(written, "target_type", None)
    if bound_type_parameter(target) is not None:
        sites = (TypeParameterSite(RECEIVER_POSITION, "self", target,
                                   getattr(written, "target_type_span", None), file), *sites)
    validator.body_answers().record_type_parameters(call.shir_id, sites)


def _written_callee(validator: 'TypeValidator', callee: Any) -> Any:
    """The method of the generic template that `callee` is a copy of, or `callee` itself.

    A copy of an extension template keeps the name, the unit and the span of the template.
    A copy of a method of a generic perk implementation keeps the identity of the
    implementation (`template_id`) and the name of the method.
    """
    if isinstance(callee, ExtensionMethod):
        found = _extension_template(validator, callee)
    else:
        found = _perk_template_method(validator, callee)
    return callee if found is None else found


def _extension_template(validator: 'TypeValidator', method: ExtensionMethod) -> Optional[Any]:
    if method.loc is None:
        return None
    for templates in validator.generic_extension_table.by_type.values():
        for (name, _key, unit), template in templates.items():
            if name == method.name and unit == method.unit_name and template.loc == method.loc:
                return template
    return None


def _perk_template_method(validator: 'TypeValidator', method: Any) -> Optional[Any]:
    """The method of the generic perk implementation that `method` is a copy of.

    A perk method with a `nom Iterator@(...)` parameter is legal on a concrete
    implementation. Only the generic case, a `nom T` parameter in `extend Box@(T) with P:`
    where the copy has `T = Iterator@(...)`, is refused today (CE4004).
    """
    template_id = getattr(method, "template_id", None)
    if template_id is None:
        return None
    templates = validator.tables.generic_perk_impls
    for template in templates.held():
        if perk_template_id(template) == template_id:
            return next(templates.template_methods(template, name=method.name), None)
    return None
