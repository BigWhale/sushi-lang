from __future__ import annotations
import os
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import (
    Reporter, diagnostic_identity, in_source_order)
from sushi_lang.semantics.stdlib_registry import flat_stdlib_reach
from sushi_lang.semantics.ast import ExtendDef, ExtendWithDef, FuncDef
from sushi_lang.semantics.passes.collect import CollectorPass
from sushi_lang.semantics.passes.collect.dont_panic import MarkerGate
from sushi_lang.semantics.tables import SymbolTables

if TYPE_CHECKING:
    from sushi_lang.semantics.link_libraries import LinkRequest
    from sushi_lang.semantics.generics.instantiate import InstantiationCollector
    from sushi_lang.semantics.generics.monomorphize import Monomorphizer
    from sushi_lang.semantics.generics.perk_copies import PerkCopies
    from sushi_lang.semantics.passes.collect.functions import FunctionCollector
from sushi_lang.semantics.passes.scope import ScopeAnalyzer
from sushi_lang.semantics.shir.body import TemplateCheck
from sushi_lang.semantics.shir.lookup import DeclLookup
from sushi_lang.semantics.shir.lowering import (
    LoweredProgram,
    check_error_holes,
    lower_copy,
    lower_unit,
)
from sushi_lang.semantics.passes.borrow import BorrowChecker
from sushi_lang.semantics.passes.lift import LiftPass
from sushi_lang.semantics.passes.types import (
    TypeValidator, validate_perk_implementation_method)
from sushi_lang.semantics.slir.gate import LoweringGate
from sushi_lang.semantics.slir.borrowck.summary import DestroySummary
from sushi_lang.semantics.slir.function import SlirFunction, SlirProgram
from sushi_lang.semantics.slir.lower import SlirJob, SlirStage, display_name, written_as
from sushi_lang.semantics.overflow_mode import OverflowMode
from sushi_lang.semantics.units import UnitManager, Unit
from sushi_lang.semantics.unit_reuse import UnitReuse
from sushi_lang.semantics.passes.var_changes import VarChangeSummary
from sushi_lang.semantics.drop_set import drop_type_names
from sushi_lang.semantics.receiver import reject_receiver_in_tables
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.semantics.generics.monomorphize.order import diagnostics_in_site_order


# The test runner's stdlib gates, hidden like SUSHI_SPELLING_GATE. Set, a lint also checks
# the BUNDLED stdlib units; a source library stays skipped. One for the doc blocks (#953),
# one for the dead-code lint (#959).
STDLIB_DOC_GATE_ENV = "SUSHI_STDLIB_DOC_GATE"
STDLIB_DEAD_GATE_ENV = "SUSHI_STDLIB_DEAD_GATE"


def _lint_checks(unit: Unit, gate_env: Optional[str] = None) -> bool:
    """Does a lint check this unit? Always a unit of the program; a bundled stdlib unit
    only when its stdlib gate is set; a library unit never.

    The one answer to "whose warning is this" (#1007): a unit's reporter keeps its
    warnings only when this says yes, so a consumer hears no lint in code it did not
    write, and the exit status does not change for one."""
    if unit.provenance is None:
        return True
    if gate_env is None or os.environ.get(gate_env, "").lower() in ("", "0", "off"):
        return False
    return unit.is_bundled_stdlib


def _checks_templates(unit: Unit) -> bool:
    """Does the typecheck pass check the function templates of this unit (#1070)?

    A unit of the program -- a library's own units at its `--lib` build included -- and
    a bundled stdlib unit. A consumed library unit is not checked again: its own build
    checked it."""
    return unit.is_authors_unit


@dataclass(frozen=True)
class Lints:
    """The warning-control flags: `--warn-missing-docs` and `--warn-unused`.

    The second warning-control flag is what earned an object (documentation.md R35).
    """
    missing_docs: bool = False
    unused: bool = False


@dataclass(frozen=True)
class _UnitPasses:
    """The per-unit passes of one unit that run from the switch to SHIR on, built in that
    unit's scope. Each SHIR pass gives the next one each body that it finished with no
    error: typecheck gives it to lift, lift to borrow, and borrow to the SLIR stage."""
    scope: ScopeAnalyzer
    typecheck: TypeValidator
    lift: LiftPass
    borrow: BorrowChecker
    slir: SlirStage


@dataclass(frozen=True)
class _CopyEntry:
    """The per-unit pass entries for one kind of copy."""
    scope: Callable[[ScopeAnalyzer, Any], None]
    typecheck: Callable[[TypeValidator, Any], None]


def _written_declaration(method: Any, template_id: Any) -> tuple:
    """The written declaration that an extension record or a template comes from.

    A copy of a template keeps the template's identity and spans, so the copies of one
    declaration, and the template itself, share this key. Two concrete-target
    declarations of one method share a template identity and differ in their spans. A
    written record with no template is its own key.
    """
    if template_id is None:
        return ("written", id(method))
    span = method.name_span or method.loc
    where = None if span is None else (span.line, span.col, span.end_line, span.end_col)
    return ("copy", template_id, where)


# One row per kind of copy that is cut after the per-unit loop: a late function copy, a
# generic-target or array-target extension copy, and a perk copy cut on a miss.
_COPY_ENTRIES: dict[str, _CopyEntry] = {
    "function": _CopyEntry(
        scope=ScopeAnalyzer._check_function,
        typecheck=TypeValidator._validate_function),
    "extension": _CopyEntry(
        scope=ScopeAnalyzer._check_extension_method,
        typecheck=TypeValidator._validate_extension_method),
    "perk": _CopyEntry(
        scope=ScopeAnalyzer._check_perk_implementation,
        typecheck=validate_perk_implementation_method),
}


def _copy_entry(node: Any) -> _CopyEntry:
    """The row of a copy, by its kind. A function copy is a FuncDef or a cut of a
    template record; any other node is no copy, and that is a fault in the compiler."""
    from sushi_lang.semantics.passes.collect.functions import GenericFuncDef
    if isinstance(node, ExtendWithDef):
        return _COPY_ENTRIES["perk"]
    if isinstance(node, ExtendDef):
        return _COPY_ENTRIES["extension"]
    if isinstance(node, (FuncDef, GenericFuncDef)):
        return _COPY_ENTRIES["function"]
    er.raise_internal_error(
        "CE0015", message=f"a copy of no known kind reached the copy check: "
                          f"{type(node).__name__}")


def _copy_key(node: Any) -> object:
    """The key of a copy for the growth rule, or None: a perk copy holds one method, and a
    written implementation has no key."""
    if isinstance(node, ExtendWithDef):
        node = node.methods[0] if node.methods else None
    return getattr(node, "instance_key", None)


