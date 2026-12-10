"""The collect pass -- orchestrates every collector through a facade."""

from __future__ import annotations
from typing import Optional, Set, TYPE_CHECKING

if TYPE_CHECKING:
    from sushi_lang.semantics.tables import SymbolTables

from sushi_lang.internals.report import Origin, Reporter
from sushi_lang.semantics.ast import Program
from sushi_lang.semantics.visibility import StdlibReach
from sushi_lang.semantics.predefined_types import (
    builtin_generic_enums,
    builtin_generic_structs,
)

from .constants import ConstantCollector, ConstantTable, ConstSig
from .structs import StructCollector, StructTable, GenericStructTable
from .enums import EnumCollector, EnumTable, GenericEnumTable
from .functions import (
    FunctionCollector,
    FunctionTable,
    GenericFunctionTable,
    ExtensionTable,
    GenericExtensionTable,
    FuncSig,
    GenericFuncDef,
    Param,
    ExtensionMethod,
    GenericExtensionMethod,
)
from .perks import (
    GenericPerkImpl, GenericPerkImplTable, PerkCollector, PerkImplementationTable,
    PerkTable, reject_second_homes)
from .externals import ExternalCollector, ExternalTable, ExternalSig
from .dont_panic import MarkerGate
from .utils import extract_type_param_names
from .unit_names import claim_unit_names
from sushi_lang.semantics.receiver import (
    reject_misplaced_receivers, reject_receiver_names, reject_receiver_type_params)
from sushi_lang.semantics.conversions import ConversionTable
from sushi_lang.semantics.generics.extension_targets import DeclaredTypeNamer
from sushi_lang.semantics.visibility import (
    VisibilityTable, reject_private_perk_constraints)

__all__ = [
    'CollectorPass',
    'ConstantTable',
    'StructTable',
    'GenericStructTable',
    'EnumTable',
    'GenericEnumTable',
    'FunctionTable',
    'GenericFunctionTable',
    'ExtensionTable',
    'GenericExtensionTable',
    'PerkTable',
    'PerkImplementationTable',
    'GenericPerkImpl',
    'GenericPerkImplTable',
    'ExternalTable',
    'ConstSig',
    'ExternalSig',
    'FuncSig',
    'GenericFuncDef',
    'Param',
    'ExtensionMethod',
    'GenericExtensionMethod',
    'extract_type_param_names',
]


