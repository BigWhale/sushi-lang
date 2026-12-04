"""The typecheck half of the parameter that takes a lent iterator: the lent row of a call.

The row holds the argument index of each parameter of the callee that takes a lent
iterator (docs/design/ir.md 7.3). The rule is `semantics/lent_iterator_params.py`'s, and
it reads the parameters as written. A copy of a generic template has the substituted
types, so the row of a call of a copy reads the parameters of its template.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from sushi_lang.semantics.lent_iterator_params import (
    holds_lent_iterator, lent_iterator_positions)
from sushi_lang.semantics.passes.collect.functions import ExtensionMethod
from sushi_lang.semantics.typesys import FunctionType

if TYPE_CHECKING:
    from . import TypeValidator


def record_call_lent_positions(validator: 'TypeValidator', call: Any, callee: Any) -> None:
    """The lent row of the SHIR `call` of `callee`: a declaration or a signature, or the
    template of a generic function. An extension method that is a copy reads its template."""
    written = _written_extension(validator, callee) if isinstance(callee, ExtensionMethod) \
        else callee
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


def _written_extension(validator: 'TypeValidator', method: ExtensionMethod) -> Any:
    """The generic template that `method` is a copy of, or `method` itself. A copy keeps
    the name, the unit and the span of its template."""
    template = _template_at(validator, method.name, method.unit_name, method.loc)
    return method if template is None else template


def _template_at(validator: 'TypeValidator', name: str, unit: Optional[str],
                 loc: Any) -> Optional[Any]:
    if loc is None:
        return None
    for templates in validator.generic_extension_table.by_type.values():
        for (template_name, _key, template_unit), template in templates.items():
            if template_name == name and template_unit == unit and template.loc == loc:
                return template
    return None