class SemanticAnalyzer:
    """Semantic analysis coordinator that runs all semantic analysis passes."""

    def __init__(self, reporter: Reporter, filename: str = "<input>", unit_manager: Optional[UnitManager] = None, lints: Optional[Lints] = None,
                 generated_symbols: frozenset[str] = frozenset(),
                 is_library: bool = False, dont_panic: bool = False,
                 overflow: OverflowMode = OverflowMode.DEFAULT,
                 reuse: Optional[UnitReuse] = None) -> None:
        self.reporter = reporter
        # The reuse decisions of an incremental build (`unit_reuse.py`), or None: every
        # unit runs its body passes.
        self.reuse = reuse
        self.filename = filename
        self.unit_manager = unit_manager
        self._refused_pack_bodies: list[str] = []
        self._refused_receivers = 0
        self._refused_type_params = 0
        # The generated symbols, read from the manifest that the stdlib build writes (the
        # back end emits them: `STRING_METHOD_SYMBOLS`).
        # A NAME list and nothing else: no semantic table holds these symbols, which is
        # why CE5013 could not see them (#472).
        self.generated_symbols = generated_symbols
        self.lints = lints if lints is not None else Lints()
        # `--lib`. The `entrypoint` pass is the one home of main's rule and the rule
        # turns on the build kind: an executable needs a main, a library refuses one.
        self.is_library = is_library
        # `--dont-panic`: a unit of this build may mark a function `dont_panic` (D8), and
        # a source library's marker has the consumer's consent (D9). `marked` names each
        # marker outside the bundled stdlib, so the pipeline can tell a flag that marks
        # nothing (D13).
        self.dont_panic = dont_panic
        self.marked: list[str] = []
        # The `link` clauses of every unit with an AST, in compilation order (`externs`).
        self.link_requests: list['LinkRequest'] = []
        # `--overflow`: the SLIR of each unit and the backend read it.
        self.overflow = overflow
        # The whole program's symbol tables, and the ONE home of each of them: the
        # `namespaces` a unit may write behind a dot are `tables.namespaces`, and so on
        # for the other eighteen. Empty until the collect loop replaces them with what
        # the collect pass filled -- never None, so no reader needs a guard (#673).
        self.tables: SymbolTables = SymbolTables()
        self.monomorphized_extensions: list['ExtendDef'] = []  # Concrete ExtendDef nodes for codegen
        # The perk copies cut on demand (#699); set with the monomorphizer.
        self.perk_copies: Optional['PerkCopies'] = None
        # The collector of the functions, which files a concrete iterator extension
        # after `derive` (`_file_iterator_extensions`).
        self._function_collector: Optional['FunctionCollector'] = None
        # The implementations on one instantiation that no unit reached at the drop,
        # with their units: a late cut can still intern the instance.
        self._unreached_perk_impls: list[tuple[Unit, ExtendWithDef]] = []
        self.main_expects_args: bool = False  # Whether main function has string[] args parameter
        # The SHIR of each body that the scope pass checked, per unit, in the compilation
        # order (docs/design/ir.md 6.3). The typecheck pass walks it, and `--dump-shir`
        # prints it.
        self.shir = LoweredProgram()
        # The SLIR of each body that the borrow pass finished (docs/design/ir.md 8.2).
        # `--dump-slir` prints it.
        self.slir = SlirProgram()
        # The functions whose values the initializers of the program take, for the destroy
        # summary of the SLIR stage.
        self.initial_values: list[tuple] = []
        # Which unit `var`s each call can change, through its own calls too (#1608): the
        # summary of the `effects` pass.
        self.var_changes = VarChangeSummary()
        self.slir_told: set[tuple[object, ...]] = set()
        # The bodies that the borrow pass finished, in the order it finished them. The SLIR
        # stage lowers them after the body passes of the whole program (`_lower_to_slir`).
        self.slir_queue: list[SlirJob] = []
        # Every error that a per-unit reporter offered, by code, for the error-hole check
        # at the end of the analysis (docs/design/ir.md 7.4).
        self._offered: Counter[str] = Counter()

    def check(self) -> None:
        """Entry point for semantic analysis. Runs every pass in sequence.

        This docstring is the authority on the pass order. The passes have NAMES, not
        numbers -- a number goes out of order the moment a pass is inserted, which is how
        the old scheme ended up running the scope pass after the derive pass.

        `_check_multi_file` IS this order in code: one call per stage, named for it.

            stage         what it does                           method                            where it lives
            collect       constants, headers, generic types      _collect                          passes/collect/
            docs          doc blocks against their declarations  _check_docs                       passes/docs.py
            unused        --warn-unused: dead privates, imports  _check_unused                     unused.py
            externs       extern signatures, ptr unit gate       _check_externs                    passes/types/externals.py
                          and the `link` clauses (link_requests)
            namespaces    `use ... as`, one table per unit       _build_namespaces                 passes/namespaces.py
            ffi-clash     link-name constants, then an extern    _check_ffi_clash                  passes/types/externals.py
                          naming a defined symbol, then two                                        passes/collect/externals.py
                          declarations of one C symbol with
                          other C types (CE5001)
            entrypoint    main(): it exists, returns i32         _check_entrypoint                 here
            instantiate   generic instantiation collection       _collect_instantiations           generics/instantiate/
            monomorphize  generic -> concrete                    _monomorphize                     generics/monomorphize/
            resolve       field, variant and Result return types _resolve_types                    passes/resolve.py
            finite-types  reject by-value containment cycles     _check_finite_types               passes/finite_types.py
            derive        auto-derived hash() and clone()        _derive                           passes/derive.py
            shadowing     file each concrete iterator extension  _file_iterator_extensions         here
                          under its settled key, then
                          reject an extension over a built-in    _check_extension_shadows_builtin  here
                          or a stdlib method on a built-in
                          type (C2), then a perk method that a   _check_perk_methods_shadow_builtin here
                          built-in answers first, then warn where
                          an own extension hides an imported
                          one (C3)                               _warn_hidden_imported_extensions  here
            effects       which `var`s a call can change (AST)   _compute_effects                  passes/var_changes.py
            scope         scope and variable analysis (AST)      _check_units                      passes/scope.py
            lowering      the SHIR body of each declaration      _check_units                      shir/lowering.py
            typecheck     type validation and inference (SHIR)   _check_units                      passes/types/
            lift          the lambdas of a body, LiftResults     _check_units                      passes/lift.py
                          (SHIR)
            borrow        the facts of each place: kinds, loans, _check_units                      passes/borrow/
                          moves, the rights of a write,
                          OwnershipResults (SHIR)
            slir          SHIR to SLIR, one SlirFunction for     _lower_to_slir                    slir/lower.py
                          each body that the gate lets lower,                                      slir/gate.py
                          after the copies (not a pass), then
                          the destroy summary, the check of a                                      slir/borrowck/
                          move and of a view, then the
                          verifier                                                                 slir/verify.py

        From the switch to SHIR (docs/design/ir.md 7.9), `scope`, lowering, `typecheck`,
        `lift` and `borrow` run per unit, in one loop, and `borrow` queues each body for the
        SLIR stage. `scope` reads the
        AST, and lowering makes the SHIR body of each declaration. The three SHIR passes
        walk that body, and each gives the next stage each body that it finished with no
        error: `typecheck` gives it to `lift`, `lift` gives it to `borrow`, and `borrow`
        gives it to the SLIR stage. A body whose walk in `typecheck` reported an error goes
        to `lift` and `borrow` too, for the diagnostics of `borrow`, and never to the SLIR
        stage. The SLIR stage queues each body; after the body passes of the whole program
        (the loop and `_check_array_extensions`), `_lower_to_slir` lowers each queued body
        that the gate lets lower (`slir/gate.py`). An error of a whole-program stage before
        the loop, except `docs`, stops every body; any other error stops its own body and
        each body that depends on a declaration with an error outside its bodies (a
        constant whose initializer names such a declaration has one too). A path fault at
        the name of a declaration (CE0107, CE0159) stops only its own body. A code of the checks on SLIR
        (`SLIR_CHECK_CODES`) is a fault of one body, so it stops no other body. A body in
        which `borrow` reported an error is not queued, also when the code is one of
        these. The check
        of a move and the check of a view on SLIR are the one check of the order of a use:
        a use after a move, and a change of an owner while a view of it is live
        (docs/design/ir.md 7.9, 8.6, 8.13).
        `effects` runs on the AST before the loop, because `borrow` reads its summary.
        `refuse_mismatched_methods` (not a pass) also runs before the loop: it records each
        perk method that CE4004 or CE0133 refuses, so that no call of it in any unit adds a
        diagnostic (#1511). A
        bundled stdlib unit or a source library unit that `unit_reuse.py` reuses skips the loop: it replays its
        record, and it runs its body passes after all when the copy fixpoint gives it a
        copy or changes its key (docs/internals/semantic-passes.md). The
        backend emits the `SlirFunction` of each body (docs/design/ir.md 8.2). `_check_copies` repeats
        the per-unit stages for each copy cut after the loop started: an extension copy of
        a generic or an array target, a perk copy cut on a miss, and a function instance
        of a late request of the typecheck pass (#1155). `_check_array_extensions` drives
        it to a fixpoint. A copy of a checked template reports only the per-instance
        remainder.

        The `typecheck` pass also checks each template of the unit one time, on a check
        copy, where it is written (#1070, `passes/types/templates.py`): each type
        parameter is opaque, the copy lives in an overlay of the tables, and the pass
        walks the SHIR body of the template as written. After the fixpoint,
        `_reject_opaque_in_program_tables` is the backstop (CE0148): no instance over an
        opaque parameter reached a program table.

        `ffi-clash` has a second half with no row of its own: `_check_instance_clash`
        runs CE5013 over the monomorphized function instances, directly after
        `monomorphize`, because no instance exists before it (#1113).

        `semantics/const_eval.py` is NOT a pass. THREE callers reach it as a helper: the
        AST BUILDER, which reads a fixed array's size while the unit is parsed (Known
        Limitation 12) and keeps a constant table of its own for it; the `typecheck`
        pass; and the backend. The last two share the collect pass's table, and with it
        the fold memo (#597).
        """
        try:
            self._check_multi_file()
            self._report_muted_superperks()
        finally:
            # A miss in the backend is a miss: every copy it needs was cut here.
            self.tables.perk_impls.on_perk_miss = None
            self.tables.perk_impls.on_drop_read = None
            self.tables.perk_impls.on_answer = None

    def _report_muted_superperks(self) -> None:
        """CE4022 for each constraint refusal muted for a missing superperk (#1474).

        The analysis can stop before the typecheck pass judges the implementation, so the
        refusal reports the one diagnostic of the fault here, when no pass did. The
        backstop: a muted refusal in a build with no error is an internal error.
        """
        if self.unit_manager is None:
            return
        from sushi_lang.semantics.passes.types.perks import report_muted_superperks
        units = {unit.name: unit for unit in self.unit_manager.units.values()}
        reporters: dict = {}

        def reporter_of(unit_name):
            unit = units.get(unit_name)
            if unit is None or unit.ast is None:
                return self.reporter
            if unit.name not in reporters:
                reporters[unit.name] = self._unit_reporter(unit)
            return reporters[unit.name]

        report_muted_superperks(self.tables, reporter_of)
        for unit_reporter in reporters.values():
            self._merge_unit(unit_reporter)
        if self.tables.perks.unmet.muted_count and not self.reporter.has_errors:
            from sushi_lang.internals.errors import raise_internal_error
            raise_internal_error("CE0015", message=(
                "a constraint refusal was muted for a missing superperk, and no error "
                "was reported"))

    def _unit_reporter(self, unit, gate_env: Optional[str] = None) -> Reporter:
        """A Reporter that knows one unit's file and source, for a per-unit pass.

        `gate_env` names the stdlib gate of a lint pass, which keeps a stdlib unit's
        warnings while it is set. The reporter reads the refused and the checked
        templates of the analysis: a copy of a refused template reports nothing, and a
        copy of a checked one reports only the per-instance remainder (#1070)."""
        reporter = Reporter(source=unit.read_source(), filename=str(unit.file_path),
                            provenance=unit.provenance,
                            keeps_warnings=_lint_checks(unit, gate_env))
        reporter.refused_templates = self.tables.refused_templates
        reporter.checked_templates = self.tables.checked_templates
        reporter.template_warnings = self.tables.template_warnings
        return reporter

    def _merge_unit(self, unit_reporter: Reporter) -> None:
        """Hand one unit's findings to the program reporter, in source order.

        The one place a per-unit reporter is drained. The passes emit in pass order and
        a unit is walked whole by each of them, so a fault the `borrow` pass found sits
        behind every fault the `typecheck` pass found -- source order is what a reader
        asked for (#629).
        """
        self.reporter.items.extend(in_source_order(unit_reporter.items))
        self._offered.update(unit_reporter.errors_offered)

    def _check_multi_file(self) -> None:
        """Multi-file semantic analysis with cross-unit symbol resolution.

        One call per named stage, in the order `check()`'s docstring states. A stage
        that stops the analysis says so with its return value.
        """
        if self.unit_manager is None:
            return

        compilation_order = self.unit_manager.get_compilation_order()
        if compilation_order is None:
            return  # Error already reported

        # A stage that emits through the program reporter at a site in a library unit
        # gives the note a per-unit reporter gives.
        for unit in compilation_order:
            if unit.provenance is not None:
                self.reporter.add_provenance(str(unit.file_path), unit.provenance)

        refused_library_types = self._collect(compilation_order)
        self._check_docs(compilation_order)
        self._check_unused(compilation_order, self.unit_manager.units)
        self._check_externs(compilation_order)
        self._build_namespaces(compilation_order, self.unit_manager.units)
        self._check_ffi_clash(compilation_order)
        self._check_entrypoint(compilation_order)

        # A type pack named as one type (CE0147), a misplaced `expand` or a type pack on a
        # struct, an enum or a method (CE0115) has no copy the monomorphize pass can cut, and each
        # use would only read the fault back, so the analysis stops before the generic
        # passes. A `Self` outside a perk (CE4023) has no type to stand for, so it stops
        # the analysis for the same reason. So does a type parameter with the name of an
        # alias (CE3026): each `T.` in its body has two meanings.
        if (self._refused_pack_bodies or self._refused_receivers
                or self._refused_type_params):
            return

        instantiations = self._collect_instantiations(compilation_order)
        monomorphizer = self._monomorphize(compilation_order, instantiations)
        self._check_instance_clash(compilation_order)

        # A constraint violation STOPS the whole-program analysis here (#579, Ruling 4),
        # as CE2095 does below. CE4006 stands at the type that named the refused
        # instantiation, no copy was cut for it, and the per-unit passes would only
        # read the same fault back as a CE2008 from inside a template body. A library
        # type a consumer declaration took from a library stops it for the same reason:
        # CE3011 stands at the declaration, and one name means two shapes to the two
        # sides, so a later pass measures one side's code against the other's (#761,
        # #814, #902).
        if monomorphizer.constraint_violations or refused_library_types:
            return

        self._resolve_types()
        if self._check_finite_types():
            return
        self._derive()
        self._file_iterator_extensions(monomorphizer)
        self._check_extension_shadows_builtin(monomorphizer.sites)
        perk_shadows = self._check_perk_methods_shadow_builtin(compilation_order)
        self._warn_hidden_imported_extensions()
        # A perk method that CE2097 refuses STOPS the analysis here, as CE2095 does above:
        # a generic body that calls it through a constraint reads the contract, and its
        # copy reads the built-in, so the per-unit passes would only read the same fault
        # back as an internal error (CE0149).
        if perk_shadows:
            return

        self._start_late_requests(monomorphizer, compilation_order)
        self._compute_effects(compilation_order)
        if self.reuse is not None:
            self.reuse.decide(compilation_order, self.tables, self.monomorphized_extensions,
                              drop_type_names(self.tables.perk_impls),
                              self.var_changes)
        # A method that CE4004 or CE0133 refuses is recorded for the whole program before
        # the first unit, so no call of it adds a diagnostic (#1511).
        from sushi_lang.semantics.passes.types.perks import refuse_mismatched_methods
        refuse_mismatched_methods(self.tables)
        loop_start = len(self.reporter.items)
        self._check_units(compilation_order, monomorphizer)
        self._check_array_extensions(compilation_order, monomorphizer)
        self._reject_opaque_in_program_tables()
        reject_receiver_in_tables(self.tables)
        self._lower_to_slir(compilation_order, loop_start, monomorphizer)
        self._reject_late_drop_bodies()

    def _reject_late_drop_bodies(self) -> None:
        """CE0015 for a `drop()` that a read of the `Drop` set cut after the copy fixpoint:
        nothing places or checks its body, so the instance would not run it (#1681). The
        hook stays armed for the lowering, because the fixpoint runs again when a reused
        unit falls back, and a read can register a header alone."""
        if self.perk_copies is None or self.reporter.has_errors:
            return
        from sushi_lang.semantics.generics.type_display import display_type
        for template, block in self.perk_copies.pending:
            if template.impl.perk_name == "Drop":
                er.raise_internal_error("CE0015", message=(
                    f"the drop() of '{display_type(block.target_type)}' was cut after "
                    "the copy fixpoint, so no pass checked it"))

    def _lower_to_slir(self, compilation_order: list[Unit], loop_start: int,
                       monomorphizer) -> None:
        """slir: lower each queued body that the gate lets lower, find the destroy summary of
        the whole program, then check each body (`slir/gate.py`, `slir/borrowck/`). The gate
        reads the diagnostics of the whole program, so the
        answer does not depend on the order of the units or of the bodies. The diagnostics
        of the checks go to the reporter of the unit of the body, and then into the program
        reporter: the diagnostics of the body passes and of the checks are put in source
        order together, one file at a time."""
        items = self.reporter.items
        lowered: list[tuple[SlirJob, SlirFunction]] = []
        while True:
            lowered += self._lower_queue(compilation_order, loop_start)
            summary = self._destroy_summary(lowered, compilation_order)
            if self.reuse is None or not self._fall_back(
                    self.reuse.changed(summary, compilation_order), monomorphizer):
                break
        marks: dict[int, tuple[Reporter, int, Counter[str]]] = {}
        # A template check comes first. A fault that its check on SLIR reports refuses the
        # template, as an error of its typecheck walk does, so its copies report nothing.
        for job, function in sorted(
                lowered, key=lambda each: not isinstance(each[0].body.origin, TemplateCheck)):
            reporter = job.stage.reporter
            if reporter is not None:
                if id(reporter) not in marks:
                    marks[id(reporter)] = (reporter, len(reporter.items),
                                           reporter.errors_offered.copy())
                reporter.restore_body_state(job.state)
            offered = sum(reporter.errors_offered.values()) if reporter is not None else 0
            try:
                job.stage.check_body(job, function, summary)
            finally:
                if reporter is not None:
                    reporter.leave_body()
            origin = job.body.origin
            if (isinstance(origin, TemplateCheck) and reporter is not None
                    and sum(reporter.errors_offered.values()) > offered):
                self.tables.refused_templates.add(origin.template)
        for reporter, mark, offered in marks.values():
            items.extend(reporter.items[mark:])
            self._offered.update(reporter.errors_offered - offered)
        items[loop_start:] = in_source_order(items[loop_start:])
        if self.reuse is not None:
            self.reuse.settle()

    def _lower_queue(self, compilation_order: list[Unit], loop_start: int
                     ) -> list[tuple[SlirJob, SlirFunction]]:
        """The SLIR of each queued body that the gate lets lower. The queue is then empty."""
        items = self.reporter.items
        gate = LoweringGate.of(items[:loop_start], items[loop_start:],
                               [(str(unit.file_path), unit.ast) for unit in compilation_order
                                if unit.ast is not None])
        queue, self.slir_queue[:] = list(self.slir_queue), []
        return [(job, job.stage.lower_body(job)) for job in queue
                if gate.lowers(job.decl, job.body, self.shir.typeck_of(job.body),
                               self.shir.decls, job.filename)]

    def _destroy_summary(self, lowered: list[tuple[SlirJob, SlirFunction]],
                         compilation_order: list[Unit]) -> DestroySummary:
        """The destroy summary of every lowered body, and of the record of each reused unit
        (`slir/borrowck/summary.py`)."""
        summary = DestroySummary()
        if self.reuse is not None:
            files = {unit.name: str(unit.file_path) for unit in compilation_order}
            for name, record in self.reuse.records_of(summary.name).items():
                summary.add_record(name, record, files[name])
        for job, function in lowered:
            summary.add(function, written_as(job), job.filename, display_name(job))
        for ty, symbol, unit in self.initial_values:
            summary.add_value(ty, symbol, unit)
        summary.settle()
        return summary

    def unit_references(self, units: list[Unit]) -> dict[str, frozenset[str]]:
        """Each unit of `units`, and the other units of `units` that its object refers to:
        a call, a function value, a `var` or the `next` of an iterator (`slir/references.py`).
        The SLIR of each function answers, and the record of each reused unit, whose
        functions have no SLIR."""
        from sushi_lang.semantics.decl_table import declared_symbols
        from sushi_lang.semantics.slir.references import referenced_symbols

        owner = {symbol: unit.name for unit in units if unit.ast is not None
                 for symbol in declared_symbols(unit.ast, unit.name)}
        functions = self.slir.functions()
        owner.update((function.symbol, function.unit) for function in functions)
        references: dict[str, set[str]] = {unit.name: set() for unit in units}
        for function in functions:
            found = references.get(function.unit)
            if found is not None:
                found.update(owner[symbol] for symbol in referenced_symbols(function)
                             if symbol in owner)
        if self.reuse is not None:
            for name, reached in self.reuse.referenced_units().items():
                if name in references:
                    references[name].update(reached)
        return {name: frozenset(found - {name}) for name, found in references.items()}

    def check_error_holes(self) -> None:
        """CE0000 at the first error hole whose codes no error offered (ir.md 7.4), for an
        analysis that reported no error."""
        check_error_holes(self.shir.holes, self._offered + self.reporter.errors_offered)

    def _reject_opaque_in_program_tables(self) -> None:
        """CE0148, the backstop of the template check (#1070): no opaque type reached here.

        The check builds its instances in an overlay; a writer that missed the overlay
        would hand the backend a type parameter. One scan, one time: each name, and each
        type a field or a payload holds -- a lambda environment of a check copy has a
        plain name and an opaque field. The walk stops at every other declaration, so
        each entry is read once.
        """
        from sushi_lang.internals.errors import raise_internal_error
        from sushi_lang.semantics.generics.types import OPAQUE_MARK, TypeParameter
        from sushi_lang.semantics.type_walk import DECLARATION_KINDS, walk_named_types
        # What the tables hold: a name the order keeps and the table dropped is no type.
        entries = [entry for table in (self.tables.structs, self.tables.enums)
                   for entry in map(table.by_name.get, table.order) if entry is not None]
        def other_declaration(top):
            return lambda ty: ty is not top and type(ty).__name__ in DECLARATION_KINDS

        for entry in entries:
            if OPAQUE_MARK in entry.name:
                raise_internal_error("CE0148", name=entry.name)
            for held in walk_named_types(entry, stop=other_declaration(entry)):
                if isinstance(held, TypeParameter) and held.is_opaque:
                    raise_internal_error("CE0148", name=entry.name)

    def _collect(self, compilation_order: list[Unit]) -> list:
        """collect: constants, headers and generic types, from every unit.

        It answers the library types that a declaration of the consumer took (CE3011).
        """
        collector = CollectorPass(
            self.reporter,
            library_units={u.name for u in compilation_order if u.provenance is not None},
            stdlib_reach=flat_stdlib_reach(compilation_order, self.unit_manager.units),
        )
        # The collect pass fills ONE set of tables, in place, once per unit -- so what
        # it holds IS the whole program's answer and nothing copies it into a second
        # set (#672).
        global_tables = collector.tables

        for unit in compilation_order:
            if unit.ast is None:
                continue

            collector.run(unit.ast, unit_name=unit.name,
                          unit_file=str(unit.file_path),
                          marker_gate=MarkerGate.for_unit(unit, self.dont_panic))

        # A library impl the consumer replaced must not be emitted: both bodies are
        # ordinary Sushi in ordinary units, so leaving it in place defines the method
        # symbol twice.
        shadowed = collector.perk_collector.shadowed_impls
        if shadowed:
            dropped = {id(impl) for impl in shadowed}
            for unit in compilation_order:
                if unit.ast is not None and unit.ast.perk_impls:
                    unit.ast.perk_impls = [i for i in unit.ast.perk_impls
                                           if id(i) not in dropped]

        self._refused_pack_bodies = collector.refused_pack_bodies
        self._refused_receivers = collector.refused_receivers
        self.marked.extend(collector.marked)
        self.tables = global_tables
        self._function_collector = collector.function_collector
        from sushi_lang.semantics.generics.extension_targets import settle_parameter_bounds
        from sushi_lang.semantics.generics.iterators import install_item_owner
        install_item_owner(self.tables)
        settle_parameter_bounds(self.tables)
        return list(collector.refused_library_types)

    def _check_docs(self, compilation_order: list[Unit]) -> None:
        """docs: check each doc block against the declaration beside it."""
        # Here because the pass needs the collected tables and nothing later, and because
        # it must run ahead of instantiate/monomorphize -- a generic's block is written
        # once, and checking it afterwards would report one mistake once per
        # instantiation. A library unit is skipped: a consumer must not be told about the
        # library author's doc typos.
        from sushi_lang.semantics.passes.docs import check_docs, check_missing_docs
        for unit in compilation_order:
            if unit.ast is None:
                continue
            if not _lint_checks(unit, STDLIB_DOC_GATE_ENV):
                continue
            unit_reporter = self._unit_reporter(unit, STDLIB_DOC_GATE_ENV)
            check_docs(unit_reporter, unit.ast)
            # Completeness rides in the SAME loop, and nowhere later:
            # `register_synthesized_function` appends a monomorphized clone to a unit's
            # own `ast.functions`, so a lint that ran after `monomorphize` would demand
            # a doc block on every instance the program asked for.
            if self.lints.missing_docs:
                check_missing_docs(unit_reporter, unit.ast)
            self._merge_unit(unit_reporter)

    def _check_unused(self, compilation_order: list[Unit], all_units: dict) -> None:
        """unused: `--warn-unused`, a dead private declaration and an unused import."""
        # Beside `docs` and for its reason: it reads the WRITTEN declarations, before
        # `monomorphize` appends the instances.
        if not self.lints.unused:
            return
        from sushi_lang.semantics.unused import check_unused
        for unit in compilation_order:
            if unit.ast is None or not _lint_checks(unit, STDLIB_DEAD_GATE_ENV):
                continue
            unit_reporter = self._unit_reporter(unit, STDLIB_DEAD_GATE_ENV)
            check_unused(unit_reporter, unit, self.tables, all_units)
            self._merge_unit(unit_reporter)

    def _check_externs(self, compilation_order: list[Unit]) -> None:
        """externs: extern signatures (CE5003), CW5001, the ptr unit gate (CE5009), and the
        libraries of the `link` clauses (CE5017-CE5019) into `link_requests`."""
        from sushi_lang.semantics.passes.types.externals import (
            link_requests, validate_external_signatures, validate_ptr_unit_gate,
        )
        for unit in compilation_order:
            if unit.ast is None:
                continue
            unit_reporter = self._unit_reporter(unit)
            validate_external_signatures(unit_reporter, unit.ast)
            validate_ptr_unit_gate(unit_reporter, unit.ast)
            self.link_requests.extend(
                link_requests(unit_reporter, unit.ast, unit.name, str(unit.file_path)))
            self._merge_unit(unit_reporter)

    def _build_namespaces(self, compilation_order: list[Unit], all_units: dict) -> None:
        """namespaces: what each unit may write behind a dot."""
        # Before `ffi-clash`, which is the first step that asks whether a name is already
        # taken (`unit-namespaces.md` section 3.2).
        from sushi_lang.semantics.passes.namespaces import (
            build_namespaces, reject_type_params_named_as_aliases)
        for unit in compilation_order:
            if unit.ast is None:
                continue
            unit_reporter = self._unit_reporter(unit)
            table = build_namespaces(unit_reporter, unit, self.tables, units=all_units)
            self.tables.namespaces[unit.name] = table
            self._refused_type_params += reject_type_params_named_as_aliases(
                unit_reporter, unit, table)
            self._merge_unit(unit_reporter)

    def _check_ffi_clash(self, compilation_order: list[Unit]) -> None:
        """ffi-clash: fold the link-name constants (#1089), then an extern naming a symbol
        this build defines (CE5013), then two declarations of one symbol (CE5001)."""
        # An `unsafe external` may name a FOREIGN symbol, never one this build defines
        # (#470). It reads the whole program's symbols, the linked libraries included, so
        # it cannot run with the per-unit extern validation above -- the registry does
        # not exist yet up there.
        from sushi_lang.semantics.passes.types.externals import (
            fold_link_names, reject_external_naming_a_defined_symbol,
        )
        for unit in compilation_order:
            if unit.ast is None:
                continue
            unit_reporter = self._unit_reporter(unit)
            fold_link_names(unit_reporter, unit.ast, self.tables, unit.name)
            reject_external_naming_a_defined_symbol(
                unit_reporter, unit.ast, self.tables, unit.name,
                generated_symbols=self.generated_symbols,
                stdlib_unit=unit.may_use_stdlib_internals)
            self._merge_unit(unit_reporter)

        # One C symbol has one signature in the program (#1099). The names of every unit
        # are folded by now, and the built-ins are the first declaration of their names.
        from sushi_lang.semantics.passes.collect.externals import (
            LinkNames, reject_disagreeing_link_names,
        )
        link_names = LinkNames()
        for unit in compilation_order:
            if unit.ast is None:
                continue
            unit_reporter = self._unit_reporter(unit)
            reject_disagreeing_link_names(unit_reporter, unit.ast, self.tables.externals,
                                          link_names, unit.name)
            self._merge_unit(unit_reporter)

    def _check_instance_clash(self, compilation_order: list[Unit]) -> None:
        """ffi-clash, the instance half: an extern naming a monomorphized instance (CE5013).

        It runs after `monomorphize`, because no instance exists before it (#1113).
        """
        from sushi_lang.semantics.passes.types.externals import (
            monomorphized_instances, reject_external_naming_an_instance,
        )
        instances = monomorphized_instances(compilation_order, self.tables.funcs)
        if not instances:
            return
        for unit in compilation_order:
            if unit.ast is None or not getattr(unit.ast, "externals", None):
                continue
            unit_reporter = self._unit_reporter(unit)
            reject_external_naming_an_instance(unit_reporter, unit.ast,
                                               self.tables.externals, instances, unit.name)
            self._merge_unit(unit_reporter)

    def _check_late_instance_clash(self, compilation_order: list[Unit],
                                   placed: list[tuple[Unit, FuncDef]]) -> None:
        """ffi-clash, the instance half, over the late copies that a round placed (CE5013)."""
        from sushi_lang.semantics.passes.types.externals import (
            reject_external_naming_an_instance,
        )
        instances = [(sig, fn) for _home, fn in placed
                     if (sig := self.tables.funcs.declared(fn.name, fn.home_unit)) is not None]
        if not instances:
            return
        for unit in compilation_order:
            if unit.ast is None or not unit.ast.externals:
                continue
            unit_reporter = self._unit_reporter(unit)
            reject_external_naming_an_instance(unit_reporter, unit.ast,
                                               self.tables.externals, instances, unit.name)
            self._merge_unit(unit_reporter)

    def _collect_instantiations(self, compilation_order: list[Unit]
                                ) -> 'InstantiationCollector':
        """instantiate: every generic instantiation the program asks for."""
        from sushi_lang.semantics.generics.instantiate import InstantiationCollector
        instantiation_collector = InstantiationCollector(
            struct_table=self.tables.structs.by_name,
            enum_table=self.tables.enums.by_name,
            generic_structs=self.tables.generic_structs.by_name,
            generic_funcs=self.tables.generic_funcs.by_name,
            func_table=self.tables.funcs.by_name,
            tables=self.tables,
        )
        for unit in compilation_order:
            if unit.ast is not None:
                instantiation_collector.namespaces = self.tables.namespaces.get(unit.name)
                instantiation_collector.current_file = (
                    str(unit.file_path) if getattr(unit, "file_path", None) else None)
                # The collector resolves a generic the way the unit's own body does:
                # its own declaration first, then what its imports brought (#495).
                unit_scope = getattr(instantiation_collector.namespaces, "scope", None)
                instantiation_collector.generic_funcs = self.tables.generic_funcs.view_for(
                    unit.name, unit_scope)
                instantiation_collector.run(unit.ast)
        instantiation_collector.namespaces = None
        instantiation_collector.current_file = None
        instantiation_collector.generic_funcs = self.tables.generic_funcs.by_name
        return instantiation_collector

    def _monomorphize(self, compilation_order: list[Unit],
                      instantiations: 'InstantiationCollector',
                      ) -> 'Monomorphizer':
        """monomorphize: every generic the program names becomes a concrete declaration.

        The work order is load-bearing, and it is not the order a user reads the faults
        in: the stage's diagnostics are put in site order once it ends (#927).
        """
        first = len(self.reporter.items)
        monomorphizer = self._monomorphize_in_work_order(compilation_order, instantiations)
        self.reporter.items[first:] = diagnostics_in_site_order(
            self.reporter.items[first:], instantiations.sites)
        return monomorphizer

    def _monomorphize_in_work_order(self, compilation_order: list[Unit],
                                    instantiations: 'InstantiationCollector',
                                    ) -> 'Monomorphizer':
        type_instantiations = instantiations.instantiations
        func_instantiations = instantiations.function_instantiations

        monomorphizer = self._new_monomorphizer(instantiations)
        monomorphizer.type_monomorphizer.refuse_template_arity(compilation_order)
        enum_instantiations, struct_instantiations = self._resolved_instantiations(
            type_instantiations)

        # Both publish into the tables at creation (`TypeMonomorphizer._publish`), the
        # nested instances included.
        concrete_enums = monomorphizer.monomorphize_all(
            self.tables.generic_enums.by_name, enum_instantiations)
        concrete_structs = monomorphizer.monomorphize_all_structs(
            self.tables.generic_structs.by_name, struct_instantiations)

        self._adopt_reached_instances(monomorphizer,
                                      enum_instantiations, concrete_enums,
                                      struct_instantiations, concrete_structs)

        # A perk implementation on a GENERIC target is instantiated BEFORE the functions
        # are, and that order is load-bearing: a `@(S: Show)` constraint is checked while
        # a generic function is monomorphized, so `Box@(i32)` has to already say it
        # implements `Show` or the call is CE4006 for a type that does.
        self._monomorphize_generic_perk_impls(
            monomorphizer, struct_instantiations, concrete_structs,
            enum_instantiations, concrete_enums)

        monomorphizer.monomorphize_all_functions(func_instantiations, compilation_order)

        self._judge_extension_error_arguments(
            monomorphizer, [*concrete_structs.values(), *concrete_enums.values()])

        # monomorphize (cont.): a LATE instantiation -- one the instantiate pass never
        # saw, interned while a generic body was substituted -- gets the headers of its
        # perk-implementation copies and its E3 judge exactly as an early one did (#555).
        self._cut_templates_for_late_instantiations(
            monomorphizer, struct_instantiations, enum_instantiations)

        # Every instantiation the program names now exists, so an implementation whose
        # target still names none is one the program never reached.
        self._drop_unreached_perk_impls(compilation_order)
        return monomorphizer

    def _new_monomorphizer(self, instantiations: 'InstantiationCollector') -> 'Monomorphizer':
        """The monomorphizer, its constraint validator, and the late-intern seam."""
        from sushi_lang.semantics.generics.monomorphize import Monomorphizer
        from sushi_lang.semantics.generics.constraints import ConstraintValidator

        constraint_validator = ConstraintValidator(
            perk_table=self.tables.perks,
            perk_impl_table=self.tables.perk_impls,
            reporter=self.reporter,
            generic_perk_impls=self.tables.generic_perk_impls,
            struct_table=self.tables.structs,
            enum_table=self.tables.enums,
        )

        monomorphizer = Monomorphizer(
            reporter=self.reporter,
            constraint_validator=constraint_validator,
            generic_funcs=self.tables.generic_funcs,
            generic_enums=self.tables.generic_enums.by_name,
            generic_structs=self.tables.generic_structs.by_name,
            func_table=self.tables.funcs,
            enum_table=self.tables.enums,
            struct_table=self.tables.structs,
            tables=self.tables,
            sites=instantiations.sites,
            parents=instantiations.parents,
        )

        # The late-interning seam (risk 1 of the UFCS epic): when the per-unit typecheck
        # solves a method-level type argument, the substituted signature can name an
        # instantiation nothing else names -- reachable from the pass through the tables,
        # because the pass has no monomorphizer of its own.
        self.tables.intern_generic_ref = (
            lambda ty: self._intern_generic_type_refs(monomorphizer, (ty,)))

        self.tables.check_call_constraints = monomorphizer.check_call_constraints
        self.tables.check_solved_instance = monomorphizer.check_solved_instance

        # The perk copies are cut on demand from here on (#699): the
        # constraint check of the next stage is the first reader that can miss.
        from sushi_lang.semantics.generics.perk_copies import PerkCopies
        self.perk_copies = PerkCopies(self.tables, monomorphizer)
        self.tables.perk_impls.on_perk_miss = self.perk_copies
        self.tables.perk_impls.on_answer = self.perk_copies.answered
        return monomorphizer

    def _resolved_instantiations(self, type_instantiations) -> tuple[set, set]:
        """Split the collected type instantiations into enums and structs, arguments resolved."""
        from sushi_lang.semantics.generics.late_interning import resolved_instantiations
        return resolved_instantiations(self.tables, type_instantiations)

    def _adopt_reached_instances(self, monomorphizer, enum_instantiations, concrete_enums,
                                 struct_instantiations, concrete_structs) -> None:
        """Treat an instance a substitution REACHED as an instantiation the program named."""
        # The worklist (#577): an instance a substitution REACHED -- `Box<string>` from a
        # `Box@(B)` field of `Pair<i32, string>`, `Maybe<string>` from a payload -- is an
        # instantiation like a spelled one, so the extension and perk copies below are cut
        # for it in this round. Keyed by interned name: a spelled instantiation may carry
        # the same name under another argument spelling, and one copy per name is the rule.
        from sushi_lang.semantics.generics.extension_targets import instantiation_key
        reached_enums, reached_structs = monomorphizer.reached_instances()
        for instantiations, concrete, reached in (
                (enum_instantiations, concrete_enums, reached_enums),
                (struct_instantiations, concrete_structs, reached_structs)):
            named = {instantiation_key(base, args) for base, args in instantiations}
            for (base, args), ty in reached.items():
                if ty.name in named:
                    continue
                named.add(ty.name)
                instantiations.add((base, args))
                concrete[ty.name] = ty

    def _judge_extension_error_arguments(self, monomorphizer, instances) -> None:
        """E3 for each generic-target extension template at each instance, with no copy.

        A call cuts the copy of a generic-target extension method (#1196), so no copy
        is cut here.
        """
        from sushi_lang.semantics.generics.extensions import judge_error_arguments
        judge_error_arguments(self.tables.generic_extensions, instances,
                              monomorphizer.substitutor)

    def _resolve_types(self) -> None:
        """resolve: struct field, enum variant, constant and spelled Result return types."""
        # AFTER monomorphization, so every struct/enum exists in the tables.
        from sushi_lang.semantics.passes.resolve import (
            resolve_constant_types, resolve_enum_variant_types, resolve_function_returns,
            resolve_struct_field_types)
        resolve_struct_field_types(self.tables.structs, self.tables.enums)
        resolve_enum_variant_types(self.tables.structs, self.tables.enums)
        resolve_constant_types(self.tables.constants, self.tables.structs, self.tables.enums)
        resolve_function_returns(self.unit_manager.units.values(),
                                 self.tables.structs, self.tables.enums)

    def _check_finite_types(self) -> bool:
        """finite-types: reject a type that contains itself by value (CE2095)."""
        # True stops the analysis -- every later pass assumes finitely-sized types.
        from sushi_lang.semantics.passes.finite_types import check_infinite_size_types
        return check_infinite_size_types(self.tables.structs, self.tables.enums,
                                         self.reporter)

    def _derive(self) -> None:
        """derive: the auto-derived hash() and clone() for every type."""
        # AFTER type resolution, and structs/enums before arrays, which may contain them.
        # The clone half carries no ordering constraint (#134).
        from sushi_lang.semantics.passes.derive import (
            register_all_struct_hashes, register_all_enum_hashes, register_all_array_hashes,
            register_all_clones,
        )
        register_all_struct_hashes(self.tables.structs, self.tables.derived_methods)

        register_all_enum_hashes(self.tables.enums, self.tables.derived_methods)

        register_all_array_hashes(self.tables.structs, self.tables.enums, self.tables.derived_methods)

        register_all_clones(self.tables.structs, self.tables.enums, self.tables.derived_methods)

    def _compute_effects(self, compilation_order: list[Unit]) -> None:
        """effects: which unit `var`s a call can change (#1608), transitively."""
        # Computed ONCE across EVERY unit -- the borrow pass runs per unit, so a per-unit
        # summary would make a cross-unit callee invisible.
        from sushi_lang.semantics.passes.var_changes import compute_var_changes
        self.var_changes = compute_var_changes(compilation_order, self.tables)

    def _check_units(self, compilation_order: list[Unit], monomorphizer) -> None:
        """scope, lowering, typecheck, lift, borrow and the SLIR stage, per unit, in one loop.

        Lowering runs after scope, because it reads the `Bindings` that scope writes. Its
        result goes to `self.shir`, and the body half of `typecheck` walks it; `typecheck`
        gives each body that it finished with no error to `lift`, `lift` gives each body
        that it finished to `borrow`, and `borrow` gives each body that it finished to the
        SLIR stage, which queues it for `_lower_to_slir`. A body whose
        walk in `typecheck` reported an error goes to `lift` and `borrow` too. The reporter of the unit tells lowering whether
        scope reported an error: in such a unit a hole does not stop the compile under the
        strict variable.
        """
        # Every unit is analysed with the global context, because units reference each
        # other, but each gets its own reporter so a diagnostic names the right file.
        for unit in compilation_order:
            if unit.ast is None:
                continue
            if self.reuse is not None and self.reuse.is_reused(unit):
                if self._replay(unit, monomorphizer, compilation_order):
                    continue
                self.reuse.fall_back(unit)
            self._check_unit(unit, monomorphizer)

    def _check_unit(self, unit: Unit, monomorphizer) -> None:
        """The body passes of one unit. A unit that records (`unit_reuse.py`) fills its
        record while they run."""
        record = self.reuse.recording(unit) if self.reuse is not None else None
        self.tables.perk_impls.on_question = (
            record.perk_question if record is not None else None)
        try:
            unit_reporter = self._unit_reporter(unit)
            passes = self._unit_passes(unit, unit_reporter, monomorphizer)
            passes.typecheck.body_record = record
            passes.scope.run(unit.ast)
            lower_unit(self.shir, unit, passes.scope.bindings,
                       DeclLookup.of(self.tables, unit.name),
                       scope_failed=unit_reporter.has_offered_errors)
            passes.typecheck.run(unit.ast)
            self._merge_unit(unit_reporter)
        finally:
            self.tables.perk_impls.on_question = None

    def _replay(self, unit: Unit, monomorphizer, compilation_order: list[Unit]) -> bool:
        """Ask again for each instance that the record of a reused unit names, in place of
        its body passes. False when a type of the record is not in this build: the unit
        then runs its body passes."""
        keys = self.reuse.replay(unit, self.tables)
        defaults = self.reuse.replay_defaults(unit, self.tables)
        if keys is None or defaults is None:
            return False
        reporter = self._unit_reporter(unit)
        for key in keys:
            if key not in monomorphizer.func_cache:
                self._request_function_instance(monomorphizer, compilation_order, key,
                                                (None, None), None, reporter)
        # The question cuts the copy of the default on a miss (#1516); the answer is not
        # read.
        for ty, method, static in defaults:
            self.tables.perk_impls.get_method(ty, method, static=static)
        self._merge_unit(reporter)
        return True

    def _fall_back(self, units: list[Unit], monomorphizer) -> bool:
        """Run the body passes of each reused unit of `units` after all. True when one ran.

        A reused unit that gets a template copy, or whose key changed after the per-unit
        loop, cannot keep its cached object. Its body passes run before the
        copy goes into its AST and before `_check_copies` checks the copy.
        """
        if self.reuse is None:
            return False
        fallen = list({unit.name: unit for unit in units
                       if unit is not None and self.reuse.is_reused(unit)}.values())
        for unit in fallen:
            self.reuse.fall_back(unit)
            self._check_unit(unit, monomorphizer)
        return bool(fallen)

    def _pending_homes(self, compilation_order: list[Unit], monomorphizer,
                       batch: list) -> list[Unit]:
        """The home unit of each copy that the next round of the fixpoint places."""
        units = {u.name: u for u in compilation_order if u.ast is not None}
        homes = [units.get(ext.home_unit or "") for ext in batch]
        if self.perk_copies is not None:
            homes += [self._home_unit(template.unit_name, compilation_order)
                      for template, _copy in self.perk_copies.pending]
            homes += [self._defaults_home(block.perk_name, compilation_order)
                      for block in self.perk_copies.pending_defaults]
        reached = [(unit, impl) for unit, impl in self._unreached_perk_impls
                   if not self._names_no_instance(impl)]
        homes += [unit for unit, _impl in reached]
        homes += [unit for ast, _fn in (monomorphizer.late_bodies or ())
                  for unit in compilation_order if unit.ast is ast]
        return homes

    def _unit_passes(self, unit: Unit, reporter: Reporter,
                     monomorphizer) -> _UnitPasses:
        """The scope, typecheck, lift and borrow passes and the SLIR stage of ONE unit, in
        its own scope.

        Two callers: the per-unit loop, and the check of the generic-target extension
        copies, which each go home to the unit of their template (#1064). A copy is
        checked with the unit name and the namespace table of that unit, so a private
        name and a name behind an alias mean in the copy what they mean in the template.
        """
        namespaces = self.tables.namespaces.get(unit.name)
        scope = ScopeAnalyzer(reporter, self.tables.constants, self.tables.structs,
                              self.tables.enums, self.tables.generic_enums,
                              self.tables.generic_structs, external_table=self.tables.externals,
                              namespaces=namespaces,
                              visibility=self.tables.visibility,
                              function_tables=(self.tables.funcs, self.tables.generic_funcs),
                              unit_namespaces=self.tables.namespaces)
        slir = SlirStage(self.shir, self.slir, unit=unit.name, overflow=self.overflow,
                         queue=self.slir_queue,
                         reporter=reporter, var_changes=self.var_changes,
                         told=self.slir_told,
                         initial_values=self.initial_values,
                         asked_by=monomorphizer.asked_by)
        borrow = BorrowChecker(reporter, tables=self.tables, shir=self.shir,
                               next_stage=slir.queue_body,
                               var_changes=self.var_changes, namespaces=namespaces,
                               program_failed=lambda: self.reporter.has_errors)
        lift = LiftPass(self.shir, next_stage=borrow.check_body, unit=unit.name)
        typecheck = TypeValidator(
            reporter, self.tables, current_unit_name=unit.name,
            monomorphized_functions=monomorphizer.monomorphized_functions,
            in_library_unit=unit.provenance is not None,
            namespaces=namespaces, checks_templates=_checks_templates(unit),
            shir=self.shir, next_stage=lift.check_body,
            program_failed=lambda: self.reporter.has_errors,
            marker_gate=MarkerGate.for_unit(unit, self.dont_panic))
        return _UnitPasses(scope, typecheck, lift, borrow, slir)

    @staticmethod
    def _entry_unit(compilation_order: list[Unit]) -> Optional[Unit]:
        """The unit the compiler was pointed at, and the home of every body it makes.

        A generic-target extension copy or perk implementation whose template names no
        unit of the build goes to this unit (`_home_unit`), for the same reason
        `generics/synthesis.py` names the entry unit: a body the compiler makes belongs to the unit the compiler was pointed at, and not
        to whichever unit the compilation order happens to put first (#736).

        A unit with no AST is never the answer, because every caller reads `.ast` off it.
        """
        entry = next((u for u in compilation_order
                      if u.ast is not None and getattr(u, "is_entry", False)), None)
        if entry is not None:
            return entry
        return next((u for u in compilation_order if u.ast is not None), None)

    def _home_unit(self, unit_name: Optional[str],
                   compilation_order: list[Unit]) -> Optional[Unit]:
        """The unit a template's copy goes home to: the unit that declared the template.

        ONE answer for an extension copy and a perk-implementation copy (#1064). A
        template whose unit is not in the build goes to the entry unit.
        """
        home = next((u for u in compilation_order
                     if u.ast is not None and u.name == unit_name), None)
        return home or self._entry_unit(compilation_order)

    def _adopt_extension_copy(self, extend_def: ExtendDef,
                              compilation_order: list[Unit]) -> None:
        """Give an extension copy its home unit and queue it for the check and codegen."""
        home = self._home_unit(extend_def.home_unit, compilation_order)
        extend_def.home_unit = home.name if home is not None else None
        self.monomorphized_extensions.append(extend_def)

    def _check_array_extensions(self, compilation_order: list[Unit],
                                monomorphizer) -> None:
        """Check each call-site-driven extension copy, to a fixpoint."""
        # An array-target template instantiates at the CALL SITE (the typecheck pass
        # queued it), and checking one monomorphized body can resolve a call that queues
        # another. The queue is drained until it is empty: a chain of copies that makes
        # no new type is finite, and its length is not a bound. A chain that grows
        # without end is CE0151 at the copy that the growth rule refuses
        # (`generics/instance_growth.py`), and a refused copy queues nothing more.
        #
        # A function copy cut after the per-unit loop started -- a late request of the
        # typecheck pass, or a call in an extension copy -- is checked in the same round
        # (#1155). Checking it can request another, so it is part of the same fixpoint.
        #
        # The copies are checked in the grow-first order (`instance_growth.GrowFirst`,
        # #1527): a copy whose chain grew is checked alone and first, so a chain that
        # grows without end reaches its refusal after about `MAX_GROWTH` checks. The other
        # copies are checked in rounds, as before. A growing copy that only reported calls
        # ask for is not checked: the program failed, and its chains add no new fault.
        from sushi_lang.semantics.generics.instance_growth import GrowFirst
        from sushi_lang.semantics.passes.finite_types import table_marks

        checked = 0
        growing_rounds = 0
        bound = self.MAX_NEW_TYPE_ROUNDS + self._template_count()
        order: GrowFirst[tuple[Unit, Any]] = GrowFirst(
            lambda copy: monomorphizer.growth_depth(_copy_key(copy[1])))
        while True:
            marks = table_marks(self.tables.structs, self.tables.enums)
            self._drain_pending_array_extensions(monomorphizer, compilation_order)
            if self.perk_copies is not None:
                self.perk_copies.register_drops()
            homes = self._pending_homes(compilation_order, monomorphizer,
                                        self.monomorphized_extensions[checked:])
            if self._fall_back(homes, monomorphizer):
                continue
            perk_copies = self._place_perk_copies(monomorphizer, compilation_order)
            perk_copies += self._place_reached_perk_impls()
            batch = self.monomorphized_extensions[checked:]
            functions = self._place_late_functions(monomorphizer, compilation_order)
            self._check_late_instance_clash(compilation_order, functions)
            checked = len(self.monomorphized_extensions)
            units = {u.name: u for u in compilation_order if u.ast is not None}
            order.add([(units[ext.home_unit or ""], ext) for ext in batch]
                      + perk_copies + functions)
            if order.has_growing():
                copy = order.pop()
                key = _copy_key(copy[1])
                if monomorphizer.only_reported_calls_ask(key):
                    monomorphizer.refuse_in_silence(key)
                else:
                    self._check_copies([copy], monomorphizer)
                continue
            copies = order.take_round()
            if not copies:
                if self.reuse is not None and self._fall_back(
                        self.reuse.drifted(compilation_order, self.monomorphized_extensions,
                                           drop_type_names(self.tables.perk_impls)),
                        monomorphizer):
                    continue
                break
            self._check_copies(copies, monomorphizer)
            if marks != table_marks(self.tables.structs, self.tables.enums):
                growing_rounds += 1
            if growing_rounds >= bound:
                self._refuse_pending_copies(monomorphizer)
                break

    # Rounds of the call-site copy fixpoint that make a new type, before the copies
    # still in the queue are refused, in addition to one round for each template. A finite
    # chain of different templates makes one new type for each link, so its length is at
    # most the number of templates. The growth rule refuses a chain that grows without end
    # (`instance_growth.MAX_GROWTH` copies of one template). This bound is for a chain
    # whose parent link the rule cannot read.
    MAX_NEW_TYPE_ROUNDS = 64

    def _template_count(self) -> int:
        """How many generic templates the program declares: functions, extension methods
        and perk implementations."""
        funcs = self.tables.generic_funcs
        function_ids = {id(f) for f in funcs.by_name.values()}
        function_ids |= {id(f) for unit in funcs.by_unit.values() for f in unit.values()}
        methods = sum(len(m) for m in self.tables.generic_extensions.by_type.values())
        impls = sum(1 for _template in self.tables.generic_perk_impls.held())
        return len(function_ids) + methods + impls

    # Rounds `_cut_templates_for_late_instantiations` takes before it stops.
    MAX_ARRAY_EXPANSION_ROUNDS = 8

    def _refuse_pending_copies(self, monomorphizer) -> None:
        """CE0151 at the call of each copy still in the queue when the fixpoint stops: an
        extension copy, a late function copy that waits for its place, and a perk copy
        (#1505)."""
        pending = self.tables.pending_extension_instantiations
        self.tables.pending_extension_instantiations = []
        for request in pending:
            self._record_copy_request(monomorphizer, request)
            self._refuses_copy(monomorphizer, request, force=True)
        waiting = monomorphizer.late_bodies or []
        monomorphizer.late_bodies = []
        for _ast, funcdef in waiting:
            monomorphizer.function_monomorphizer.refuse_at_the_bound(funcdef)
        if self.perk_copies is not None:
            self.perk_copies.refuse_pending()

    @staticmethod
    def _record_copy_request(monomorphizer, request) -> None:
        """Give the key of a queued copy its site and its parent, the first ones only."""
        monomorphizer.record_copy_site(request.key, request.site, request.parent)

    @staticmethod
    def _refuses_copy(monomorphizer, request, force: bool = False) -> bool:
        """CE0151 when a queued copy makes its chain grow without end (or `force`)."""
        from sushi_lang.semantics.generics.extension_targets import extension_template_id
        from sushi_lang.semantics.generics.type_display import display_type
        template = request.template

        def instance() -> str:
            text = f"{display_type(request.target_type)}.{template.name}"
            if request.method_type_args:
                text += f"@({', '.join(display_type(a) for a in request.method_type_args)})"
            return text

        return monomorphizer.refuses_growth(
            request.key, ("method", extension_template_id(template)),
            (*request.receiver_args, *request.method_type_args), "method", template.name,
            instance, force=force)

    def _drain_pending_array_extensions(self, monomorphizer, compilation_order) -> None:
        """Monomorphize every queued call-site extension instantiation.

        The typecheck pass queued (template, target, receiver args, method args) while
        it resolved calls -- an array template's element (ruling 3) or a
        method-generic's solved margs (Phase 4). Each becomes a concrete ExtendDef with
        its own body, goes home to the unit of its template, and has its body's function instantiations collected exactly as the
        struct-target round above does (#392).
        """
        pending = self.tables.pending_extension_instantiations
        if not pending:
            return
        from sushi_lang.semantics.generics.extensions import monomorphize_extension_method

        self.tables.pending_extension_instantiations = []
        fn_instantiations = set()
        new_defs = []
        for request in pending:
            self._record_copy_request(monomorphizer, request)
            if self._refuses_copy(monomorphizer, request):
                continue
            refused = monomorphizer.constraint_violations
            extend_def = monomorphize_extension_method(
                request.template, request.target_type, request.receiver_args,
                substitutor=monomorphizer.substitutor,
                method_type_args=request.method_type_args)
            # A body that names a refused instance is not checked: the refusal stands.
            if monomorphizer.constraint_violations != refused:
                continue
            extend_def.instance_key = request.key
            new_defs.append(extend_def)
            self._adopt_extension_copy(extend_def, compilation_order)
        self._intern_late_type_instantiations(monomorphizer, new_defs)
        for extend_def in new_defs:
            fn_instantiations |= monomorphizer.collect_from_extension_body(extend_def)
        if fn_instantiations:
            monomorphizer.monomorphize_all_functions(fn_instantiations, compilation_order)

    def _place_perk_copies(self, monomorphizer,
                           compilation_order: list[Unit]) -> list[tuple[Unit, ExtendWithDef]]:
        """Put each perk method copy cut since the last round in its home unit.

        A copy is cut on demand (`generics/perk_copies.py`), at any point from the
        `monomorphize` stage on, and its body waits until here: placed during the
        per-unit loop, a copy in a unit the loop has not reached would be checked twice.
        """
        placed: list[tuple[Unit, ExtendWithDef]] = []
        if self.perk_copies is None:
            return placed
        fn_instantiations: set = set()
        for template, copy in self.perk_copies.take_pending():
            home = self._adopt_perk_copy(template.unit_name, template.filename, copy,
                                         compilation_order, monomorphizer, fn_instantiations)
            if home is not None:
                placed.append((home, copy))
        for block in self.perk_copies.take_pending_defaults():
            placed += self._adopt_defaults(block, compilation_order, monomorphizer,
                                           fn_instantiations)
        if fn_instantiations:
            monomorphizer.monomorphize_all_functions(fn_instantiations, compilation_order)
        return placed

    def _start_late_requests(self, monomorphizer, compilation_order: list[Unit]) -> None:
        """From the per-unit loop on, a function copy is LATE (#1155).

        The typecheck pass can ask for an instance that the early collection did not
        make, through `tables.request_function_instance`. A copy cut from now on does
        not go into its AST at once, because the per-unit loop is walking the ASTs: it
        waits in `late_bodies`, and `_check_array_extensions` puts it in and checks it.
        """
        monomorphizer.late_bodies = []
        if self.perk_copies is not None:
            self.tables.perk_impls.on_drop_read = self.perk_copies.register_drops
        self.tables.record_copy_asker = monomorphizer.record_asker
        self.tables.request_function_instance = (
            lambda key, site, parent, reporter: self._request_function_instance(
                monomorphizer, compilation_order, key, site, parent, reporter))

    def _request_function_instance(self, monomorphizer, compilation_order: list[Unit],
                                   key, site, parent, reporter: Reporter) -> bool:
        """Cut the function instance a call asks for. True when a rule refused it.

        `key` is (declaring unit, name, type arguments), `site` the (span, file) of the
        call, which is where a refusal points, and `parent` the key of the copy whose body
        makes the call: the growth rule reads that chain (CE0151). The copy goes through
        the monomorphizer as an early instance does: its signature is declared now, so the
        call has it, and every instance its body names is cut with it.

        A constraint refusal goes to `reporter`, the reporter of the body that makes the
        call. So a refusal in a copy of a refused template is muted, as every other
        diagnostic of that copy is (rule R7 of #1070, ruling R-BC), and the analysis does
        not stop. A copy whose cut refused an instance waits for no check: the refusal
        stands, as for an extension copy.
        """
        from sushi_lang.semantics.generics.extension_targets import function_instance_key
        from sushi_lang.semantics.passes.finite_types import table_marks

        site_key = function_instance_key(*key)
        if site[0] is not None:
            monomorphizer.sites.setdefault(site_key, site)
        if parent is not None:
            monomorphizer.parents.setdefault(site_key, parent)
        marks = table_marks(self.tables.structs, self.tables.enums)
        violations = monomorphizer.constraint_violations
        waiting = len(monomorphizer.late_bodies)
        with monomorphizer.constraint_validator.reporting_to(reporter):
            monomorphizer.monomorphize_all_functions({key}, compilation_order)
        self._settle_new_instances(marks)
        if monomorphizer.constraint_violations == violations:
            return monomorphizer.was_refused(site_key)
        del monomorphizer.late_bodies[waiting:]
        return True

    def _place_late_functions(self, monomorphizer,
                              compilation_order: list[Unit]) -> list[tuple[Unit, FuncDef]]:
        """Put each waiting function copy into its AST, and answer (home unit, copy)."""
        waiting = monomorphizer.late_bodies or []
        monomorphizer.late_bodies = []
        placed = []
        for ast, funcdef in waiting:
            ast.functions.append(funcdef)
            home = next(u for u in compilation_order if u.ast is ast)
            placed.append((home, funcdef))
        return placed

    def _drop_unreached_perk_impls(self, compilation_order) -> None:
        """Forget an implementation whose `@(...)` target names no instance (#698).

        `extend Box@(Point) with Named` is a CONSTRAINT on one instantiation: it holds
        for `Box@(Point)` and for nothing else. Where the program never names that
        instantiation there is no type to check a body against and no method to emit,
        which is the state a generic EXTENSION on the same target is already left in --
        its copy is simply never cut. Leaving the implementation in the walks reached
        the typecheck pass as a CE2001 about the target and the backend as a CE0045.
        """
        from sushi_lang.semantics.passes.types.perks import validate_unreached_header

        unreached = self._names_no_instance
        for unit in compilation_order:
            impls = unit.ast.perk_impls if unit.ast is not None else None
            if not impls:
                continue
            dropped = [impl for impl in impls if unreached(impl)]
            if not dropped:
                continue
            unit.ast.perk_impls = [impl for impl in impls if not unreached(impl)]
            self._unreached_perk_impls.extend((unit, impl) for impl in dropped)
            # The header of a dropped one is still a written declaration (#898).
            unit_reporter = self._unit_reporter(unit)
            for impl in dropped:
                validate_unreached_header(self.tables, impl, unit_reporter)
            self._merge_unit(unit_reporter)

    def unreached_perk_impls(self, unit: Unit) -> list[ExtendWithDef]:
        """The written implementations of `unit` whose `@(...)` target no unit names.

        The drop (#698) took them out of the unit's AST, but each one is still a written
        declaration: the library index lists it.
        """
        return [impl for home, impl in self._unreached_perk_impls if home is unit]

    def _names_no_instance(self, impl) -> bool:
        """The `@(...)` target of a perk implementation names no interned instance."""
        from sushi_lang.semantics.generics.types import GenericTypeRef
        from sushi_lang.semantics.type_resolution import resolve_unknown_type
        return (isinstance(impl.target_type, GenericTypeRef)
                and isinstance(
                    resolve_unknown_type(impl.target_type, self.tables.structs.by_name,
                                         self.tables.enums.by_name),
                    GenericTypeRef))

    def _place_reached_perk_impls(self) -> list[tuple[Unit, ExtendWithDef]]:
        """Put back each dropped implementation whose instance a late cut interned.

        The typecheck pass cuts an inferred generic call late (ruling E4), so the
        instance `Box@(string)` of `extend Box@(string) with Show` can come after the
        drop. The implementation goes back into its unit, and the fixpoint checks it
        as it checks a perk copy. Answers (unit, implementation).
        """
        placed = [(unit, impl) for unit, impl in self._unreached_perk_impls
                  if not self._names_no_instance(impl)]
        if not placed:
            return placed
        self._unreached_perk_impls = [pair for pair in self._unreached_perk_impls
                                      if pair not in placed]
        for unit, impl in placed:
            unit.ast.perk_impls.append(impl)
        return placed

    def _monomorphize_generic_perk_impls(self, monomorphizer, struct_instantiations,
                                         concrete_structs, enum_instantiations,
                                         concrete_enums) -> None:
        """Register the header of the copy of each generic-target perk implementation for
        each instance the program names, so the instance implements the perk.

        No written method is cut here (#1524): a question cuts each method that it reaches
        (`PerkCopies`), and the copy goes home to the unit that DECLARED the template,
        which is the same rule a monomorphized generic function follows (#495).

        A header that does not register meets a consumer's implementation of a LIBRARY
        template, which is the sanctioned override. A user's template beside a concrete
        implementation of the same perk is refused in the collect pass (CE4002).
        """
        from sushi_lang.semantics.generics.extensions import monomorphize_all_perk_impls

        templates = self.tables.generic_perk_impls
        if not templates or self.perk_copies is None:
            return
        instances = monomorphize_all_perk_impls(
            templates, struct_instantiations, concrete_structs,
            enum_instantiations, concrete_enums,
            substitutor=monomorphizer.substitutor)
        # A fixed order (the name), so the copies of the predefined perks are cut in the
        # same order in each run.
        for _key, (template, target, type_args) in sorted(instances.items()):
            self.perk_copies.register_header(template, target, type_args)

    def _defaults_home(self, perk_name: str, compilation_order: list[Unit]) -> Optional[Unit]:
        """The home of the default copies of a perk: the unit of the perk (PC18)."""
        return self._home_unit(self.tables.perks.units.get(perk_name), compilation_order)

    def _adopt_defaults(self, block: ExtendWithDef, compilation_order: list[Unit],
                        monomorphizer, fn_instantiations: set
                        ) -> list[tuple[Unit, ExtendWithDef]]:
        """Put a block of default copies in the unit of its perk (PC18)."""
        perk = block.perk_name
        home = self._adopt_perk_copy(self.tables.perks.units.get(perk),
                                     self.tables.perks.files.get(perk), block,
                                     compilation_order, monomorphizer, fn_instantiations)
        return [] if home is None else [(home, block)]

    def _adopt_perk_copy(self, unit_name: Optional[str], filename: Optional[str], impl,
                         compilation_order: list[Unit], monomorphizer,
                         fn_instantiations: set) -> Optional[Unit]:
        """Put a perk-implementation copy in its home unit: the unit of its template, or
        for a block of default copies the unit of the perk. `filename` is the file of
        that unit.

        The function instances its bodies name are added to `fn_instantiations`.
        Answers the home unit.
        """
        home = self._home_unit(unit_name, compilation_order)
        if home is not None:
            home.ast.perk_impls.append(impl)
        self._intern_perk_copy_signatures(monomorphizer, impl.methods)
        for method in impl.methods:
            fn_instantiations |= monomorphizer.collect_from_perk_method_body(
                impl.target_type, method, filename)
        return home

    def _intern_perk_copy_signatures(self, monomorphizer, methods) -> None:
        """The generic instances that `methods`, of one perk copy, name, as an extension
        copy has them: `Maybe@(Box@(i32))` in the copy for `Box@(i32)` of a method that
        returns `Maybe@(Self)`, or `Tag@(i32)` of a parameter `Tag@(T)`. Nothing else
        may name them.

        In the `monomorphize` stage, `resolve` and `derive` settle what this interns, and
        the late-instantiation loop cuts the perk copies of the new instances. From the
        per-unit loop on, the one late interner settles them.
        """
        if monomorphizer.late_bodies is None:
            from sushi_lang.semantics.generics.late_interning import intern_copy_signatures
            intern_copy_signatures(self.tables, monomorphizer, methods)
        else:
            self._intern_late_type_instantiations(monomorphizer, methods)

    def _cut_templates_for_late_instantiations(self, monomorphizer, struct_instantiations,
                                               enum_instantiations) -> None:
        """Register the headers of the perk copies for every instantiation interned AFTER
        the collector ran.

        The headers of the generic-target perk-implementation copies are registered for
        the instantiations the instantiate pass collected, and each instance gets the E3
        judge of the generic-target extension templates. A type a generic BODY names --
        `let Box@(T) b` in `outer@(T)`, or the return of a generic it calls -- is
        interned only while that body is substituted, so `Box<string>` existed and had
        no `show()` (#555). The tables are the authority on what exists: every interned
        instantiation that was not seen yet gets both here. The copy of a method that the
        backend calls (`perk_copies.IMPLICIT_METHODS`) can intern more types, so this
        runs to a fixpoint; the bound exists so a
        pathological program cannot spin, and reaching it drops an instantiation, which
        surfaces as the ordinary CE2008, never as a hang. A call cuts the copy of a
        generic-target extension method (#1196).
        """
        from sushi_lang.semantics.generics.extension_targets import instantiation_key

        seen = {instantiation_key(base, args) for base, args in struct_instantiations}
        seen |= {instantiation_key(base, args) for base, args in enum_instantiations}

        def late(table) -> dict:
            return {name: ty for name, ty in table.by_name.items()
                    if getattr(ty, "generic_base", None) and getattr(ty, "generic_args", None)
                    and name not in seen}

        for _round in range(self.MAX_ARRAY_EXPANSION_ROUNDS):
            late_structs = late(self.tables.structs)
            late_enums = late(self.tables.enums)
            if not late_structs and not late_enums:
                return
            seen.update(late_structs)
            seen.update(late_enums)
            struct_insts = {(ty.generic_base, ty.generic_args) for ty in late_structs.values()}
            enum_insts = {(ty.generic_base, ty.generic_args) for ty in late_enums.values()}

            self._monomorphize_generic_perk_impls(
                monomorphizer, struct_insts, late_structs, enum_insts, late_enums)
            self._judge_extension_error_arguments(
                monomorphizer, [*late_structs.values(), *late_enums.values()])

    def _intern_late_type_instantiations(self, monomorphizer, extend_defs) -> None:
        """Intern the type instantiations a call-site-solved copy names (risk 1).

        A solved method argument can name an instantiation (`List@(bool)`) that appears
        NOWHERE else in the program, and the copy is created after `resolve`,
        `finite-types` and `derive` have run. Every fully-concrete GenericTypeRef in
        the copies' signatures and `let` annotations goes through the late interner.
        """
        from sushi_lang.semantics.generics.late_interning import copy_signature_types
        self._intern_generic_type_refs(monomorphizer, copy_signature_types(extend_defs))

    def _intern_generic_type_refs(self, monomorphizer, types) -> None:
        """The one late interner, over the program tables (`generics/late_interning.py`)."""
        from sushi_lang.semantics.generics.late_interning import intern_generic_type_refs
        intern_generic_type_refs(self.tables, monomorphizer, self.reporter, types)

    def _settle_new_instances(self, marks) -> None:
        """Settle what the program tables gained after `marks` (`generics/late_interning.py`)."""
        from sushi_lang.semantics.generics.late_interning import settle_new_instances
        settle_new_instances(self.tables, self.reporter, marks)

    def _check_copies(self, copies: list[tuple[Unit, Any]], monomorphizer) -> None:
        """scope, lowering, typecheck, lift and borrow over each copy cut after the loop.

        A late function copy (#1155), an extension copy of a generic or an array target,
        and a perk copy cut on a miss (#699). Each copy is checked with the passes of
        its HOME unit, the unit that declared the template (#1064): its private functions
        and its aliases are the copy's too. The passes run in the per-unit order, and
        `typecheck` walks the SHIR body of the copy.

        A copy of a checked template reports only the per-instance remainder (#1070, R7):
        the passes run for the stamps that the backend reads. A copy of a consumed
        library's template keeps its full check, and one diagnostic that two copies give
        is merged one time.

        Lowering runs after the scope pass of each copy, as in the per-unit loop: this is
        the point where the fixpoint places a copy (ir.md 9 Q2). The copy is listed in its
        home unit.
        """
        by_home: dict[str, tuple[Unit, list[Any]]] = {}
        for home, node in copies:
            by_home.setdefault(home.name, (home, []))[1].append(node)

        seen = {diagnostic_identity(d) for d in self.reporter.items}
        for home, nodes in by_home.values():
            scratch = self._unit_reporter(home)
            passes = self._unit_passes(home, scratch, monomorphizer)
            lookup = DeclLookup.of(self.tables, home.name)
            for node in nodes:
                entry = _copy_entry(node)
                written = len(passes.scope.bindings)
                entry.scope(passes.scope, node)
                lower_copy(self.shir, home, node, passes.scope.bindings[written:], lookup,
                           scope_failed=scratch.has_offered_errors)
                scratch.leave_body()
                entry.typecheck(passes.typecheck, node)
                scratch.leave_body()
            self._merge_new(scratch, seen)

    def _merge_new(self, scratch: Reporter, seen: set) -> None:
        """Hand a copy check's findings to the program reporter, each one time."""
        self._offered.update(scratch.errors_offered)
        for diagnostic in in_source_order(scratch.items):
            identity = diagnostic_identity(diagnostic)
            if identity in seen:
                continue
            seen.add(identity)
            self.reporter.items.append(diagnostic)

    def _file_iterator_extensions(self, monomorphizer) -> None:
        """shadowing, first: file each concrete `Iterator@(...)` extension under its
        settled key (`FunctionCollector.file_iterator_extensions`).

        The item of the key is interned and resolved, and its item mode is settled by
        the owner of the tables, the rule a receiver at a call follows.
        """
        from sushi_lang.semantics.generics.iterators import settle_in_tables
        from sushi_lang.semantics.generics.types import GenericTypeRef
        from sushi_lang.semantics.type_resolution import resolve_type_recursively
        from sushi_lang.semantics.type_walk import walk_named_types

        def settle(target):
            self._intern_generic_type_refs(monomorphizer, [
                held for held in walk_named_types(target, through_declarations=False)
                if isinstance(held, GenericTypeRef)])
            resolved = resolve_type_recursively(
                target, self.tables.structs.by_name, self.tables.enums.by_name)
            return settle_in_tables(resolved, self.tables.enums)

        if self._function_collector is not None:
            self._function_collector.file_iterator_extensions(settle)

    def _check_extension_shadows_builtin(self, sites: dict) -> None:
        """Reject an extension method that collides with a built-in (CE2097).

        The question is asked per instance, because the answer can differ: a type with no
        derived `hash()` may take an extension `hash()`. The report is per WRITTEN
        declaration: the copies of one template share its identity and its spans, so
        they are one fault. An `extend T[]` or an `extend Iterator@(T)` template is judged
        where it is written, on the receiver `T[]` or `Iterator@(T)`. It is not in the
        extension table, and no copy of it is ever cut for a built-in name, because the
        built-in answers every call first. For the same reason a generic-target template
        is judged at each instance of its target that exists, with or without a copy
        (#1196). A method-generic extension on a concrete target (`extend i32[] len@(U)`)
        is judged on that target, with no call (#1431).
        """
        from sushi_lang.semantics.generics.builtin_methods import builtin_method_exists
        from sushi_lang.semantics.generics.extension_targets import (
            ARRAY_BASE_KEY, ITERATOR_BASE_KEY, element_receiver, extend_header,
            extension_template_id, written_header, written_target)
        from sushi_lang.semantics.generics.extensions import (
            copy_identity, method_generic_on_concrete, templates_by_instance)
        from sushi_lang.semantics.generics.monomorphize.order import in_site_order
        from sushi_lang.semantics.generics.opaque import holds_opaque
        from sushi_lang.semantics.generics.type_display import display_type
        from sushi_lang.semantics.generics.types import TypeParameter
        from sushi_lang.semantics.statics import collides_with_builtin_static
        from sushi_lang.semantics.typesys import Type

        collisions: dict = {}

        def collide(target_type, method_name: str, method, template_id, written,
                    header) -> None:
            stdlib = self._stdlib_method_beside(target_type, method_name, method)
            if stdlib is not None or builtin_method_exists(
                    target_type, method_name, self.tables.derived_methods) or (
                    method.is_static
                    and collides_with_builtin_static(target_type, method_name)):
                key = _written_declaration(method, template_id)
                collisions.setdefault(key, []).append(
                    (target_type, method_name, method, written, header, stdlib))

        for method in list(self.tables.extensions.records()):
            target_type = method.target_type
            written = method.template_target or display_type(target_type)
            collide(target_type, method.name, method, method.template_id, written,
                    method.template_header or extend_header(written, ()))

        types: list[Type] = [*self.tables.structs.by_name.values(),
                             *self.tables.enums.by_name.values()]
        instances = [ty for ty in types if not holds_opaque(ty)]
        for instance, template in list(templates_by_instance(
                self.tables.generic_extensions, instances, self.tables)):
            collide(instance, template.name, template, *copy_identity(template))

        # A static is judged on the base name of its target, with no instance (#1489).
        for methods in list(self.tables.generic_extensions.by_type.values()):
            for template in list(methods.values()):
                decl = template.decl
                if template.is_static and decl is not None and decl.target_type is not None:
                    collide(decl.target_type, template.name, template,
                            *copy_identity(template))

        for template, receiver in method_generic_on_concrete(self.tables.generic_extensions):
            collide(receiver, template.name, template, extension_template_id(template),
                    display_type(receiver), extend_header(display_type(receiver), ()))

        for base in (ARRAY_BASE_KEY, ITERATOR_BASE_KEY):
            templates = self.tables.generic_extensions.by_type.get(base, {})
            for (method_name, _key, _unit), template in templates.items():
                receiver = element_receiver(
                    base, TypeParameter(name=template.type_params[0]))
                decl = template.decl
                written_decl = decl is not None and decl.target_type is not None
                collide(receiver, method_name, template,
                        extension_template_id(template),
                        (written_target(decl.target_type, decl.target_params)
                         if written_decl else display_type(receiver)),
                        (written_header(decl.target_type, decl.target_params)
                         if written_decl else extend_header(display_type(receiver), ())))

        for found in collisions.values():
            first = in_site_order(
                found, sites, lambda item: getattr(item[0], "name", None),
                lambda item: (display_type(item[0]),))[0]
            self._reject_builtin_shadow(*first)

    def _check_perk_methods_shadow_builtin(self, compilation_order: list[Unit]) -> bool:
        """Reject a method of a perk implementation that a built-in answers first (CE2097).

        A perk implementation overrides a built-in that yields to a perk (a derived
        `hash()`, a primitive `to_str()`). A built-in family that answers BEFORE a perk
        (`string.len()`, an array `len()`, `List@(T).len()`) or a built-in static
        (`f64.from_bits()`) leaves the perk method with no call, and its symbol can meet
        the symbol of the stdlib at the link (#1504). Each WRITTEN implementation is
        judged once: a concrete target on its type, and a template on its target over
        opaque parameters (`T[]`, `List@(T)`), so no instance of the target is needed: an
        instance can be made late, in a generic body. A default body that the
        implementation does not write is judged too, with the caret at the perk of the
        implementation and a note at the default. Answers whether it reported.
        """
        from sushi_lang.semantics.ast_walk import is_written
        from sushi_lang.semantics.generics.type_display import display_type
        from sushi_lang.semantics.generics.types import GenericTypeRef
        from sushi_lang.semantics.passes.types.templates import opaque_perk_receiver
        from sushi_lang.semantics.template_scope import template_scope
        from sushi_lang.semantics.type_resolution import resolve_unknown_type

        tables = self.tables
        files = {unit.name: str(unit.file_path) for unit in compilation_order
                 if getattr(unit, "file_path", None) is not None}
        written: dict[int, list[FuncDef]] = {}
        for found in list(tables.perk_impls.methods_of()):
            if not found.held.is_default and is_written(found.held.impl):
                written.setdefault(id(found.held.impl), []).append(found.method)
        reported = False
        for held in list(tables.perk_impls.held()):
            if held.is_default or not is_written(held.impl):
                continue
            target = resolve_unknown_type(held.impl.target_type, tables.structs.by_name,
                                          tables.enums.by_name)
            if target is None or isinstance(target, GenericTypeRef):
                continue
            reported |= self._reject_perk_shadows(
                held.impl, written.get(id(held.impl), []), target, display_type(target),
                files.get(held.unit_name))

        templates = tables.perk_impls.templates
        if templates is None:
            return reported
        # The receiver over opaque parameters is interned in an overlay, so the program
        # tables keep no instance over a type parameter (CE0148).
        scope = template_scope(tables)
        for template in list(templates.held()):
            if not template.type_params:
                continue
            receiver = opaque_perk_receiver(scope, template)
            reported |= self._reject_perk_shadows(
                template.impl, list(templates.template_methods(template)), receiver,
                display_type(template.impl.target_type), template.filename,
                static_target=template.impl.target_type)
        return reported

    def _reject_perk_shadows(self, impl: ExtendWithDef, methods: list, receiver,
                             written: str, filename: Optional[str],
                             static_target=None) -> bool:
        """CE2097 for each method of one written perk implementation that a built-in of
        `receiver` answers first: the `methods` it writes, then the defaults it omits.
        Answers whether it reported.
        `static_target` is the target that a static is judged on, when `receiver` is an
        instance of a template or None."""
        from sushi_lang.semantics.generics.builtin_methods import (
            builtin_method_beats_perk, note_default, reject_builtin_static_shadow)
        from sushi_lang.semantics.generics.type_display import display_type
        from sushi_lang.semantics.statics import collides_with_builtin_static, static_owner

        static_target = static_target if static_target is not None else receiver
        perk = impl.perk_name
        perk_file = self.tables.perks.files.get(perk)
        judged = [(method.name, method.is_static, method.name_span or method.loc, None)
                  for method in methods]
        for sig in self.tables.perk_impls.omitted_defaults(impl):
            default = sig.default
            judged.append((sig.name, sig.is_static, impl.perk_name_span or impl.loc,
                           (f"perk '{perk}' gives '{sig.name}()' this default body",
                            getattr(default, "name_span", None) or sig.name_span,
                            perk_file)))
        reported = False
        for name, is_static, span, default in judged:
            if is_static:
                if collides_with_builtin_static(static_target, name):
                    reject_builtin_static_shadow(self.reporter, span, name, written,
                                                 static_owner(static_target),
                                                 filename=filename, default=default)
                    reported = True
                continue
            if not builtin_method_beats_perk(receiver, name, self.tables.derived_methods):
                continue
            reported = True
            diagnostic = er.emit_with(self.reporter, er.ERR.CE2097, span,
                                      filename=filename, name=name, type=written)
            diagnostic.note(
                f"'{display_type(receiver)}.{name}()' is defined by the compiler")
            note_default(diagnostic, default)
            diagnostic.help("this built-in method is always chosen before a perk method, "
                            "so this one could never be called -- rename it").emit()
        return reported

    def _warn_hidden_imported_extensions(self) -> None:
        """CW3007: a unit's own extension hides an imported public one (C3).

        The own extension wins in its unit, as an own declaration wins over an imported
        flat name, and the warning says so at the declaration. A template is asked once,
        as written, against the templates of the same base, name and target key; its
        copies are not asked again.
        """
        from sushi_lang.semantics.generics.type_display import display_type
        from sushi_lang.semantics.visibility import hides_import, warn_hidden_extension

        def scope_of(unit_name):
            table = self.tables.namespaces.get(unit_name)
            return table.scope if table is not None else None

        for own in list(self.tables.extensions.records()):
            if own.template_id is not None or own.unit_name is None:
                continue
            scope = scope_of(own.unit_name)
            for other in self.tables.extensions.declarations(own.target_type, own.name):
                if hides_import(self.tables.visibility, own, other, scope):
                    warn_hidden_extension(
                        self.reporter, own, other,
                        f"{display_type(own.target_type)}.{own.name}")

        templates = self.tables.generic_extensions
        for base, methods in list(templates.by_type.items()):
            for own in list(methods.values()):
                decl = own.decl
                if own.unit_name is None or decl is None or decl.target_type is None:
                    continue
                scope = scope_of(own.unit_name)
                for other in templates.declarations(base, own.name):
                    if other.target_key == own.target_key and hides_import(
                            self.tables.visibility, own, other, scope,
                            target=decl.target_type):
                        warn_hidden_extension(
                            self.reporter, own, other,
                            f"{display_type(decl.target_type)}.{own.name}")

    def _stdlib_method_beside(self, target_type, method_name: str, method):
        """The stdlib method on a built-in type that `method` takes the name of, or None.

        C2 for R1 (`docs/design/extension-visibility.md`): a public extension that a
        Sushi-source stdlib module declares on a built-in type is visible in every unit,
        so an extension of its name in another unit could never be called. A
        generic-target stdlib method has no row until a call cuts its copy, so the one
        lookup of the templates answers too (#1196).
        """
        from sushi_lang.semantics.generics.extensions import target_methods_of
        from sushi_lang.semantics.visibility import is_stdlib_builtin_method
        tables = self.tables
        others = [*tables.extensions.declarations(target_type, method_name),
                  *target_methods_of(tables.generic_extensions, target_type, method_name,
                                     tables)]
        for other in others:
            if (other.unit_name != method.unit_name
                    and is_stdlib_builtin_method(other, target_type)):
                return other
        return None

    def _reject_builtin_shadow(self, target_type, method_name: str, method,
                               written: str, header: str, stdlib=None) -> None:
        """CE2097 for one written declaration, at the instance `target_type`.

        `written` is the target as the source wrote it (`Box@(T)`, `T[]`), and `header`
        the declaration header (`extend@(T) Box@(T)`, #1442). `stdlib` is
        the stdlib method it collides with, when a Sushi-source module declares it; the
        note then points at that declaration.
        """
        from sushi_lang.semantics.generics.builtin_methods import (
            builtin_method_beats_perk, reject_builtin_static_shadow)
        from sushi_lang.semantics.generics.type_display import display_type
        from sushi_lang.semantics.statics import collides_with_builtin_static, static_owner
        from sushi_lang.semantics.typesys import IteratorType

        if method.is_static and collides_with_builtin_static(target_type, method_name):
            reject_builtin_static_shadow(
                self.reporter, method.name_span or method.loc, method_name, written,
                static_owner(target_type), filename=getattr(method, "filename", None))
            return
        diagnostic = er.emit_with(
            self.reporter, er.ERR.CE2097,
            method.name_span or method.loc,
            filename=getattr(method, "filename", None),
            name=method_name, type=written,
        )
        if stdlib is not None and stdlib.name_span is not None:
            diagnostic.note_at(
                f"the stdlib module <{stdlib.unit_name}> declares "
                f"'{display_type(target_type)}.{method_name}()' here, and it is "
                "visible in every unit", stdlib.name_span, stdlib.filename)
        else:
            diagnostic.note(
                f"'{display_type(target_type)}.{method_name}()' is defined by the compiler")
        # An iterator is no target of a perk implementation, a built-in that answers
        # before a perk refuses a perk method of its name too (#1504), and a perk method
        # beside a stdlib extension is CE4007.
        if (stdlib is not None or isinstance(target_type, IteratorType)
                or builtin_method_beats_perk(
                    target_type, method_name, self.tables.derived_methods)):
            diagnostic.help(
                "a built-in method is always chosen before an extension method, so "
                "this one could never be called -- rename it").emit()
            return
        diagnostic.help(
            "a built-in method is always chosen before an extension method, so "
            f"this one could never be called -- rename it, or provide "
            f"'{method_name}()' through a perk implementation "
            f"('{header} with <Perk>'), which does "
            "take precedence"
        ).emit()

    def _check_entrypoint(self, compilation_order: list[Unit]) -> None:
        """Main's rule, whole. The ONE home of it (#674).

        It used to have three: the pipeline asked whether a main exists (CE3007) and
        whether a library carries one (CE3501), the collect pass read its return type
        (CE0106), and this pass -- named for main's signature -- checked no signature at
        all and set one bool.

        The order is the ruling's: the entry point exists, a library refuses one, the
        return is a bare integer with no `| E` (docs/design/error-channel.md), and the parameter is `string[] args` -- with no mode, since
        argv is a borrowed view the runtime owns (#844) -- or nothing. The last
        answers `main_expects_args`, which the back end reads to hand argv on.
        """
        from sushi_lang.semantics.generics.type_display import display_type
        from sushi_lang.semantics.type_predicates import is_integer_type
        from sushi_lang.semantics.typesys import DynamicArrayType

        mains = [func for unit in compilation_order if unit.ast is not None
                 for func in unit.ast.functions if func.name == "main"]

        if self.is_library:
            # A library must not carry main(): `--lib` used to embed it into the .slib
            # silently, where it collides at link time in every consumer.
            for func in mains:
                er.emit(self.reporter, er.ERR.CE3501, func.name_span)
        elif not mains:
            # Without this the missing `_main` symbol reached the LINKER, so the user
            # got raw `cc` stderr and then a CE0000 "this is a compiler bug" -- for a
            # condition in their own program (#251).
            er.emit_with(self.reporter, er.ERR.CE3007, None) \
                .help("add `fn main() i32:` to the program, or compile it as a library "
                      "with `--lib`").emit()

        for func in mains:
            ret_ty = func.ret
            if ret_ty is not None and not is_integer_type(ret_ty):
                er.emit(self.reporter, er.ERR.CE0106,
                        getattr(func, "ret_span", None) or func.name_span,
                        type=display_type(ret_ty))
            elif ret_ty is not None and func.err_type is not None:
                er.emit(self.reporter, er.ERR.CE0106,
                        func.err_span or func.ret_span or func.name_span,
                        type=f"{display_type(ret_ty)} | {display_type(func.err_type)}")

        def is_args(param) -> bool:
            return (param.name == "args"
                    and not param.is_nom
                    and isinstance(param.ty, DynamicArrayType)
                    and param.ty.base_type == BuiltinType.STRING)

        if not self.is_library:
            for func in mains:
                wrong = [p for i, p in enumerate(func.params) if i > 0 or not is_args(p)]
                if wrong:
                    er.emit(self.reporter, er.ERR.CE0138,
                            wrong[0].name_span or wrong[0].type_span or func.name_span)

        self.main_expects_args = bool(mains) and [
            is_args(p) for p in mains[0].params] == [True]