class CollectorPass:
    """Collect constants, structs, enums, functions, and perks from the AST."""

    def __init__(self, reporter: Reporter,
                 library_units: Optional[Set[str]] = None,
                 stdlib_reach: Optional[StdlibReach] = None) -> None:
        """Initialize collector pass with all sub-collectors.

        `library_units` names the units that arrived from a source library, so a
        consumer definition of the same name shadows theirs instead of colliding.
        `stdlib_reach` says which stdlib units the flat scope of each unit reaches: a
        stdlib export is a name to shadow only there.
        """
        self.r = reporter

        self.constants = ConstantTable()
        self.structs = StructTable()
        self.generic_structs = GenericStructTable()
        self.enums = EnumTable()
        self.generic_enums = GenericEnumTable()
        self.funcs = FunctionTable()
        self.generic_funcs = GenericFunctionTable()
        self.extensions = ExtensionTable()
        self.generic_extensions = GenericExtensionTable()
        self.perks = PerkTable()
        self.perk_impls = PerkImplementationTable()
        self.generic_perk_impls = GenericPerkImplTable()
        self.externals = ExternalTable()
        self.conversions = ConversionTable()
        self.visibility = VisibilityTable()
        # Each `Self` the unit writes outside a perk, and each declaration named `Self`
        # (CE4023). The analysis stops after this pass when there is one.
        self.refused_receivers = 0

        # Which bare names are declared, for reading a target's arguments (#653). One
        # predicate for every collector that classifies a target.
        self.is_declared_type = DeclaredTypeNamer(
            structs=self.structs, enums=self.enums,
            generic_structs=self.generic_structs, generic_enums=self.generic_enums,
            perks=self.perks)

        self.constant_collector = ConstantCollector(
            reporter=reporter,
            constants=self.constants
        )

        self.struct_collector = StructCollector(
            reporter=reporter,
            structs=self.structs,
            generic_structs=self.generic_structs,
            enums=self.enums,
            generic_enums=self.generic_enums,
        )

        self.enum_collector = EnumCollector(
            reporter=reporter,
            enums=self.enums,
            generic_enums=self.generic_enums,
            structs=self.structs,
            generic_structs=self.generic_structs,
        )

        self.perk_collector = PerkCollector(
            reporter=reporter,
            perks=self.perks,
            perk_impls=self.perk_impls,
            is_declared_type=self.is_declared_type,
            generic_perk_impls=self.generic_perk_impls,
        )

        self.external_collector = ExternalCollector(
            reporter=reporter,
            externals=self.externals,
            enums=self.enums,
        )

        self.function_collector = FunctionCollector(
            reporter=reporter,
            funcs=self.funcs,
            generic_funcs=self.generic_funcs,
            extensions=self.extensions,
            generic_extensions=self.generic_extensions,
            structs=self.structs,
            enums=self.enums,
            generic_structs=self.generic_structs,
            generic_enums=self.generic_enums,
            is_declared_type=self.is_declared_type,
            conversions=self.conversions,
            perks=self.perks,
        )
        # Which units came from a library, and who declared what, for all six: each
        # collector files the declarations it meets, and the ones that refuse a library
        # clash (CE3011, CE0105, CW3002, the perk-impl override) read the same table. A
        # struct table carries a file and not a unit, so the answer comes from here.
        for collector in self._collectors:
            collector.library_units = set(library_units or ())
            collector.visibility = self.visibility
        self.constant_collector.stdlib_reach = stdlib_reach or StdlibReach()
        self.function_collector.stdlib_reach = stdlib_reach or StdlibReach()

        # The whole-program tables, built here and filled in place. A unit's `run`
        # adds to what the units before it left, so this IS the program's answer and
        # nothing copies it into a second set (#672).
        from sushi_lang.semantics.tables import SymbolTables
        self.tables = SymbolTables(
            constants=self.constants,
            structs=self.structs,
            enums=self.enums,
            generic_enums=self.generic_enums,
            generic_structs=self.generic_structs,
            perks=self.perks,
            perk_impls=self.perk_impls,
            generic_perk_impls=self.generic_perk_impls,
            funcs=self.funcs,
            extensions=self.extensions,
            generic_extensions=self.generic_extensions,
            generic_funcs=self.generic_funcs,
            externals=self.externals,
            conversions=self.conversions,
            visibility=self.visibility,
        )

        self.struct_collector.register_predefined_structs()
        self.enum_collector.register_predefined_enums()
        self.perk_collector.register_predefined_perks()
        self._register_predefined_generics()

    def run(self, root: Program, unit_name: Optional[str] = None,
            unit_file: Optional[str] = None,
            marker_gate: Optional[MarkerGate] = None) -> 'SymbolTables':
        """Run all collection passes in dependency order, over ONE set of tables.

        The answer is `self.tables` every time: a unit is collected INTO what the
        units before it left, and the caller reads the whole program off the same
        object (#672). `marker_gate` is what the unit may do with `dont_panic`; with
        None, nothing judges the marker.
        """
        # This pass walks every unit through ONE reporter, unlike the per-unit passes,
        # which build their own. Naming the unit here is what keeps a span from being
        # rendered against the entry file, and it answers for every emit site in the
        # pass at once (#473). The collectors below carry the file too, because a
        # "first defined here" note can point into a unit that is no longer current.
        previous_origin = self.r.origin
        if unit_file is not None:
            self.r.origin = Origin(filename=unit_file)
        try:
            return self._collect(root, unit_name, unit_file, marker_gate)
        finally:
            self.r.origin = previous_origin
            self.function_collector.marker_gate = None
            self.perk_collector.marker_gate = None
            self.struct_collector.marker_gate = None

    @property
    def refused_library_types(self) -> list[str]:
        """The type names a consumer declaration took from a library's PRIVATE type."""
        return [*self.struct_collector.refused_library_types,
                *self.enum_collector.refused_library_types]

    @property
    def refused_pack_bodies(self) -> list[str]:
        """The declarations that name a type pack as one type (CE0147), hold a
        misplaced `expand`, or are a struct, an enum or a method with a type pack (CE0115)."""
        return [*self.function_collector.refused_pack_bodies,
                *self.perk_collector.refused_pack_bodies,
                *self.struct_collector.refused_pack_types,
                *self.enum_collector.refused_pack_types]

    @property
    def marked(self) -> list[str]:
        """The declarations whose `dont_panic` marker is a use of the flag (D13)."""
        return [*self.function_collector.marked, *self.perk_collector.marked]

    @property
    def _collectors(self) -> tuple:
        """All six, in collection order. One list, so no binding reaches five of them."""
        return (self.constant_collector, self.struct_collector, self.enum_collector,
                self.perk_collector, self.external_collector, self.function_collector)

    def _collect(self, root: Program, unit_name: Optional[str],
                 unit_file: Optional[str],
                 marker_gate: Optional[MarkerGate]) -> 'SymbolTables':
        # One way in for all six: the fields, not a parameter on one collector's method.
        refused = claim_unit_names(self.r, root, unit_file)
        named_receivers = reject_receiver_names(self.r, root, unit_file)
        refused.refuse(named_receivers)
        self.visibility.refused.update((unit_name, name) for name in refused.names)
        for collector in self._collectors:
            collector.current_unit_file = unit_file
            collector.current_unit_name = unit_name
            collector.refused = refused
        # The two collectors that meet a body: functions, extensions, conversions and
        # perk implementation methods.
        self.function_collector.marker_gate = marker_gate
        self.perk_collector.marker_gate = marker_gate
        # The struct collector judges the stdlib-only `opaque` marker.
        self.struct_collector.marker_gate = marker_gate

        self.constant_collector.collect(root)
        self.struct_collector.collect(root)
        self.enum_collector.collect(root)
        self.perk_collector.collect_definitions(root)
        self.perk_collector.collect_implementations(root)
        # Each perk implementation has the target type in the place of `Self` now, so a
        # `Self` that is left outside a perk is CE4023, before a table holds it.
        self.refused_receivers += (len(named_receivers)
                                   + reject_receiver_type_params(self.r, root, unit_file)
                                   + reject_misplaced_receivers(self.r, root, unit_file))
        self.function_collector.collect_functions(root)
        self.function_collector.collect_extensions(root)
        self.external_collector.collect(root)

        # The use-site half of the perk-contract rule, once per unit off the one walk
        # over constraints. A perk declared next door is in the table already, and a
        # unit's own perks are permitted whatever their marker.
        reject_private_perk_constraints(
            self.r, self.visibility, root,
            current_unit=unit_name, filename=unit_file)
        # The own constraints of a generic type, judged one time where they are written:
        # a template on the type inherits them and does not judge them again (#1070).
        for declarations in (root.structs, root.enums):
            for declaration in declarations:
                reject_second_homes(self.r, self.perks, declaration.type_params or ())

        return self.tables

    def _register_predefined_generics(self) -> None:
        """The five generics the compiler builds in: Result, Maybe, Own, HashMap, List."""
        for generic_enum in builtin_generic_enums():
            self.generic_enums.by_name[generic_enum.name] = generic_enum
            self.generic_enums.order.append(generic_enum.name)

        for generic_struct in builtin_generic_structs():
            self.generic_structs.by_name[generic_struct.name] = generic_struct
            self.generic_structs.order.append(generic_struct.name)
