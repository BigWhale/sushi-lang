"""Generic constraint validation for Sushi compiler."""

from contextlib import contextmanager
from typing import Callable, Iterator, List, Optional, Sequence, Set, Tuple
from sushi_lang.semantics.typesys import Type, holds_declared_resource
from sushi_lang.semantics.drop_set import drop_type_names
from sushi_lang.semantics.ast import BoundedTypeParam
from sushi_lang.semantics.passes.collect import (
    PerkTable, PerkImplementationTable, StructTable, EnumTable)
from sushi_lang.semantics.passes.collect.perks import PerkCollector
from sushi_lang.semantics.passes.resolve import table_resolver
from sushi_lang.internals.report import Reporter, Span
from sushi_lang.internals import errors as er
from sushi_lang.semantics.generics.contract_walk import perk_override_of, template_covers
from sushi_lang.semantics.generics.contracts import CONTRACTS, operand_contract
from sushi_lang.semantics.generics.hashing import hash_override_of, hashability_of
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.generics.types import GenericTypeRef, TypeParameter


#: "Does this type satisfy this perk?" -- what a target bound asks of one argument.
BoundHolds = Callable[[Type, str], bool]


def target_bounds_hold(bounds: Sequence[BoundedTypeParam], type_args: Sequence[Type],
                       holds: BoundHolds) -> bool:
    """Does each type argument satisfy the target bound of its position? No diagnostic.

    The ONE answer to "does this extension or perk template apply to this instance"
    (#1070, R1): every cutter, every override and the call-site rung read it, so a
    derived override never names a method that has no copy. `holds` is
    `ConstraintValidator.holds_bound`. A template with no target bound asks nothing.
    The bounds and the arguments are index-aligned: a count that differs is a fault of
    the compiler, never an answer.
    """
    if len(bounds) != len(type_args):
        from sushi_lang.internals.errors import raise_internal_error
        raise_internal_error("CE0015", message=(
            f"{len(bounds)} target bounds against {len(type_args)} type arguments"))
    return all(holds(arg, perk)
               for bound, arg in zip(bounds, type_args, strict=True)
               for perk in bound.constraints or ())


def _answering(overridden: Callable[[Type], bool],
               answered: Optional[List[Type]]) -> Callable[[Type], bool]:
    """The override, which also puts each type that it answers into `answered`."""
    if answered is None:
        return overridden

    def recorded(ty: Type) -> bool:
        found = overridden(ty)
        if found:
            answered.append(ty)
        return found

    return recorded


