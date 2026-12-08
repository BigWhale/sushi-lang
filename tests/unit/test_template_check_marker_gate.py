"""The check of a template reads the marker gate of its unit.

A template in a bundled stdlib unit may call a stdlib-only intrinsic (CE0165 is for
every other unit), so the validator of the check must carry the gate of the unit's
validator (#1436). The test builds the validator over empty tables; it does not start
the compiler.
"""
from __future__ import annotations

from types import SimpleNamespace

from sushi_lang.internals.report import Reporter
from sushi_lang.semantics.passes.collect.dont_panic import MarkerGate
from sushi_lang.semantics.passes.types.templates import _Check, _checker

_TABLES = ("constants", "structs", "enums", "funcs", "externals", "extensions",
           "generic_enums", "generic_structs", "generic_extensions", "generic_funcs",
           "perks", "perk_impls", "derived_methods", "visibility")


def test_the_check_of_a_template_keeps_the_gate_of_its_unit():
    gate = MarkerGate(allowed=True, stdlib=True)
    tables = SimpleNamespace(**{name: None for name in _TABLES})
    unit_validator = SimpleNamespace(
        reporter=Reporter(), current_unit_name="collections/strings",
        monomorphized_functions={}, in_library_unit=False, namespaces=object(),
        shir=None, next_stage=None, program_failed=lambda: False, marker_gate=gate)
    check = _Check(unit_validator, SimpleNamespace(tables=tables), 0)
    assert _checker(check, {}).marker_gate is gate
