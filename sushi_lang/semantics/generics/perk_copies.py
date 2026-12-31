"""The one seam that cuts the copy of a perk implementation on a miss (#699).

`extend T[] with P` covers every dynamic array. An array type has no instantiation set:
`i32[]` is written, inferred and nested anywhere. `extend Box@(T) with P` covers every
instance of `Box`, and a late instance (a generic call that only its arguments solve, which
the `typecheck` pass types on SHIR) comes after the cut per instantiation
(`for_each_instantiation`). So the copy for one type is cut when a lookup of the
perk-implementation table misses for it (`PerkImplementationTable.on_perk_miss`), and every
reader of the table -- a method call, a constraint, a contract walk, the hash override --
agrees with no edit.

A question about the perk registers the HEADER of the copy: the implementation with no
method, so the type implements the perk. A question about a method cuts the copy of that
one method (#1524), as a call cuts the copy of a generic function: a method that no
question reaches has no copy, so a method that is never called cannot make its copies grow.
The backend calls one method of a predefined perk with no call in a body (`drop`, `eq`,
`compare`, `to_str`, `hash`), so the header cuts that method at once
(`IMPLICIT_METHODS`).

A reader of the `Drop` set (`semantics/drop_set.py`) looks up no type, so no lookup can
miss. That reader calls `register_drops` first, which asks about each instance that the
type tables gained since the last read (#1681).

A cut copy is registered at once, so the lookup that asked answers. Its BODY waits on
`pending` until the analyzer places it in the home unit of its template and checks it,
after the per-unit loop, so no body is checked twice.

The copy of a default body that an implementation omits is cut here too, on the first
question for the method (#1516), for a written implementation and for the copy of a
template alike. A default that no question reaches has no copy.

Each copy is judged by the growth rule of a generic function when it is cut
(`generics/instance_growth.py`): a copy whose chain grows without end is CE0151 at the call
that asked for it (#1505), and its body is not placed. The call is the `asker`
(`asked_at`): its site, and the key of the copy whose body makes the call.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from sushi_lang.semantics.generics.contracts import CONTRACT_METHOD
from sushi_lang.semantics.generics.extension_targets import perk_copy_key
from sushi_lang.semantics.typesys import Type

# The one method of each predefined perk that the backend calls with no call in a body:
# the destructor, the operators and the interpolation, and the derived hash.
IMPLICIT_METHODS: Dict[str, str] = {"Drop": "drop", "Hashable": "hash", **CONTRACT_METHOD}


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
        self.asker: Optional[Tuple[Optional[tuple], object]] = None
        # (template, block) pairs of method copies whose body is not placed and checked
        # yet.
        self.pending: List[Tuple[Any, Any]] = []
        # The blocks of default copies, cut on a miss, whose bodies are not placed and
        # checked yet (#1476, #1516).
        self.pending_defaults: List[Any] = []
        # The (type, perk) pairs already asked about: a second miss is a real miss.
        self._asked: Set[Tuple[str, str]] = set()
        # The (type, perk, method) triples already asked about.
        self._cut: Set[Tuple[str, str, str]] = set()
        # How many names of the struct table and of the enum table `register_drops` read.
        self._drop_marks: Tuple[int, int] = (0, 0)
        self._registers_drops = False

    def __call__(self, target: Type, *, perk: Optional[str] = None,
                 method: Optional[str] = None) -> bool:
        """Register the header of each template of `perk`, or of each that gives
        `method`, and cut the copy of `method`.

        Only a template that answers the question is cut: a method call on a `u8[]` in
        a stdlib body asks about `len`, and no template's body is checked for a type no
        question needed.
        """
        from sushi_lang.semantics.generics.extensions import bounds_hold_for
        from sushi_lang.semantics.passes.collect.perks import perk_type_name

        type_name = perk_type_name(target)
        if type_name is None:
            return False
        cut = False
        perk_impls = self.tables.perk_impls
        templates, type_args = self._templates_for(target, perk=perk, method=method)
        for template in templates:
            pair = (type_name, template.impl.perk_name)
            if pair not in self._asked:
                self._asked.add(pair)
                if (not perk_impls.implements(*pair)
                        and bounds_hold_for(template, type_args, self.tables)
                        and self.register_header(template, target, type_args)):
                    cut = True
            if method is not None and self._cut_method(template, target, type_args, method):
                cut = True
        # A default that the implementation omits, the header of a template just
        # registered included.
        if method is not None and self._cut_defaults(target, type_name, method):
            cut = True
        return cut

    def _templates_for(self, target: Type, *, perk: Optional[str] = None,
                       method: Optional[str] = None) -> Tuple[List[Any], tuple]:
        """The templates that answer a question about `target`, and its type arguments."""
        base, type_args = template_base(target)
        if base is None:
            return [], type_args
        return answering_templates(self.tables.perk_impls, self.tables.generic_perk_impls,
                                   base, perk=perk, method=method), type_args

    def register_drops(self) -> None:
        """Register the `Drop` of each instance that the type tables gained since the last
        call, and of each instance that the copy of such a `drop()` names in its turn.

        The growth rule judges the chain of these copies, in an overlay too, where nothing
        else ends it. An instance that a refused copy names is not asked about.
        """
        from sushi_lang.semantics.passes.finite_types import table_marks
        if (self._registers_drops
                or self._drop_marks == table_marks(self.tables.structs, self.tables.enums)):
            return
        saved, self._registers_drops = self.asker, True
        try:
            work: List[Tuple[Any, Optional[tuple]]] = [(ty, None) for ty in self._gained_instances()]
            while work:
                ty, parent = work.pop()
                key = perk_copy_key(ty, "Drop", IMPLICIT_METHODS["Drop"])
                self.asker = (self._site_of(ty, saved),
                              parent or self.monomorphizer.parents.get(ty.name))
                self._ask_for_drop(ty)
                gained = self._gained_instances()
                if not self.monomorphizer.was_refused(key):
                    work += [(each, key) for each in gained]
        finally:
            self.asker, self._registers_drops = saved, False

    def _ask_for_drop(self, ty: Any) -> None:
        """Register the `Drop` of one instance. An instance over an opaque type parameter,
        which only an overlay holds, gets the header alone: each copy of the template
        under check has the `Drop`, so the check reads it too, and no `drop()` is cut."""
        from sushi_lang.semantics.generics.opaque import holds_opaque
        if not holds_opaque(ty):
            self(ty, perk="Drop")
            return
        templates, type_args = self._templates_for(ty, perk="Drop")
        for template in templates:
            self.register_header(template, ty, type_args, header_only=True)

    def _gained_instances(self) -> List[Any]:
        """The generic instances that the type tables gained since the last call, last name
        first."""
        from sushi_lang.semantics.passes.finite_types import names_since, table_marks
        structs, enums = self.tables.structs, self.tables.enums
        new_structs, new_enums = names_since(structs, enums, self._drop_marks)
        self._drop_marks = table_marks(structs, enums)
        gained = {name: table.by_name[name]
                  for table, names in ((structs, new_structs), (enums, new_enums))
                  for name in names if name in table.by_name}
        return [gained[name] for name in sorted(gained, reverse=True)
                if getattr(gained[name], "generic_base", None)]

    def _site_of(self, ty: Any, asker: Optional[Tuple[Optional[tuple], object]]
                 ) -> Optional[tuple]:
        """Where the program names the instance `ty`, else where `asker` asks."""
        return self.monomorphizer.sites.get(ty.name) or (asker[0] if asker else None)

    def register_header(self, template: Any, target: Type, type_args: tuple, *,
                        header_only: bool = False) -> bool:
        """Register the header of the copy of `template` for `target`
        (`perk_copy_header`), and cut the method of a predefined perk that the backend
        calls (`IMPLICIT_METHODS`), but not with `header_only`. False when the pair has an
        implementation already."""
        from sushi_lang.semantics.generics.extensions import perk_copy_header
        from sushi_lang.semantics.passes.collect.perks import perk_type_name
        if not self.tables.perk_impls.register(perk_copy_header(template, target),
                                               perk_type_name(target),
                                               unit_name=template.unit_name,
                                               filename=template.filename):
            return False
        implicit = IMPLICIT_METHODS.get(template.impl.perk_name)
        if implicit is not None and not header_only:
            self._cut_method(template, target, type_args, implicit)
        return True

    def _cut_method(self, template: Any, target: Type, type_args: tuple,
                    method: str) -> bool:
        """Cut the copy of the written `method` of `template` for `target`, when the
        implementation of the pair is the header of a copy of `template`."""
        from sushi_lang.semantics.generics.extensions import monomorphize_perk_impl
        from sushi_lang.semantics.passes.collect.perks import perk_type_name
        perk_impls = self.tables.perk_impls
        type_name = perk_type_name(target)
        perk = template.impl.perk_name
        header = perk_impls.get(type_name, perk)
        if (header is None or header.copy_of is not template.impl
                or (type_name, perk, method) in self._cut):
            return False
        self._cut.add((type_name, perk, method))
        refused = self.monomorphizer.constraint_violations
        block = monomorphize_perk_impl(template, target, type_args,
                                       substitutor=self.substitutor, method=method)
        if block is None or not perk_impls.register_cut(block, type_name):
            return False
        self._record_asker(block)
        if self._places(block, refused):
            self.pending.append((template, block))
        return True

    def _cut_defaults(self, target: Type, type_name: str, method: str) -> bool:
        """The copy of the default `method` for each held implementation of `type_name`
        that omits it (#1476, #1516): a written implementation, or the copy of a template.
        A default that no question reaches has no copy."""
        from sushi_lang.semantics.generics.default_methods import materialize_default_methods

        perk_impls = self.tables.perk_impls
        cut = False
        for held in list(perk_impls.held(type_name=type_name)):
            if (held.is_default or held.is_cut
                    or perk_impls.has_default(type_name, held.perk_name, method)):
                continue
            refused = self.monomorphizer.constraint_violations
            block = materialize_default_methods(held.impl, target, self.tables,
                                                self.substitutor, method)
            if block is not None and perk_impls.register_defaults(
                    block, type_name, unit_name=self.tables.perks.units.get(held.perk_name)):
                self._record_asker(block)
                if self._places(block, refused):
                    self.pending_defaults.append(block)
                cut = True
        return cut

    def _judges(self) -> bool:
        """Does the growth rule judge a copy that is cut now?"""
        return self.judges_growth or self._registers_drops

    def _record_asker(self, block: Any) -> None:
        """The call that asks now names the copy in `block`: its site, and the copy whose
        body makes the call, the first ones only."""
        if self._judges() and self.asker is not None:
            site, parent = self.asker
            self.monomorphizer.record_copy_site(block.methods[0].instance_key, site, parent)

    def answered(self, method: Any) -> None:
        """A lookup in the call that asks now answered `method`: when it is the copy of a
        method, the call is one more asker of that copy (#1527)."""
        key = getattr(method, "instance_key", None)
        if self.judges_growth and self.asker is not None and key is not None:
            self.monomorphizer.record_asker(key, self.asker[0])

    def _places(self, block: Any, refused: int) -> bool:
        """Is the body of the copy in `block` placed and checked? Not when its cut refused
        an instance (`refused` is the count of refusals before the cut): the refusal
        stands, as for a function copy and an extension copy. Not when the growth rule
        refuses it. A copy that is not placed still answers its call."""
        if self.monomorphizer.constraint_violations != refused:
            return False
        return not self._refuses(block)

    def _refuses(self, block: Any, *, force: bool = False) -> bool:
        """The growth rule (CE0151) for the copy of one method in `block`, as for the copy
        of a generic function: the template is the method of its template. With `force`,
        the copy fixpoint stopped at its bound. True when refused."""
        if not self._judges():
            return False
        from sushi_lang.semantics.generics.type_display import display_type
        method = block.methods[0]
        return self.monomorphizer.refuses_growth(
            method.instance_key, (method.template_id, method.name),
            template_base(block.target_type)[1], "method", method.name,
            lambda: f"{display_type(block.target_type)}.{method.name}", force=force)

    def refuse_pending(self) -> None:
        """CE0151 with no count for each copy that waits when the copy fixpoint stops at
        its bound: no body of the chain is placed."""
        for _template, block in self.take_pending():
            self._refuses(block, force=True)
        for block in self.take_pending_defaults():
            self._refuses(block, force=True)

    def take_pending(self) -> List[Tuple[Any, Any]]:
        """Hand over the method copies cut since the last call."""
        pending, self.pending = self.pending, []
        return pending

    def take_pending_defaults(self) -> List[Any]:
        """Hand over the blocks of default copies cut since the last call."""
        pending, self.pending_defaults = self.pending_defaults, []
        return pending