class ConstraintValidator:
    """Validates perk constraints on generic types."""

    def __init__(
        self,
        perk_table: PerkTable,
        perk_impl_table: PerkImplementationTable,
        reporter: Reporter,
        generic_perk_impls=None,
        struct_table: Optional[StructTable] = None,
        enum_table: Optional[EnumTable] = None,
    ):
        """Initialize constraint validator."""
        self.perk_table = perk_table
        self.perk_impl_table = perk_impl_table
        self.reporter = reporter
        # The generic-target implementation templates (`GenericPerkImplTable`), when the
        # caller has them: a template answers for an instantiation whose copy is not cut yet.
        self.generic_perk_impls = generic_perk_impls
        # The struct and enum tables, for the derived answer (#696): the walk that says
        # whether a type has a derived hash runs here BEFORE the resolve pass, so it
        # resolves each written name against the tables as it goes.
        self.struct_table = struct_table
        self.enum_table = enum_table
        # The (type, perk) questions in progress. A template's target bound asks of the
        # type that its own answer is part of when the type is recursive, and that
        # question is answered yes while it is open: the other positions decide.
        self._asking: Set[Tuple[str, str]] = set()

    def satisfies(self, type_arg: Type, constraint_name: str) -> bool:
        """Does the type meet the constraint? No diagnostic: the one predicate.

        A perk requires its superperks too (PC16): the type meets each perk of the
        closure, so the monomorphizer refuses before it cuts a copy.
        """
        return all(self.holds_own(type_arg, perk)
                   for perk in self.perk_table.closure((constraint_name,)))

    def unmet_superperks(self, type_arg: Type, constraint_name: str) -> list:
        """The direct superperk edges that the type breaks, when it has the perk itself.

        Each pair is (a perk of the closure that the type has on its own, a direct
        superperk of that perk that the type does not have on its own): the one CE4022
        of each missing implementation, at the implementation that names it (PC16).
        """
        if not self.holds_own(type_arg, constraint_name):
            return []
        return [(perk, edge.name)
                for perk in self.perk_table.closure((constraint_name,))
                if self.holds_own(type_arg, perk)
                for edge in self.perk_table.direct_superperks(perk)
                if not self.holds_own(type_arg, edge.name)]

    def holds_own(self, type_arg: Type, constraint_name: str) -> bool:
        """Does the type meet this one perk, its superperks left out?

        A written instance (`GenericTypeRef`) is first resolved to its published type, so
        the template rung can read its base and recurse through a nested bound (#1523).
        """
        resolve = self._resolver()
        if resolve is not None and isinstance(type_arg, GenericTypeRef):
            type_arg = resolve(type_arg)
        key = (str(type_arg), constraint_name)
        if key in self._asking:
            return True
        self._asking.add(key)
        try:
            return (self.perk_impl_table.implements_type(type_arg, constraint_name)
                    or template_covers(self.generic_perk_impls, type_arg, constraint_name,
                                       self.holds_bound)
                    or self._derived_implements(type_arg, constraint_name))
        finally:
            self._asking.discard(key)

    def _resolver(self) -> Optional[Callable[[Type], Type]]:
        """The live resolver over the struct and enum tables, when the validator has them."""
        if self.struct_table is None or self.enum_table is None:
            return None
        return table_resolver(self.struct_table, self.enum_table)

    @contextmanager
    def reporting_to(self, reporter: Reporter) -> Iterator[None]:
        """Emit to `reporter` for the length of one check of a site."""
        saved, self.reporter = self.reporter, reporter
        try:
            yield
        finally:
            self.reporter = saved

    @contextmanager
    def reading(self, tables) -> Iterator[None]:
        """Answer over `tables` (an overlay) for the length of one check: its perk
        implementations, its templates and its types (#1474)."""
        saved = (self.perk_impl_table, self.generic_perk_impls, self.struct_table,
                 self.enum_table)
        self.perk_impl_table = tables.perk_impls
        self.generic_perk_impls = tables.generic_perk_impls
        self.struct_table = tables.structs
        self.enum_table = tables.enums
        try:
            yield
        finally:
            (self.perk_impl_table, self.generic_perk_impls, self.struct_table,
             self.enum_table) = saved

    def holds_bound(self, type_arg: Type, constraint_name: str) -> bool:
        """Does the type satisfy a bound? A perk that no unit declares holds (#1070).

        CE4003 is the one fault of such a bound, as of a constraint
        (`validate_constraint`).
        """
        return (self.perk_table.get(constraint_name) is None
                or self.satisfies(type_arg, constraint_name))

    def validate_constraint(
        self,
        type_arg: Type,
        constraint_name: str,
        span: Optional['Span'],
        filename: Optional[str] = None,
        note: Optional[tuple] = None,
        pack_index: Optional[int] = None,
        required_by: Optional[tuple] = None,
    ) -> bool:
        """Check if a type satisfies a single perk constraint.

        `pack_index` is the element's position in a type pack, and a refusal of a pack
        element takes the pack wording (CE2090) with the same note (#797).

        `span` and `filename` are the site that NAMES the refused instantiation, and
        `note` is `(span, filename)` of the constraint it violates (#579): the caret goes
        on the user's type, and the note on the `@(T: Loud)` that refused it, which may
        stand in another file -- a stdlib template's. `required_by` is
        `(message, span, filename)` of the written call that started the chain, when a
        copy named the instantiation.

        "Does the perk EXIST" is asked first. A name no unit declares is not a contract
        any type can fail, and this answer arrives before the unit's own -- the
        whole-program stop below ends the analysis here -- so CE4006 named a perk the
        program has not got, and only an UNCALLED generic ever reached the CE4003 that
        says so (#703).
        """
        if self.perk_table.get(constraint_name) is None:
            return True

        if not self.satisfies(type_arg, constraint_name):
            # A written implementation of the perk was refused, and that refusal is the
            # one diagnostic (#1521).
            if (self.perk_table.was_refused(type_arg, constraint_name)
                    or self._mute_for_superperk(type_arg, constraint_name)):
                return False
            if pack_index is None:
                # A pack element is named as the source writes it, `...Ts` (#1070, R6).
                written = (type_arg.written() if isinstance(type_arg, TypeParameter)
                           else display_type(type_arg))
                diagnostic = er.emit_with(self.reporter, er.ERR.CE4006, span,
                                          filename=filename, type=written,
                                          perk=constraint_name)
            else:
                diagnostic = er.emit_with(self.reporter, er.ERR.CE2090, span,
                                          filename=filename, index=pack_index,
                                          ty=display_type(type_arg), perk=constraint_name)
            note_span, note_file = note if note is not None else (None, None)
            if note_span is not None:
                diagnostic = diagnostic.note_at(
                    f"the constraint '{constraint_name}' is declared here", note_span, note_file)
            if required_by is not None:
                by_message, by_span, by_file = required_by
                diagnostic = diagnostic.note_at(by_message, by_span, by_file)
            # A type parameter of a template under check passes the constraint on only
            # when a constraint of its own promises it (#1070).
            from sushi_lang.semantics.generics.opaque import explain_unpromised
            explain_unpromised(diagnostic, constraint_name,
                               self._at_fault(type_arg, constraint_name)).emit()
            return False

        return True

    def _mute_for_superperk(self, type_arg: Type, constraint_name: str) -> bool:
        """A refusal that a missing superperk causes is the fault of the implementation.

        The type has the perk itself and lacks a superperk in its closure, so CE4022 at
        each implementation that names a missing superperk directly is the one
        diagnostic of the fault (#1474). A type with a derived perk has no such
        implementation: the held type with a written one has it. The refusal is kept
        in `PerkTable.unmet`, and the analyzer reports that CE4022 if no pass did.
        """
        unmet = self.unmet_superperks(type_arg, constraint_name)
        from sushi_lang.semantics.passes.collect.perks import MutedRefusal
        muted = False
        for perk, parent in unmet:
            own = self._own_implementation(type_arg, perk)
            if own is not None:
                impl, unit_name, filename = own
                self.perk_table.unmet.mute(MutedRefusal(impl, unit_name, filename,
                                                        type_arg, parent))
                muted = True
                continue
            if self._mute_held(type_arg, perk, parent):
                muted = True
        return muted

    def _mute_held(self, type_arg: Type, perk: str, parent: str) -> bool:
        """A derived contract lacks `parent` because a held type has a written `perk` and no
        `parent`. The derived walk of `perk` over `type_arg` names each held type that its
        own implementation answers, and each of them with no `parent` is recorded (#1491).
        A walk that names no such type records every type with a written `perk` and no
        `parent`: each of them is a fault of its own (#1474)."""
        held: List[Type] = []
        self._derived_implements(type_arg, perk, answered=held)
        muted = self._mute_each(held, perk, parent)
        if muted:
            return True
        tables = (self.struct_table, self.enum_table)
        written = [next((t.by_name[name] for t in tables
                         if t is not None and name in t.by_name), None)
                   for name in sorted({h.type_name
                                       for h in self.perk_impl_table.held(perk=perk)})]
        return self._mute_each([t for t in written if t is not None], perk, parent)

    def _mute_each(self, types: Sequence[Type], perk: str, parent: str) -> bool:
        """Record a muted refusal for each type with a written `perk` and no `parent`."""
        from sushi_lang.semantics.passes.collect.perks import MutedRefusal
        muted = False
        seen: Set[Type] = set()
        for held in types:
            if held in seen:
                continue
            seen.add(held)
            own = self._own_implementation(held, perk)
            if own is not None and not self.holds_own(held, parent):
                impl, unit_name, filename = own
                self.perk_table.unmet.mute(MutedRefusal(impl, unit_name, filename, held,
                                                        parent))
                muted = True
        return muted

    def _own_implementation(self, type_arg: Type, constraint_name: str):
        """The written implementation that gives the type the perk: (node, unit, file)."""
        from sushi_lang.semantics.ast_walk import is_written
        from sushi_lang.semantics.generics.perk_copies import template_base
        from sushi_lang.semantics.passes.collect.perks import perk_type_name
        type_name = perk_type_name(type_arg)
        impl = self.perk_impl_table.get(type_name, constraint_name) if type_name else None
        if impl is not None and is_written(impl):
            return impl, self.perk_impl_table.owner(type_name, constraint_name), None
        base, _args = template_base(type_arg)
        for template in (self.generic_perk_impls.templates(base)
                         if self.generic_perk_impls and base else ()):
            if template.impl.perk_name == constraint_name:
                return template.impl, template.unit_name, template.filename
        return None

    def _at_fault(self, type_arg: Type, constraint_name: str) -> list:
        """The types that the refusing predicate names as the cause (#1070).

        A derived perk names what its walk refused, and `Clone` what declares a resource.
        A user perk is explicit, so the type argument itself lacks the implementation.
        """
        if constraint_name == PerkCollector.CLONE_PERK:
            return self._clone_resources(type_arg)
        if constraint_name in CONTRACTS or constraint_name == PerkCollector.HASHABLE_PERK:
            refused: List[Type] = []
            self._derived_implements(type_arg, constraint_name, refused)
            return refused
        return [type_arg]

    def _derived_implements(self, type_arg: Type, constraint_name: str,
                            refused: Optional[List[Type]] = None,
                            answered: Optional[List[Type]] = None) -> bool:
        """Does the compiler derive this contract for the type? Then it satisfies it.

        `Hashable` (#696), the three contracts `Eq`, `Ord` and `Display`, and `Clone`,
        which every type satisfies unless it holds a resource (the CE2431 predicate).

        One predicate, the derive pass's own: `hashability_of`. A type it refuses -- a
        struct holding a `HashMap`, a `ptr`, a function value -- does not satisfy the
        constraint, unless an explicit `extend T with Hashable` answered above. A held
        type with such an implementation is the override and answers for itself (#891).
        `answered`, when given, receives each type that such an override answered.
        """
        resolve = self._resolver()
        if constraint_name in CONTRACTS:
            # `Eq`, `Ord` and `Display` read the rule their operators read, so a
            # constraint never admits a type whose body would then refuse `==`.
            overridden = _answering(perk_override_of(
                constraint_name, self.perk_impl_table, self.generic_perk_impls,
                self.holds_bound), answered)
            return operand_contract(type_arg, constraint_name, overridden=overridden,
                                    resolve=resolve, refused=refused)[0]
        if constraint_name == PerkCollector.CLONE_PERK:
            return not self._clone_resources(type_arg)
        if constraint_name != PerkCollector.HASHABLE_PERK:
            return False
        overridden = _answering(hash_override_of(
            self.perk_impl_table, self.generic_perk_impls, self.holds_bound), answered)
        can_hash, _reason = hashability_of(type_arg, resolve=resolve, overridden=overridden,
                                           refused=refused)
        return can_hash

    def _clone_resources(self, type_arg: Type) -> list:
        """The types in `type_arg` that declare a resource: `Clone` holds when none does.

        The one predicate, `holds_declared_resource`, with its `found` list, so the refusal
        names the type parameter at fault (#1070).
        """
        resolve = self._resolver()
        found: list = []
        holds_declared_resource(type_arg, drop_type_names(self.perk_impl_table),
                                resolve=resolve, found=found)
        return found

    def validate_all_constraints(
        self,
        bounded_param: BoundedTypeParam,
        type_arg: Type,
        span: Optional['Span'],
        filename: Optional[str] = None,
        note: Optional[tuple] = None,
        pack_index: Optional[int] = None,
        required_by: Optional[tuple] = None,
    ) -> bool:
        """Validate all constraints on a type parameter."""
        if not bounded_param.constraints or len(bounded_param.constraints) == 0:
            return True

        all_valid = True
        for constraint in bounded_param.constraints:
            if not self.validate_constraint(type_arg, constraint, span, filename, note,
                                            pack_index, required_by):
                all_valid = False

        return all_valid
