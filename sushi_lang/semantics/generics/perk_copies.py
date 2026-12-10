"""The one seam that cuts the copy of a perk implementation on a miss (#699).

`extend T[] with P` covers every dynamic array. An array type has no instantiation set:
`i32[]` is written, inferred and nested anywhere. `extend Box@(T) with P` covers every
instance of `Box`, and a late instance (a generic call that only its arguments solve, which
the `typecheck` pass types on SHIR) comes after the cut per instantiation
(`for_each_instantiation`). So the copy for one type is cut when a lookup of the
perk-implementation table misses for it (`PerkImplementationTable.on_perk_miss`), and every
reader of the table -- a method call, a constraint, a contract walk, the hash override --
agrees with no edit.

A cut copy is registered at once, so the lookup that asked answers. Its BODY waits on
`pending` until the analyzer places it in the home unit of its template and checks it,
after the per-unit loop, so no body is checked twice.
"""
from __future__ import annotations

from typing import Any, List, Optional, Set, Tuple

from sushi_lang.semantics.typesys import DynamicArrayType, Type


def template_base(target: Type) -> Tuple[Optional[str], tuple]:
    """The key of the templates that can cover `target`, and its type arguments."""
    from sushi_lang.semantics.generics.extension_targets import ARRAY_BASE_KEY
    if isinstance(target, DynamicArrayType):
        return ARRAY_BASE_KEY, (target.base_type,)
    return (getattr(target, "generic_base", None),
            tuple(getattr(target, "generic_args", None) or ()))


def answering_templates(perk_impls: Any, templates: Any, base: str, *,
                        perk: Optional[str] = None,
                        method: Optional[str] = None) -> List[Any]:
    """The templates of `base` that give `perk`, or that give `method` (a method they
    write, or a default of their perk that they omit)."""
    return [template for template in templates.templates(base)
            if (perk is None or template.impl.perk_name == perk)
            and (method is None or perk_impls.template_gives(template, method))]


class PerkCopies:
    """The `on_perk_miss` hook: cut the templates that answer one question."""

    def __init__(self, tables: Any, substitutor: Any) -> None:
        self.tables = tables
        self.substitutor = substitutor
        # (template, copy) pairs whose body is not placed and checked yet. The copy is a
        # `PerkImplCopy`: the block of default copies goes with it.
        self.pending: List[Tuple[Any, Any]] = []
        # The blocks of default copies of a WRITTEN implementation, cut on a miss, whose
        # bodies are not placed and checked yet (#1476).
        self.pending_defaults: List[Any] = []
        # The (type, perk) pairs already asked about: a second miss is a real miss.
        self._asked: Set[Tuple[str, str]] = set()

    def __call__(self, target: Type, *, perk: Optional[str] = None,
                 method: Optional[str] = None) -> bool:
        """Cut the copy of each template of `perk`, or of each that gives `method`.

        Only a template that answers the question is cut: a method call on a `u8[]` in
        a stdlib body asks about `len`, and no template's body is checked for a type no
        question needed.
        """
        from sushi_lang.semantics.generics.extensions import (
            bounds_hold_for, monomorphize_perk_impl)
        from sushi_lang.semantics.passes.collect.perks import perk_type_name

        type_name = perk_type_name(target)
        if type_name is None:
            return False
        cut = method is not None and self._cut_written_defaults(target, type_name, method)
        base, type_args = template_base(target)
        if base is None:
            return cut

        perk_impls = self.tables.perk_impls
        for template in answering_templates(perk_impls, self.tables.generic_perk_impls, base,
                                            perk=perk, method=method):
            perk_name = template.impl.perk_name
            if (type_name, perk_name) in self._asked:
                continue
            self._asked.add((type_name, perk_name))
            if (perk_impls.implements(type_name, perk_name)
                    or not bounds_hold_for(template, type_args, self.tables)):
                continue
            copy = monomorphize_perk_impl(template, target, type_args,
                                          substitutor=self.substitutor)
            if perk_impls.register(copy.impl, type_name, unit_name=template.unit_name):
                if copy.defaults is not None and not perk_impls.register_defaults(
                        copy.defaults, type_name,
                        unit_name=self.tables.perks.units.get(perk_name)):
                    copy = copy._replace(defaults=None)
                self.pending.append((template, copy))
                cut = True
        return cut

    def _cut_written_defaults(self, target: Type, type_name: str, method: str) -> bool:
        """The default copies of a written implementation of `type_name` whose perk gives
        `method` as a default that it omits (#1476). The analyzer cuts them for each
        implementation it holds; an instance that the typecheck pass reaches late (an
        inferred generic call) is asked here first."""
        from sushi_lang.semantics.ast_walk import is_written
        from sushi_lang.semantics.generics.default_methods import materialize_default_methods

        perk_impls = self.tables.perk_impls
        cut = False
        for held in list(perk_impls.held(type_name=type_name)):
            key = (type_name, held.perk_name)
            if (held.is_default or not is_written(held.impl)
                    or perk_impls.has_defaults(*key)
                    or not any(sig.name == method
                               for sig in perk_impls.omitted_defaults(held.impl))):
                continue
            block = materialize_default_methods(held.impl, target, self.tables,
                                                self.substitutor)
            if block is not None and perk_impls.register_defaults(
                    block, type_name, unit_name=self.tables.perks.units.get(held.perk_name)):
                self.pending_defaults.append(block)
                cut = True
        return cut

    def take_pending(self) -> List[Tuple[Any, Any]]:
        """Hand over the copies cut since the last call."""
        pending, self.pending = self.pending, []
        return pending

    def take_pending_defaults(self) -> List[Any]:
        """Hand over the blocks of default copies cut since the last call."""
        pending, self.pending_defaults = self.pending_defaults, []
        return pending
