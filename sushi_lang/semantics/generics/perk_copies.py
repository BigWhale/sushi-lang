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

A copy whose target grows without end (`extend@(T) Wrap@(T) with P` whose method calls a
method of `Wrap@(Wrap@(T))`) is CE0151 at the call that asked for it (#1505): the growth
rule of a generic function judges it (`generics/instance_growth.py`). The call is the
`asker` (`asked_at`): its site, and the key of the copy whose body makes the call. A call
that a copy already answers records the same two (`record_perk_call`), so the chain of
copies goes up to the first call.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator, List, Optional, Set, Tuple

from sushi_lang.semantics.typesys import Type


def template_base(target: Type) -> Tuple[Optional[str], tuple]:
    """The key of the perk templates that can cover `target`, and its type arguments: the
    element base key of a `T[]` (`extend@(T) T[] with P`) with the element, else the
    generic base of an instance with its arguments. Each reader of the templates of a
    type asks this one helper (#1500)."""
    from sushi_lang.semantics.generics.extension_targets import (
        element_base_key, target_element)
    element_key = element_base_key(target)
    if element_key is not None:
        return element_key, (target_element(target),)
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


def _program_hook(table: Any) -> Optional["PerkCopies"]:
    """The `PerkCopies` of a perk-implementation table, or None (no hook is armed)."""
    from sushi_lang.semantics.passes.collect.perks import PerkImplementationTable
    if not isinstance(table, PerkImplementationTable):
        return None
    hook = table.on_perk_miss
    return hook if isinstance(hook, PerkCopies) else None


@contextmanager
def asked_at(validator: Any, span: Any) -> Iterator[None]:
    """A miss of the perk table of `validator` in this block is asked at `span`, in the
    body that the validator checks: the copy `body_instance_key`, or a written body."""
    hook = _program_hook(validator.perk_impl_table)
    if hook is None:
        yield
        return
    saved = hook.asker
    hook.asker = ((span, validator.reporter.filename), validator.body_instance_key)
    try:
        yield
    finally:
        hook.asker = saved


def record_perk_call(validator: Any, receiver: Type, method: str, span: Any) -> None:
    """A call at `span` that a perk implementation answers: the copy of that perk for the
    receiver gets the call as its site and the asking copy as its parent, the first ones
    only. So the note of CE0151 is at the first call of the chain (#1505)."""
    table = validator.perk_impl_table
    hook = _program_hook(table)
    if hook is None or not hook.judges_growth:
        return
    from sushi_lang.semantics.generics.extension_targets import perk_copy_key
    perk = table.providing_perk(receiver, method)
    if perk is None:
        return
    monomorphizer = hook.monomorphizer
    key = perk_copy_key(receiver, perk)
    monomorphizer.record_copy_site(key, (span, validator.reporter.filename),
                                   validator.body_instance_key)
    # A copy cut for an instance before its call (`monomorphize_all_perk_impls`) is
    # judged again now that its chain has a parent.
    template = monomorphizer.judged_template(key)
    if template is not None:
        judge_perk_copy(monomorphizer, template, receiver, perk, method)


def judge_perk_copy(monomorphizer: Any, template: object, target: Type, perk: str,
                    method: Optional[str], *, force: bool = False) -> bool:
    """The growth rule (CE0151) for the copy of a perk template for `target`: `template`
    is its identity (`perk_template_id`), and `method` the method that the call asks for,
    or None. True when refused."""
    from sushi_lang.semantics.generics.extension_targets import perk_copy_key
    from sushi_lang.semantics.generics.type_display import display_type
    kind, name = (("method", method) if method is not None
                  else ("implementation of the perk", perk))
    instance = display_type(target) + (f".{method}" if method is not None else "")
    return monomorphizer.refuses_growth(perk_copy_key(target, perk), template,
                                        template_base(target)[1], kind, name, instance,
                                        force=force)


class PerkCopies:
    """The `on_perk_miss` hook: cut the templates that answer one question.

    `judges_growth` is False for the hook of an overlay (`template_scope`): a copy that
    it cuts is never placed, so it makes no chain.
    """

    def __init__(self, tables: Any, monomorphizer: Any, *,
                 judges_growth: bool = True) -> None:
        self.tables = tables
        self.monomorphizer = monomorphizer
        self.substitutor = monomorphizer.substitutor
        self.judges_growth = judges_growth
        # The call that asks now, as ((span, file), key of the asking copy), or None.
        self.asker: Optional[Tuple[tuple, object]] = None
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
            refused = self._refuses_growth(template, target, method)
            copy = monomorphize_perk_impl(template, target, type_args,
                                          substitutor=self.substitutor)
            if perk_impls.register(copy.impl, type_name, unit_name=template.unit_name):
                if copy.defaults is not None and not perk_impls.register_defaults(
                        copy.defaults, type_name,
                        unit_name=self.tables.perks.units.get(perk_name)):
                    copy = copy._replace(defaults=None)
                # A refused copy answers the call, and no body of the chain is placed.
                if not refused:
                    self.pending.append((template, copy))
                cut = True
        return cut

    def _refuses_growth(self, template: Any, target: Type, method: Optional[str], *,
                        force: bool = False) -> bool:
        """CE0151 when the copy of `template` for `target` makes its chain grow without
        end (#1505), or with `force` (the copy fixpoint stopped at its bound)."""
        if not self.judges_growth:
            return False
        from sushi_lang.semantics.generics.extension_targets import (
            perk_copy_key, perk_template_id)
        perk = template.impl.perk_name
        if self.asker is not None:
            self.monomorphizer.record_copy_site(perk_copy_key(target, perk), *self.asker)
        return judge_perk_copy(self.monomorphizer, perk_template_id(template), target,
                               perk, method, force=force)

    def refuse_pending(self) -> None:
        """CE0151 with no count for each copy that waits when the copy fixpoint stops at
        its bound: no body of the chain is placed."""
        for template, copy in self.take_pending():
            target = copy.impl.target_type
            self._refuses_growth(template, target, None, force=True)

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
