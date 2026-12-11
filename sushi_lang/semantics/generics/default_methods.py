"""The one place that makes the copy of a default body of a perk (#1476).

A perk method can carry a default body. An implementation that omits the method gets a
copy of the default with `Self` replaced by the implementing type, when a question first
reaches the method (#1516): a lookup of the perk-implementation table misses for it, and
the cut on a miss (`PerkCopies`) asks here. A default that no call reaches has no copy.
Each copy is one synthesized `ExtendWithDef`, and it lives in the unit of the PERK (PC18):
the body passes of that unit resolve the names of the body (its private helpers and its
`use` aliases). The block goes into the default slot of the perk-implementation table
(`PerkImplementationTable.register_defaults`), so every reader of the table sees the copy.

`materialize_default_methods` serves the four shapes: a concrete implementation, a
concrete instance of a generic type that a late cut reaches, and the copies of a
generic-target and of an array-target template. `tests/unit/test_default_copy_is_one.py`
is the gate.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from sushi_lang.semantics.ast import ExtendWithDef, FuncDef
    from sushi_lang.semantics.typesys import Type


def materialize_default_methods(impl: 'ExtendWithDef', target_type: 'Type',
                                tables: Any, substitutor: Any,
                                method: str) -> Optional['ExtendWithDef']:
    """The block with the copy of the default `method` that `impl` omits, for
    `target_type`.

    `target_type` is the resolved type of the implementation. None when `impl` omits no
    default of that name, and when it misses a method with no default: that is its one
    fault (CE4005), and a default that calls the missing method has nothing to call. The
    block is not registered: the caller registers it in the default slot beside the
    implementation that it completes.
    """
    from sushi_lang.semantics.ast import ExtendWithDef

    omitted = [sig for sig in tables.perk_impls.omitted_defaults(impl) if sig.name == method]
    if not omitted or tables.perk_impls.missing_methods(impl):
        return None
    perk = impl.perk_name
    unit = tables.perks.units.get(perk)
    filename = tables.perks.files.get(perk)
    methods = [_copy(sig.default, target_type, perk, unit, filename, substitutor)
               for sig in omitted]
    # The key of the copy of the perk for the type: the growth rule reads the chain
    # through it (#1505).
    from sushi_lang.semantics.generics.extension_targets import perk_copy_key
    key = perk_copy_key(target_type, perk)
    for copy in methods:
        copy.instance_key = key
    return ExtendWithDef(
        loc=impl.loc, target_type=target_type, perk_name=perk, methods=methods,
        target_type_span=impl.target_type_span, perk_name_span=impl.perk_name_span,
        is_synthesized=True, is_default_block=True)


def _copy(default: 'FuncDef', target_type: 'Type', perk: str, unit: Optional[str],
          filename: Optional[str], substitutor: Any) -> 'FuncDef':
    """One default body, with `Self` replaced by `target_type` in its signature and body.

    The body is a copy of its own (the substitution of the monomorphizer with no type
    parameter), so the stamps of the passes are per copy. The substitutor puts the target in
    the place of `Self` in each written type BEFORE it interns the type, so no instance over
    `Self` (`Maybe@(Self)`, `(Self, i32)`) reaches a program table. The copy keeps the spans of the
    default and carries its template identity, so a fault that the check at the perk
    reported is not reported again.
    """
    from sushi_lang.semantics.channel import has_channel
    from sushi_lang.semantics.generics.extension_targets import perk_default_template_id
    from sushi_lang.semantics.generics.extensions import cutting
    from sushi_lang.semantics.generics.monomorphize.transformer import substituted_param
    from sushi_lang.semantics.receiver import normalize_method, substitute_receiver

    with cutting(substitutor, filename, target_type):
        body = substitutor.with_receiver(target_type).substitute_body(default.body, {})
    copy = replace(
        default,
        params=[substituted_param(param, substitute_receiver(param.ty, target_type))
                for param in default.params],
        ret=substitute_receiver(default.ret, target_type),
        err_type=substitute_receiver(default.err_type, target_type),
        body=body,
        written_channel=has_channel(default),
        is_synthesized=True,
        instance_of=default.name,
        template_id=perk_default_template_id(unit, perk, default.name))
    normalize_method(copy, target_type)
    return copy
