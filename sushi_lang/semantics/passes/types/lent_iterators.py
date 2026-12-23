"""The typecheck half of the parameter that takes a lent iterator: the lent row of a call.

The row holds the argument index of each parameter of the callee that takes a lent
iterator (docs/design/ir.md 7.3). The rule is `semantics/lent_iterator_params.py`'s, and
it reads the parameters as written. A copy of a generic template has the substituted
types, so the row of a call of a copy reads the parameters of its template: an extension
template or a generic perk implementation. The opaque poke row and the cloned row compare the
two.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from sushi_lang.semantics.generics.extension_targets import perk_template_id
from sushi_lang.semantics.lent_iterator_params import (
    cloned_params, holds_lent_iterator, lent_iterator_positions, opaque_poke_positions,
    written_type_of)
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


def record_call_opaque_pokes(validator: 'TypeValidator', call: Any, callee: Any) -> None:
    """The opaque poke row of the SHIR `call` of `callee`, a declaration or an instance: a
    parameter of a copy of a function has its written type, and a parameter of a copy of a
    method has the type of its template."""
    params = getattr(callee, "params", None) or ()
    declared = getattr(_written_callee(validator, callee), "params", None) or ()
    positions = opaque_poke_positions(params, [written_type_of(param) for param in declared])
    validator.body_answers().record_opaque_pokes(call.shir_id, positions)


def record_call_cloned_params(validator: 'TypeValidator', call: Any, callee: Any,
                              template: Any) -> None:
    """The cloned row of the SHIR `call` of `callee`, as `record_call_opaque_pokes` reads the
    types. `template` is the generic function that `callee` is a copy of, or `callee`."""
    params = getattr(callee, "params", None) or ()
    written = _written_callee(validator, callee)
    file = getattr(template if written is callee else written, "filename", None)
    validator.body_answers().record_cloned_params(
        call.shir_id, cloned_params(params, getattr(written, "params", None) or (), file))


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
