"""Aggregate container for the whole-program symbol tables."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from sushi_lang.semantics.conversions import ConversionTable
from sushi_lang.semantics.derived_methods import DerivedMethodTable
from sushi_lang.semantics.namespaces import NamespaceTable
from sushi_lang.semantics.visibility import VisibilityTable
from sushi_lang.semantics.passes.collect import (
    ConstantTable,
    StructTable,
    EnumTable,
    GenericEnumTable,
    GenericStructTable,
    PerkTable,
    PerkImplementationTable,
    GenericPerkImplTable,
    FunctionTable,
    ExtensionTable,
    GenericExtensionTable,
    GenericFunctionTable,
    ExternalTable,
)


@dataclass
class SymbolTables:
    """Whole-program symbol tables collected by the collect pass."""

    constants: ConstantTable = field(default_factory=ConstantTable)
    structs: StructTable = field(default_factory=StructTable)
    enums: EnumTable = field(default_factory=EnumTable)
    generic_enums: GenericEnumTable = field(default_factory=GenericEnumTable)
    generic_structs: GenericStructTable = field(default_factory=GenericStructTable)
    perks: PerkTable = field(default_factory=PerkTable)
    perk_impls: PerkImplementationTable = field(default_factory=PerkImplementationTable)
    # The perk implementations whose target names a type PARAMETER. Templates: one copy
    # per instantiation joins `perk_impls` after monomorphization.
    generic_perk_impls: GenericPerkImplTable = field(default_factory=GenericPerkImplTable)
    funcs: FunctionTable = field(default_factory=FunctionTable)
    extensions: ExtensionTable = field(default_factory=ExtensionTable)
    generic_extensions: GenericExtensionTable = field(default_factory=GenericExtensionTable)
    generic_funcs: GenericFunctionTable = field(default_factory=GenericFunctionTable)
    externals: ExternalTable = field(default_factory=ExternalTable)
    # Every `extend <Source> as <Target>:` of the program, keyed by the pair. Not in
    # `extensions`, which keys on the receiver and the method name: one source converts
    # to many targets. `conversions.find_conversion` is the one reader.
    conversions: ConversionTable = field(default_factory=ConversionTable)
    # Who declared what, and whether it says `public`. The kinds whose own table carries
    # no unit and no marker -- a struct, an enum, a perk -- are answered from here.
    visibility: VisibilityTable = field(default_factory=VisibilityTable)
    # What each unit may write, bare and behind a dot: one table per unit, filled by the
    # `namespaces` pass. Here because a reader in one unit folds another unit's constant
    # in THAT unit's scope (#561), so every unit's table has to be reachable from any.
    namespaces: dict[str, NamespaceTable] = field(default_factory=dict)
    # Extension instantiations the typecheck pass requested at CALL SITES:
    # (template, target_type, receiver_args, method_type_args). An array template's
    # element and a method-generic's solved margs both live only at the call, so these
    # queue during the per-unit loop and the analyzer monomorphizes and checks them to
    # a fixpoint after. `queued_extension_keys` dedupes: one copy per
    # (receiver, method, margs), which is also what keeps the copy's symbol unique.
    pending_extension_instantiations: list = field(default_factory=list)
    queued_extension_keys: set = field(default_factory=set)
    # The (receiver, method, margs) keys that E3 refused at a call: one CE2084 for each,
    # at the first call, as for a generic function's instance.
    refused_extension_keys: set = field(default_factory=set)
    # The analyzer's late interner (risk 1): the typecheck pass hands it a type whose
    # generic instantiations may not be interned yet. None outside a full analysis.
    intern_generic_ref: object = None
    # The analyzer's constraint check for the type arguments of one site, reached from
    # the typecheck pass: a method-level type argument (#1191), and in a template check a
    # generic call, a written type and a constructor (#1070). The free-function check.
    # None outside a full analysis.
    check_call_constraints: Optional[Callable[..., bool]] = None
    # The analyzer's check of an instance that the typecheck pass solved, asked before the
    # instance is interned (#1587): a construction and the owner of a static call. None
    # outside a full analysis.
    check_solved_instance: Optional[Callable[..., bool]] = None
    # The analyzer's late function request: the typecheck pass hands it the
    # (declaring unit, name, type arguments) of a generic call that has no instance,
    # because the early collection did not see the call (#1155). The analyzer cuts the
    # copy at once and checks its body after the per-unit loop. None outside the
    # per-unit passes.
    request_function_instance: object = None
    # The analyzer's record of each call that asks for a copy, with the key of the copy and
    # the (span, file) of the call, also when the copy is cut already (#1527). It records
    # nothing outside the per-unit passes.
    record_copy_asker: Callable[[object, tuple], None] = field(
        default=lambda *_call: None, repr=False, compare=False)
    # The templates whose check reported an error (#1070). The reporter mutes every copy
    # of one: the template said each fault one time, at its own spans.
    refused_templates: set = field(default_factory=set)
    # Every template whose check ran in this build (#1070). A copy of one that the check
    # did not refuse reports only the per-instance remainder (R7, R8).
    checked_templates: set = field(default_factory=set)
    # The sites of the warnings that a template check reported: a copy drops a warning
    # at one of them as a repeat, and keeps every other warning (R7).
    template_warnings: set = field(default_factory=set)
    # "Does this type satisfy this perk?" over these tables, for a target bound (#1070):
    # `ConstraintValidator.holds_bound` of a validator that emits nothing. Built by
    # `__post_init__`, so an overlay gets its own.
    holds_bound: Callable[..., bool] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        from sushi_lang.semantics.generics.contract_walk import perk_override_of
        from sushi_lang.semantics.generics.hashing import hash_override_of
        from sushi_lang.semantics.passes.collect.perks import PerkCollector
        self.perk_impls.perks = self.perks
        self.perk_impls.templates = self.generic_perk_impls
        # A template's target bound is answered over THESE tables (#1070): an overlay runs
        # this again, so its predicate reads the overlay and lands only in overlay objects
        # (its derived methods, its perk-implementation copy).
        holds = self.bound_validator().holds_bound
        self.holds_bound = holds
        self.perk_impls.holds_bound = holds
        derived = self.enums.derived
        derived.hash_override = hash_override_of(self.perk_impls, self.generic_perk_impls,
                                                 holds)
        for perk in (PerkCollector.EQ_PERK, PerkCollector.ORD_PERK,
                     PerkCollector.DISPLAY_PERK):
            derived.overrides[perk] = perk_override_of(
                perk, self.perk_impls, self.generic_perk_impls, holds)

    def bound_validator(self):
        """A constraint validator over these tables that emits nothing: `satisfies` and
        `holds_bound` alone are read from it."""
        from sushi_lang.internals.report import Reporter
        from sushi_lang.semantics.generics.constraints import ConstraintValidator
        return ConstraintValidator(
            perk_table=self.perks, perk_impl_table=self.perk_impls, reporter=Reporter(),
            generic_perk_impls=self.generic_perk_impls, struct_table=self.structs,
            enum_table=self.enums)

    @property
    def derived_methods(self) -> DerivedMethodTable:
        """The hash() and clone() the `derive` pass wrote for THIS program (#601).

        Stored on the enum table, which is what the `Result`/`Maybe` interning seams
        hold when they derive a hash. One table, named here for every other reader.
        """
        return self.enums.derived
