"""The units that declare a method of a name: the extension and perk tables of the pass."""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from sushi_lang.semantics.passes.types import TypeValidator


def declaring_units(validator: TypeValidator, name: str) -> frozenset[Optional[str]]:
    """The units that declare an extension or a perk method of this name.

    The answer reads the name alone, because the receiver type is not known here.
    """
    units: set[Optional[str]] = set()
    for methods in validator.extension_table.by_type.values():
        units.update(record.unit_name for record in methods.get(name, ()))
    for table in validator.generic_extension_table.by_type.values():
        units.update(unit for (method, _key, unit) in table if method == name)
    units.update(entry.held.unit_name
                 for entry in validator.perk_impl_table.methods_of(name=name))
    # A method of a generic-target template has a copy only when a question reached it
    # (#1524): the template declares it.
    templates = validator.tables.generic_perk_impls
    if templates:
        units.update(template.unit_name for template in templates.held()
                     if next(templates.template_methods(template, name=name), None) is not None)
    return frozenset(units)
