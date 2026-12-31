"""Perk definition and implementation collection."""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import (
    TYPE_CHECKING, Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple)

from sushi_lang.internals.report import Reporter, Span
from sushi_lang.internals import errors as er
from sushi_lang.internals.errors import ERR
from sushi_lang.semantics.visibility import (
    VisibilityTable, library_clash_origin, record_declaration,
    reject_library_clash, reject_private_perk_contract, taken_by_a_library)
from sushi_lang.semantics.ast import (
    BoundedTypeParam, Param, PerkDef, PerkMethodSignature, PerkParent, ExtendWithDef,
    FuncDef, Program)
from sushi_lang.semantics.passes.collect.unit_names import RefusedDeclarations
from sushi_lang.semantics.stdlib_registry import reject_unknown_perk
from sushi_lang.semantics.typesys import (
    Type, BuiltinType, StructType, EnumType, FunctionType, IteratorType, ReceiverType,
    ReferenceType, UnknownType)
from sushi_lang.semantics.generics.extension_targets import RefusalRecord
from sushi_lang.semantics.generics.name_mangling import method_symbol

from .dont_panic import MarkerGate, check_dont_panic
from .utils import (
    reject_misplaced_expands, reject_reference_in, reject_self_in_body, reject_try_in_body,
    reject_variadic_param)

if TYPE_CHECKING:
    from sushi_lang.semantics.generics.types import TypeParameter


@dataclass(frozen=True)
class MutedRefusal:
    """A constraint refused because a superperk is missing: the implementation that gives
    the perk itself, where it is written, the type and the missing direct superperk."""
    impl: ExtendWithDef
    unit_name: Optional[str]
    filename: Optional[str]
    target: Type
    parent: str


@dataclass
class UnmetSuperperks:
    """CE4022, one diagnostic for each (implementation, superperk), from either reporter.

    The typecheck pass reports it at the implementation. A constraint refusal that it
    causes is muted (`validate_constraint`) and kept here, and the analyzer reports it if
    the typecheck pass did not. `muted_count` is read by the backstop at the end.
    """
    reported: Set[Tuple[int, str]] = field(default_factory=set)
    muted: List[MutedRefusal] = field(default_factory=list)
    muted_count: int = 0

    def claim(self, impl: ExtendWithDef, parent: str) -> bool:
        """True the first time a pair is reported."""
        key = (id(impl), parent)
        if key in self.reported:
            return False
        self.reported.add(key)
        return True

    def mute(self, refusal: MutedRefusal) -> None:
        self.muted.append(refusal)
        self.muted_count += 1

    def take_muted(self) -> List[MutedRefusal]:
        taken, self.muted = self.muted, []
        return taken


@dataclass
class PerkTable:
    """Registry of all defined perks."""
    by_name: Dict[str, PerkDef] = field(default_factory=dict)
    order: List[str] = field(default_factory=list)
    # The unit each perk was defined in. A PerkDef is an AST node and carries no file,
    # and a duplicate is reported while ANOTHER unit is being collected (#473).
    files: Dict[str, Optional[str]] = field(default_factory=dict)
    # The name of the unit of each perk: the home of the copies of its default bodies
    # (PC18). None for a predefined perk.
    units: Dict[str, Optional[str]] = field(default_factory=dict)

    # The CE4022 faults reported and the constraint refusals muted for them.
    unmet: UnmetSuperperks = field(default_factory=UnmetSuperperks, repr=False)
    # The edges a cycle check cut (CE4021), as (perk, superperk). No walk reads them.
    _cut: Set[Tuple[str, str]] = field(default_factory=set, repr=False)
    # The contract methods that CE0101 dropped (a second declaration of one name, #1475),
    # by (perk, method). The implementation check reads them for the static marker only:
    # an implementation whose marker matches a dropped declaration is checked against
    # that one (channel and signature), and gets no CE4014 against the kept one.
    second_names: Dict[Tuple[str, str], List[PerkMethodSignature]] = field(
        default_factory=dict, repr=False)
    # The CE4015 faults of a hierarchy that the perk definition reported: a method of a
    # subperk that a superperk declares too, as (subperk, method). An implementation of
    # the subperk and one of a perk in its superperk closure tell the same fault, so they
    # add nothing, at any depth of the chain (#1493, `same_hierarchy_home`).
    hierarchy_homes: Set[Tuple[str, str]] = field(default_factory=set, repr=False)
    # Each implementation that the collect pass refused, as (`refusal_key`, perk). The
    # refusal is the one diagnostic: CE4022 and a constraint (CE4006, CE2090) do not
    # report the perk of one as missing, because the user wrote it (#1493, #1521).
    refused_impls: Set[Tuple[str, str]] = field(default_factory=set, repr=False)
    # The answer of `superperks_of` for each perk, cleared when a perk is registered.
    _closures: Dict[str, Tuple[str, ...]] = field(default_factory=dict, repr=False)

    def was_refused(self, ty: Type, perk_name: str) -> bool:
        """The collect pass refused a written implementation of `perk_name` that covers
        `ty`, and its diagnostic is the one of the fault."""
        return any((key, perk_name) in self.refused_impls for key in refusal_keys(ty))

    def register(self, perk: PerkDef) -> bool:
        """Register a perk. Returns False if duplicate."""
        if perk.name in self.by_name:
            return False
        self.by_name[perk.name] = perk
        self.order.append(perk.name)
        self._closures.clear()
        return True

    def get(self, name: str) -> Optional[PerkDef]:
        """Get a perk definition by name."""
        return self.by_name.get(name)

    def direct_superperks(self, name: str) -> Tuple['PerkParent', ...]:
        """The direct superperks of a perk that the table holds, as written."""
        return tuple(edge for _parent, edge in self._parents(name))

    def cut(self, name: str, parent: str) -> None:
        """Take one edge out of every walk: a refused superperk (CE4021, CE4024)."""
        self._cut.add((name, parent))
        self._closures.clear()

    def _parents(self, name: str) -> Iterator[Tuple[str, 'PerkParent']]:
        """The direct superperks of a perk that the table holds, and the edge of each."""
        perk = self.by_name.get(name)
        for parent in perk.parents if perk is not None else ():
            if parent.name in self.by_name and (name, parent.name) not in self._cut:
                yield parent.name, parent

    def same_hierarchy_home(self, perk: str, other: str, method: str) -> bool:
        """Is the clash of `perk` and `other` on `method` a fault that a perk definition
        already reported? One of the two declares the method again over a superperk
        (`hierarchy_homes`), and the other is in its superperk closure (#1493)."""
        return any((sub, method) in self.hierarchy_homes and sup in self.superperks_of(sub)
                   for sub, sup in ((perk, other), (other, perk)))

    def superperks_of(self, name: str) -> Tuple[str, ...]:
        """Every superperk of a perk, direct and indirect (PC15).

        The ONE walk of the parent edges. Breadth first, each perk one time (a diamond
        has its top one time), and the perk itself left out. A cycle cannot loop here:
        each perk is visited one time, and `reject_cycles` cut the closing edges.
        """
        known = self._closures.get(name)
        if known is not None:
            return known
        found: List[str] = []
        seen = {name}
        queue = [name]
        while queue:
            for parent, _edge in self._parents(queue.pop(0)):
                if parent not in seen:
                    seen.add(parent)
                    found.append(parent)
                    queue.append(parent)
        self._closures[name] = tuple(found)
        return self._closures[name]

    def closure(self, names: Sequence[str]) -> Tuple[str, ...]:
        """The perks `names` promise: each one, then its superperks, each perk one time."""
        found: List[str] = []
        for name in names:
            for perk in (name, *self.superperks_of(name)):
                if perk not in found:
                    found.append(perk)
        return tuple(found)

    def reject_cycles(self, reporter: Reporter, names: Sequence[str]) -> None:
        """CE4021 for each cycle of superperks that one of `names` starts (PC15).

        A depth-first walk, run after the definitions of a unit are collected and before
        any closure walk. The edge that closes a cycle is cut, so no later pass loops,
        and the cycle is reported one time, with a note at each edge.
        """
        done: Set[str] = set()

        def visit(name: str, path: List[Tuple[str, 'PerkParent']]) -> None:
            for parent, edge in list(self._parents(name)):
                at = next((i for i, (perk, _) in enumerate(path) if perk == parent), None)
                if parent == name or at is not None:
                    cycle = [*path[at:], (name, edge)] if at is not None else [(name, edge)]
                    self.cut(name, parent)
                    self._emit_cycle(reporter, cycle)
                elif parent not in done:
                    visit(parent, [*path, (name, edge)])
            done.add(name)

        for name in names:
            if name in self.by_name and name not in done:
                visit(name, [])

    def _emit_cycle(self, reporter: Reporter,
                    cycle: List[Tuple[str, 'PerkParent']]) -> None:
        """One CE4021: the caret at the edge that closes the cycle, a note at each edge."""
        perks = [perk for perk, _edge in cycle]
        closing_perk, closing = cycle[-1]
        diagnostic = er.emit_with(
            reporter, ERR.CE4021, closing.span or self.by_name[closing_perk].name_span,
            filename=self.files.get(closing_perk),
            cycle=" -> ".join([*perks, perks[0]]))
        for perk, edge in cycle:
            if edge.span is not None:
                diagnostic = diagnostic.note_at(
                    f"'{perk}' names the superperk '{edge.name}' here", edge.span,
                    self.files.get(perk))
        diagnostic.help("remove one superperk of the cycle").emit()


def reject_second_homes(reporter: Reporter, perks: PerkTable, params: Sequence[object],
                        base: Optional[str] = None) -> None:
    """CE4015 for a method that two constraints of one type parameter both declare.

    A name has one home on a type, and an opaque parameter has the methods of its
    constraints. The first constraint answers the body check, so the check stays total.
    Each pair is judged one time, where its later constraint is written (#1070): the
    collect pass judges the own constraints of a struct or an enum, and a template check
    judges its own. A receiver parameter of a template inherits the leading bounds of
    its target's type (R1), so a pair of two inherited bounds is the type's and is not
    judged again. `base` is the target's base: an inherited bound is noted in the file
    that declares it, or in prose when no line states it (the HashMap key rule).
    """
    for tp in params:
        if not isinstance(tp, BoundedTypeParam):
            continue
        # Each method name, the perk that is its home, and the constraint that reached it
        # first. A constraint and a superperk of another one reach one home: no clash.
        seen: Dict[str, Tuple[str, int]] = {}
        for index, perk_name in enumerate(tp.constraints or ()):
            for home in perks.closure((perk_name,)) if perks.get(perk_name) else ():
                for method in perks.by_name[home].methods:
                    first_home, at = seen.setdefault(method.name, (home, index))
                    if first_home == home or at == index or index < tp.inherited:
                        continue
                    _emit_constraint_second_home(reporter, tp, index, at, home,
                                                 method.name, first_home, base)


def _emit_constraint_second_home(reporter: Reporter, tp: BoundedTypeParam, index: int,
                                 at: int, perk_name: str, method_name: str, other: str,
                                 base: Optional[str]) -> None:
    """One CE4015 of a type parameter: the later constraint, a note at the first one.

    The note names the constraint as written; its home `other` can be a superperk of it.
    """
    first = tp.constraints[at]
    diagnostic = er.emit_with(
        reporter, ERR.CE4015, tp.constraint_span(index) or tp.loc,
        filename=tp.constraint_file(index), perk=perk_name, method=method_name,
        other=other)
    first_span = tp.constraint_span(at)
    if first_span is not None:
        diagnostic = diagnostic.note_at(f"'{first}' provides '{method_name}' here",
                                        first_span, tp.constraint_file(at))
    elif base is not None:
        from sushi_lang.semantics.generics.extension_targets import implied_bound_note
        diagnostic = diagnostic.note(implied_bound_note(base, tp.name, first))
    diagnostic.emit()


@dataclass
class GenericPerkImpl:
    """A perk implementation on a GENERIC target: `extend Box@(T) with Show`.

    A TEMPLATE, kept beside `GenericExtensionMethod` and read the same way. The
    implementation cannot be registered as it stands: the table is keyed by the
    instantiation the target names, and `Box@(T)` names none. One copy per
    instantiation of the base name is registered instead, after monomorphization.

    Every type in the methods' signatures is written in `TypeParameter`s, exactly as a
    generic extension method's is, so one substitution answers the whole signature.
    """
    base_type_name: str                    # "Box"
    type_params: Tuple[str, ...]           # ("T",) -- the names the target declares
    impl: ExtendWithDef                    # the template, signatures already converted
    unit_name: Optional[str] = None
    filename: Optional[str] = None
    # The bound the target puts on each parameter (`extend Box@(T: Eq) with Show`,
    # #1070), index-aligned with `type_params`.
    target_bounds: Tuple[BoundedTypeParam, ...] = ()


@dataclass
class GenericPerkImplTable(RefusalRecord):
    """The generic-target perk implementations, by the base name of their target.

    The refusal record holds the implementations whose target the collect pass refused,
    by the target and each method name, so a call of one adds no CE2008.
    """
    by_base: Dict[str, List[GenericPerkImpl]] = field(default_factory=dict)
    # The record of each written implementation, by the identity of its node (#1070).
    _by_impl: Dict[int, GenericPerkImpl] = field(default_factory=dict, repr=False)

    def add(self, template: GenericPerkImpl) -> None:
        self.by_base.setdefault(template.base_type_name, []).append(template)
        self._by_impl[id(template.impl)] = template

    def record_of(self, impl: ExtendWithDef) -> Optional[GenericPerkImpl]:
        """The template the collect pass filed for this written implementation, if any."""
        record = self._by_impl.get(id(impl))
        return record if record is not None and record.impl is impl else None

    def templates(self, base_type_name: str) -> List[GenericPerkImpl]:
        return self.by_base.get(base_type_name, [])

    def held(self) -> Iterator[GenericPerkImpl]:
        """Each template, by base in the order the bases were filed."""
        for templates in self.by_base.values():
            yield from templates

    def template_methods(self, template: GenericPerkImpl, *, name: Optional[str] = None,
                         static: Optional[bool] = None) -> Iterator[FuncDef]:
        """The methods of a template, in the written order; `name` keeps one name, and
        `static` keeps the static methods (True) or the instance methods (False)."""
        return (method for method in template.impl.methods
                if (name is None or method.name == name)
                and (static is None or method.is_static == static))

    def __bool__(self) -> bool:
        return bool(self.by_base)


@dataclass(frozen=True)
class HeldImpl:
    """One implementation the table holds: a written one, the header of the copy of a
    template, the block of the copy of one written method of a template (`is_cut`), or the
    block of default copies of an implementation (`is_default`, in the unit of the perk)."""
    type_name: str
    perk_name: str
    impl: ExtendWithDef
    unit_name: Optional[str]
    is_default: bool = False
    is_cut: bool = False


@dataclass(frozen=True)
class HeldMethod:
    """One method of a held implementation."""
    held: HeldImpl
    method: FuncDef


@dataclass
class _MethodIndex:
    """The held methods by (name, perk symbol) and by identity, at one count of writes."""
    writes: int
    by_symbol: Dict[Tuple[str, str], HeldMethod] = field(default_factory=dict)
    by_identity: Dict[int, HeldMethod] = field(default_factory=dict)


@dataclass
class PerkImplementationTable:
    """Tracks which types implement which perks."""
    implementations: Dict[Tuple[str, str], ExtendWithDef] = field(default_factory=dict)

    by_type: Dict[str, Set[str]] = field(default_factory=dict)

    by_perk: Dict[str, Set[str]] = field(default_factory=dict)

    # Which unit declared each implementation. Here and not on the collector, because
    # the question "may this implementation be replaced?" is asked of the table
    # (decision 11 of `docs/design/visibility.md`). A library manifest record has no
    # declaring unit, so the answer may be None.
    units: Dict[Tuple[str, str], Optional[str]] = field(default_factory=dict)
    # The file of each implementation, for the note of a call that cannot reach it (#1522).
    files: Dict[Tuple[str, str], Optional[str]] = field(default_factory=dict)

    # The default slot (#1476): for each (type, perk), the blocks of copies of the default
    # bodies that the implementation omits, and the unit of the perk that holds them. A
    # block holds the copy of one default, cut when a question first reaches it (#1516).
    # `materialize_default_methods` makes each block.
    defaults: Dict[Tuple[str, str], List[ExtendWithDef]] = field(default_factory=dict)
    default_units: Dict[Tuple[str, str], Optional[str]] = field(default_factory=dict)

    # The method slot of the copy of a template (#1524): for each (type, perk) whose
    # implementation is the header of a copy (`perk_copy_header`), the blocks of the
    # written methods that a question reached, one method each. They live in the unit of
    # the template, as the header does.
    cuts: Dict[Tuple[str, str], List[ExtendWithDef]] = field(default_factory=dict)
    # The index of `method_by_symbol` and `holder_of`, and the count of writes it was made
    # at (#1535). An overlay (`detached`) starts with none.
    _writes: int = field(default=0, init=False, repr=False, compare=False)
    _index: Optional['_MethodIndex'] = field(default=None, init=False, repr=False,
                                             compare=False)

    def register(self, impl: ExtendWithDef, type_name: str,
                 *, unit_name: Optional[str] = None,
                 filename: Optional[str] = None) -> bool:
        """Register an implementation. Returns False if duplicate."""
        key = (type_name, impl.perk_name)
        if key in self.implementations:
            return False  # Duplicate implementation

        self.implementations[key] = impl
        self.units[key] = unit_name
        self.files[key] = filename

        if type_name not in self.by_type:
            self.by_type[type_name] = set()
        self.by_type[type_name].add(impl.perk_name)

        if impl.perk_name not in self.by_perk:
            self.by_perk[impl.perk_name] = set()
        self.by_perk[impl.perk_name].add(type_name)

        self._writes += 1
        return True

    def replace(self, impl: ExtendWithDef, type_name: str,
                *, unit_name: Optional[str] = None,
                filename: Optional[str] = None) -> Optional[ExtendWithDef]:
        """Take a pair over, and hand back the implementation it displaced.

        The sanctioned override: a consumer's `extend X with P` wins over a library's
        (CLAUDE.md's method-resolution rule). The displaced body is real Sushi in a real
        unit, so the caller has to drop it from that unit's AST.
        """
        key = (type_name, impl.perk_name)
        previous = self.implementations.get(key)
        self.implementations[key] = impl
        self.units[key] = unit_name
        self.files[key] = filename
        # The default copies and the method copies of the displaced implementation go
        # with it.
        self.defaults.pop(key, None)
        self.default_units.pop(key, None)
        self.cuts.pop(key, None)
        self._writes += 1
        return previous

    def register_cut(self, block: ExtendWithDef, type_name: str) -> bool:
        """Add the block of the copy of one written method of a template to the method
        slot of its header. False when the slot holds that method already, or when the
        implementation of the pair is not the header of a copy of the same template."""
        key = (type_name, block.perk_name)
        header = self.implementations.get(key)
        if (header is None or header.copy_of is None or header.copy_of is not block.copy_of
                or any(self.has_cut(type_name, block.perk_name, method.name)
                       for method in block.methods)):
            return False
        self.cuts.setdefault(key, []).append(block)
        self._writes += 1
        return True

    def has_cut(self, type_name: str, perk_name: str, method_name: str) -> bool:
        """Does the method slot of this pair hold the copy of `method_name`?"""
        return any(method.name == method_name
                   for block in self.cuts.get((type_name, perk_name), ())
                   for method in block.methods)

    def register_defaults(self, block: ExtendWithDef, type_name: str,
                          *, unit_name: Optional[str] = None) -> bool:
        """Add a block of default copies of the implementation of `type_name` to the
        default slot. False when the slot holds a copy of a method of the block already,
        or when no implementation of the pair is held."""
        key = (type_name, block.perk_name)
        if key not in self.implementations or any(
                self.has_default(type_name, block.perk_name, method.name)
                for method in block.methods):
            return False
        self.defaults.setdefault(key, []).append(block)
        self.default_units[key] = unit_name
        self._writes += 1
        return True

    def has_default(self, type_name: str, perk_name: str, method_name: str) -> bool:
        """Does the default slot of this pair hold the copy of `method_name`?"""
        return any(method.name == method_name
                   for block in self.defaults.get((type_name, perk_name), ())
                   for method in block.methods)

    def omits_default(self, type_name: str, method_name: str) -> bool:
        """Does a held implementation of `type_name` omit a default of this name, so that
        a question for it can cut a copy (#1516)?"""
        return any(sig.name == method_name
                   for held in self.held(type_name=type_name) if not held.is_default
                   for sig in self.omitted_defaults(held.impl))

    def omitted_defaults(self, impl: ExtendWithDef) -> List[PerkMethodSignature]:
        """The methods of the perk of `impl` that have a default body and that `impl` does
        not write, in the order of the perk (#1476). A perk that the table does not know
        gives none."""
        perk = self.perks.get(impl.perk_name) if self.perks is not None else None
        if perk is None:
            return []
        written = written_names(impl)
        return [method for method in perk.methods
                if method.default is not None and method.name not in written]

    def missing_methods(self, impl: ExtendWithDef) -> List[str]:
        """The methods of the perk of `impl` with no default that `impl` does not write:
        its CE4005 (`missing_methods_of`)."""
        perk = self.perks.get(impl.perk_name) if self.perks is not None else None
        if perk is None:
            return []
        return missing_methods_of(perk, written_names(impl))

    def detached(self, **changes) -> 'PerkImplementationTable':
        """A copy with the implementations in dicts of its own and no cut-on-miss hook:
        what it registers does not reach this table (an overlay, #1474)."""
        from dataclasses import replace
        return replace(
            self, implementations=dict(self.implementations),
            by_type={name: set(perks) for name, perks in self.by_type.items()},
            by_perk={name: set(types) for name, types in self.by_perk.items()},
            units=dict(self.units), files=dict(self.files),
            defaults={key: list(blocks) for key, blocks in self.defaults.items()},
            default_units=dict(self.default_units),
            cuts={key: list(blocks) for key, blocks in self.cuts.items()},
            on_perk_miss=None, on_drop_read=None, on_answer=None, **changes)

    def owner(self, type_name: str, perk_name: str) -> Optional[str]:
        """The unit that declared this implementation, if a unit declared it."""
        return self.units.get((type_name, perk_name))

    def answering_impl(self, target_type: 'Type', method_name: str, *,
                       static: bool = False) -> Optional[HeldImpl]:
        """The implementation whose method `get_method` answers on a concrete type, with
        the unit that wrote it. A default copy answers with its implementation, not with
        the unit of the perk: the implementation gives the type the method (#1522). None
        when no held implementation of the type gives it."""
        type_name = perk_type_name(target_type)
        if type_name is None:
            return None
        found = next(self.methods_of(type_name, name=method_name, static=static), None)
        if found is None:
            return None
        key = (found.held.type_name, found.held.perk_name)
        impl = self.implementations.get(key)
        if impl is None:
            return None
        return HeldImpl(key[0], key[1], impl, self.units.get(key))

    def file_of(self, type_name: str, perk_name: str) -> Optional[str]:
        """The file of this implementation, if the table knows it."""
        return self.files.get((type_name, perk_name))

    # Cuts the copy of a template (`extend T[] with P`, `extend Box@(T) with P`) for one
    # type, on a miss (#699): an array has no instantiation set to cut it from ahead of
    # time, and an instance can come after that cut. It takes the type and the perk OR the
    # method name that was asked, and cuts only a template that gives it. The analyzer
    # installs it for the length of the analysis; with none, a miss is a miss. True when a
    # copy was registered.
    on_perk_miss: Optional[Callable[..., bool]] = field(
        default=None, repr=False, compare=False)
    # Registers the `Drop` of each instance that the type tables gained since the last read
    # of the `Drop` set (`PerkCopies.register_drops`, #1681). The analyzer installs it from
    # the per-unit loop on: before that, each instance gets its headers in a round.
    on_drop_read: Optional[Callable[[], None]] = field(
        default=None, repr=False, compare=False)
    # Told of each lookup by type while the body passes of a bundled stdlib unit record
    # (`unit_reuse.BodyRecord.perk_question`). None otherwise.
    on_question: Optional[Callable[..., None]] = field(
        default=None, repr=False, compare=False)
    # Told of each method that `get_method` answers by type, so the analyzer records the
    # call that asks for a method copy that is cut already (#1527). None otherwise.
    on_answer: Optional[Callable[['FuncDef'], None]] = field(
        default=None, repr=False, compare=False)

    # The program's perks, set by `SymbolTables`: an opaque type parameter answers the
    # methods its constraints declare (#1070), and those are read from the perk.
    perks: Optional[PerkTable] = field(default=None, repr=False, compare=False)
    # The methods answered for an opaque type parameter or an instance over one, kept
    # for one template check. Only the table of a check's overlay holds a dict here
    # (`template_scope.py`): the program table keeps nothing over an opaque type.
    promised: Optional[Dict[tuple, Optional[FuncDef]]] = field(
        default=None, repr=False, compare=False)
    # The program's generic-target templates, set by `SymbolTables`: an instance over an
    # opaque type parameter has no copy, and the template answers its methods (#1070).
    templates: Optional['GenericPerkImplTable'] = field(
        default=None, repr=False, compare=False)
    # The target-bound predicate of the tables this table belongs to, set by
    # `SymbolTables` (#1070): a template answers an opaque instance only when its target
    # bounds hold for it.
    holds_bound: Optional[Callable[..., bool]] = field(
        default=None, repr=False, compare=False)

    def implements(self, type_name: str, perk_name: str) -> bool:
        """Check if a type implements a perk."""
        return (type_name, perk_name) in self.implementations

    def implements_type(self, ty: 'Type', perk_name: str) -> bool:
        """Does this TYPE implement the perk? The copy of a template is cut on a miss.

        An opaque type parameter implements what a constraint of it promises (#1070).
        """
        from sushi_lang.semantics.generics.types import TypeParameter
        if isinstance(ty, TypeParameter):
            return ty.promises(perk_name)
        type_name = perk_type_name(ty)
        if type_name is None:
            return False
        self._asked(ty, perk=perk_name)
        if self.implements(type_name, perk_name):
            return True
        return (self._cut_on_miss(ty, perk=perk_name)
                and self.implements(type_name, perk_name))

    def _asked(self, ty: 'Type', *, perk: Optional[str] = None,
               method: Optional[str] = None, static: bool = False) -> None:
        if self.on_question is not None:
            self.on_question(self, ty, perk, method, static)

    def _cut_on_miss(self, ty: 'Type', *, perk: Optional[str] = None,
                     method: Optional[str] = None) -> bool:
        """No copy is cut for a type over an opaque type parameter: it is no type of the
        program (#1070)."""
        from sushi_lang.semantics.generics.opaque import holds_opaque
        return (self.on_perk_miss is not None and not holds_opaque(ty)
                and self.on_perk_miss(ty, perk=perk, method=method))

    def get(self, type_name: str, perk_name: str) -> Optional[ExtendWithDef]:
        """Get a specific perk implementation."""
        return self.implementations.get((type_name, perk_name))

    def held(self, *, type_name: Optional[str] = None,
             perk: Optional[str] = None) -> Iterator[HeldImpl]:
        """Each held implementation, of one type or one perk when it is given.

        With no type, in the order of registration; with a type, in the order of the
        type's perk set, which `get_method` and `providing_perk` take the first of. The
        blocks of the method copies and then of the default copies of an implementation
        come directly after it.
        """
        if type_name is None:
            keys = list(self.implementations)
        else:
            keys = [(type_name, perk_name) for perk_name in self.by_type.get(type_name, ())]
        for key in keys:
            if perk is not None and key[1] != perk:
                continue
            impl = self.implementations.get(key)
            if impl is not None:
                yield HeldImpl(key[0], key[1], impl, self.units.get(key))
            for block in self.cuts.get(key, ()):
                yield HeldImpl(key[0], key[1], block, self.units.get(key), is_cut=True)
            for block in self.defaults.get(key, ()):
                yield HeldImpl(key[0], key[1], block, self.default_units.get(key),
                               is_default=True)

    def methods_of(self, type_name: Optional[str] = None, *, name: Optional[str] = None,
                   perk: Optional[str] = None,
                   static: Optional[bool] = None) -> Iterator[HeldMethod]:
        """The methods of the held implementations, in the order of `held`. `static`
        keeps the static methods (True) or the instance methods (False)."""
        for held in self.held(type_name=type_name, perk=perk):
            for method in held.impl.methods:
                if ((name is None or method.name == name)
                        and (static is None or method.is_static == static)):
                    yield HeldMethod(held, method)

    def method_by_symbol(self, name: str, symbol: str) -> Optional[HeldMethod]:
        """The method `name` whose perk symbol is `symbol`: the first in the order of
        `methods_of`."""
        return self._methods().by_symbol.get((name, symbol))

    def holder_of(self, method: 'FuncDef') -> Optional[HeldMethod]:
        """The held method that is `method`: the first in the order of `methods_of`."""
        found = self._methods().by_identity.get(id(method))
        return found if found is not None and found.method is method else None

    def _methods(self) -> '_MethodIndex':
        """The index of the held methods, made again after a write."""
        if self._index is None or self._index.writes != self._writes:
            index = _MethodIndex(self._writes)
            for entry in self.methods_of():
                index.by_symbol.setdefault((entry.method.name, method_symbol(
                    entry.held.impl.target_type, entry.method.name, None)), entry)
                index.by_identity.setdefault(id(entry.method), entry)
            self._index = index
        return self._index

    def get_method(self, target_type: 'Type', method_name: str, *,
                   static: bool = False) -> Optional['FuncDef']:
        """Get a specific perk method for a type: an instance method, or with `static` a
        static method (#1475).

        An opaque type parameter answers the method a constraint of it declares (#1070).
        """
        from sushi_lang.semantics.generics.types import TypeParameter
        if isinstance(target_type, TypeParameter):
            return self._promised_method(target_type, method_name, static)
        type_name = perk_type_name(target_type)
        if type_name is None:
            return None
        self._asked(target_type, method=method_name, static=static)
        found = self._method(type_name, method_name, static)
        if found is None and self._cut_on_miss(target_type, method=method_name):
            found = self._method(type_name, method_name, static)
        if found is None:
            found = self._template_method(target_type, method_name, static)
        elif self.on_answer is not None:
            self.on_answer(found)
        return found

    def providing_perk(self, target_type: 'Type', method_name: str, *,
                       static: bool = False) -> Optional[str]:
        """The perk that gives this type `method_name`, or None.

        The sources of `get_method`, in its order: a constraint of an opaque type
        parameter, an implementation of the type, and a generic-target template. A name
        has one home on a type (CE4015), so the first perk that gives it is the one perk.
        """
        from sushi_lang.semantics.generics.types import TypeParameter
        if isinstance(target_type, TypeParameter):
            perks = self.promising_perks(target_type, method_name, static=static)
            return perks[0] if perks else None
        type_name = perk_type_name(target_type)
        if type_name is None:
            return None
        self._asked(target_type, method=method_name, static=static)
        found = next(self.methods_of(type_name, name=method_name, static=static), None)
        if found is not None:
            return found.held.perk_name
        from sushi_lang.semantics.generics.perk_copies import template_base
        base, _args = template_base(target_type)
        if self.templates is not None and base is not None:
            for template in self.templates.templates(base):
                if self.template_gives(template, method_name, static=static):
                    return template.impl.perk_name
        return None

    def template_gives(self, template: GenericPerkImpl, method_name: str, *,
                       static: Optional[bool] = None) -> bool:
        """Does the template give its instances `method_name`: a method it writes, or a
        default of its perk that it omits (#1476)?"""
        if self.templates is not None and next(self.templates.template_methods(
                template, name=method_name, static=static), None) is not None:
            return True
        return self._template_default(template, method_name, static) is not None

    def _template_default(self, template: GenericPerkImpl, method_name: str,
                          static: Optional[bool]) -> Optional[PerkMethodSignature]:
        """The default of the perk of `template` that it omits, of this name and marker."""
        return next((sig for sig in self.omitted_defaults(template.impl)
                     if sig.name == method_name
                     and (static is None or sig.is_static == static)), None)

    def _template_method(self, target_type: 'Type', method_name: str,
                         static: bool = False) -> Optional[FuncDef]:
        """The method a generic-target template gives an instance over an opaque parameter.

        `extend Box@(T) with Show` gives every `Box@(...)` its `show()`, and in a template
        check `Box@(T)` names no copy (#1070). The template's header answers, with the
        instance's arguments put through it; the body is empty, because the check reads
        the signature alone.
        """
        from sushi_lang.semantics.ast import Block
        from sushi_lang.semantics.generics.extensions import substitute_header
        from sushi_lang.semantics.generics.opaque import holds_opaque
        from sushi_lang.semantics.generics.constraints import target_bounds_hold
        from sushi_lang.semantics.generics.perk_copies import template_base
        # An array target (`extend@(T) T[] with P`) is keyed by the element base key, and
        # its one argument is the element (#1475: `Self.x()` in such a body).
        base, args = template_base(target_type)
        templates = self.templates
        holds = self.holds_bound
        if (templates is None or holds is None or base is None
                or not holds_opaque(target_type)):
            return None

        def build() -> Optional[FuncDef]:
            for template in templates.templates(base):
                if (len(template.type_params) != len(args)
                        or not target_bounds_hold(template.target_bounds, args, holds)):
                    continue
                method = next(templates.template_methods(template, name=method_name,
                                                         static=static), None)
                if method is not None:
                    return substitute_header(
                        method, dict(zip(template.type_params, args, strict=True)),
                        Block(loc=method.loc, statements=[]))
                # A default of the perk that the template omits (#1476): its contract,
                # with the instance in the place of `Self`.
                default = self._template_default(template, method_name, static)
                if default is not None:
                    return _as_implementation(default, target_type)
            return None

        return self._remembered((target_type, (), method_name, static), build)

    def _remembered(self, key: tuple, build: Callable[[], Optional[FuncDef]]
                    ) -> Optional[FuncDef]:
        """`build()`, kept in the check's own `promised` table when there is one."""
        if self.promised is None:
            return build()
        if key not in self.promised:
            self.promised[key] = build()
        return self.promised[key]

    def promising_perks(self, param: 'Type', method_name: str, *,
                        static: bool = False) -> List[str]:
        """The perks that an opaque parameter promises and that declare `method_name`,
        an instance method or with `static` a static method.

        The closure of the constraints, in order (PC15): each answer is the HOME of the
        method, the perk that declares it, a superperk of a constraint included.
        """
        from sushi_lang.semantics.generics.types import TypeParameter
        if not isinstance(param, TypeParameter) or self.perks is None:
            return []
        return [perk_name for perk_name in self.perks.closure(param.constraints)
                if self._declared(perk_name, method_name, static) is not None]

    def _declared(self, perk_name: str, method_name: str,
                  static: bool = False) -> Optional[PerkMethodSignature]:
        """The method of this name and this marker that the contract of the perk declares."""
        perk = self.perks.get(perk_name) if self.perks is not None else None
        if perk is None:
            return None
        return next((m for m in perk.methods
                     if m.name == method_name and m.is_static == static), None)

    def _promised_method(self, param: "TypeParameter", method_name: str,
                         static: bool = False) -> Optional[FuncDef]:
        """The method of the first constraint that declares it, as an implementation.

        The contract's signature, with the implementing type (`ReceiverType`) read as the
        parameter itself, so `Clone.clone()` answers `T`. The body is empty: a template
        check reads the signature alone. A second constraint that declares the name too
        is the template's CE4015, and the first one answers here.
        """
        def build() -> Optional[FuncDef]:
            perks = self.promising_perks(param, method_name, static=static)
            sig = self._declared(perks[0], method_name, static) if perks else None
            return _as_implementation(sig, param) if sig is not None else None

        return self._remembered((param, param.constraints, method_name, static), build)

    def _method(self, type_name: str, method_name: str,
                static: bool = False) -> Optional['FuncDef']:
        found = next(self.methods_of(type_name, name=method_name, static=static), None)
        return found.method if found is not None else None


def written_names(impl: ExtendWithDef) -> Set[str]:
    """The names of the methods that `impl` writes. A block of the copy of a template
    holds only the methods that a question reached (#1524): the template writes the
    others."""
    source = impl.copy_of if impl.copy_of is not None else impl
    return {method.name for method in source.methods}


def missing_methods_of(perk: PerkDef, written: Set[str]) -> List[str]:
    """The methods of `perk` that an implementation that writes `written` misses, in the
    order of the perk: each method with no default body that it does not write (#1476)."""
    return [method.name for method in perk.methods
            if method.default is None and method.name not in written]


def _as_implementation(sig: PerkMethodSignature, param: Type) -> FuncDef:
    """A contract method as the implementation an opaque parameter promises (#1070).

    `Self` is the parameter, at every depth: the parameters, the return and the channel.
    The substitution is pure, as the header of a template copy is (`substitute_header`):
    a generic instance in the answer stays a written reference, and the reader resolves
    it.
    """
    from dataclasses import replace
    from sushi_lang.semantics.ast import Block
    from sushi_lang.semantics.receiver import substitute_receiver

    def receiver_is(ty: Optional[Type]) -> Optional[Type]:
        return substitute_receiver(ty, param)

    return FuncDef(
        loc=sig.loc, name=sig.name,
        params=[replace(p, ty=receiver_is(p.ty)) for p in sig.params],
        ret=receiver_is(sig.ret), body=Block(loc=sig.loc, statements=[]),
        err_type=receiver_is(sig.err_type), err_span=sig.err_span, name_span=sig.name_span,
        ret_span=sig.ret_span, self_mode=sig.self_mode,
        self_mode_span=sig.self_mode_span, static_span=sig.static_span)


def _drop_second_names(reporter: Reporter, perk_name: str, methods: list,
                       filename: Optional[str]) -> list:
    """CE0101 for a second method of one name in one perk or one implementation, static or
    instance: a name has one home (#1475). The note is at the first one. The answer keeps
    the first method of each name, so no later pass reads two."""
    first: Dict[str, Any] = {}
    kept = []
    for method in methods:
        earlier = first.get(method.name)
        if earlier is None:
            first[method.name] = method
            kept.append(method)
            continue
        diagnostic = er.emit_with(reporter, ERR.CE0101, method.name_span or method.loc,
                                  name=f"{perk_name}.{method.name}")
        earlier_span = earlier.name_span or earlier.loc
        if earlier_span is not None:
            diagnostic = diagnostic.note_at(f"'{method.name}' is first declared here",
                                            earlier_span, filename)
        diagnostic.help("a method name has one home in a perk, static or instance: "
                        "rename one of the two").emit()
    return kept


def _reject_static_receiver(reporter: Reporter, method) -> None:
    """CE0134: a static perk method, in a contract or an implementation, declares a
    receiver mode (#1475)."""
    if method.self_mode is None:
        return
    er.emit_with(reporter, ERR.CE0134, method.self_mode_span or method.name_span,
                 name=method.name) \
        .help("a static is called on the type name; drop the receiver, or drop the "
              "`static` marker to get an instance method").emit()


def refusal_key(impl: ExtendWithDef, type_name: Optional[str]) -> Optional[str]:
    """The key of the refusal record for a refused implementation (#1492).

    A template (`extend@(T) Box@(T) with P`) is keyed by its base, so that a call on
    every instance stays silent; an array template (`extend@(T) T[] with P`) by the
    element base key (#1501). A concrete target is keyed by the instance it names, so
    that a refusal for `Box@(i32)` does not mute a call on `Box@(f64)`.
    """
    from sushi_lang.semantics.generics.extension_targets import element_base_key
    from sushi_lang.semantics.generics.types import GenericTypeRef
    if any(impl.target_params):
        if isinstance(impl.target_type, GenericTypeRef):
            return impl.target_type.base_name
        return element_base_key(impl.target_type) or type_name
    return type_name


def refusal_keys(receiver_type) -> set:
    """The keys that a refusal of the collect pass for this type can have: the instance
    name (#1492), the generic base, and the element base key of an array or an
    iterator (#1442). `declaration_was_refused`, the CE4022 check and the constraint
    check read them."""
    from sushi_lang.semantics.generics.extension_targets import element_base_key
    from sushi_lang.semantics.generics.type_display import display_type
    from sushi_lang.semantics.type_predicates import generic_base_of
    return {perk_type_name(receiver_type),
            generic_base_of(receiver_type) or display_type(receiver_type),
            element_base_key(receiver_type)} - {None}


def perk_type_name(ty: Optional[Type]) -> Optional[str]:
    """Extract a string name from a Type for use in perk implementation tables."""
    if ty is None:
        return None

    if isinstance(ty, BuiltinType):
        return str(ty)

    if isinstance(ty, StructType):
        return ty.name

    if isinstance(ty, EnumType):
        return ty.name

    # A generic target is keyed by the instantiation it names, so it must mangle the way the
    # type table does. This built the name itself and joined on ',' where the interned name
    # joins on ', ': `extend Pair@(i32, string) with P` registered under `Pair<i32,string>`
    # while the receiver resolved to `Pair<i32, string>`, so every call was CE2008 -- the
    # single-argument case worked, which is what hid it. One authority for the name (#393).
    from sushi_lang.semantics.generics.extension_targets import instantiation_key
    from sushi_lang.semantics.generics.types import GenericTypeRef
    if isinstance(ty, GenericTypeRef):
        return instantiation_key(ty.base_name, tuple(ty.type_args))

    # Every other written target -- a struct or enum name the collect pass has not
    # resolved yet, an array, a function type, `ptr`. `str` and not `display_type`: this
    # answer is a table KEY and has to be the INTERNAL identity name, the same `<...>`
    # the three arms above answer. `extend List@(i32)[] with P` is the case that shows
    # it -- the display form keys it `List@(i32)[]` while the receiver resolves to
    # `List<i32>[]`, which is #393 again.
    return str(ty)


def _is_built_in(ty: Optional[Type]) -> bool:
    """A type no unit declares: a primitive, an array, a built-in generic, a predefined enum."""
    from sushi_lang.semantics.generics.cloning import CONTAINER_BASES
    from sushi_lang.semantics.generics.types import GenericTypeRef
    from sushi_lang.semantics.predefined_types import PREDEFINED_ENUMS
    from sushi_lang.semantics.typesys import ArrayType, DynamicArrayType, UnknownType
    if isinstance(ty, (BuiltinType, ArrayType, DynamicArrayType)):
        return True
    if isinstance(ty, GenericTypeRef):
        name = ty.base_name
    elif isinstance(ty, (UnknownType, StructType, EnumType)):
        name = ty.name
    else:
        return False
    return (name in CONTAINER_BASES or name in ("Maybe", "Result")
            or any(enum.name == name for enum in PREDEFINED_ENUMS))


@dataclass(frozen=True)
class _Written:
    """One implementation as written: the node, its file and its unit."""
    impl: ExtendWithDef
    filename: Optional[str]
    unit_name: Optional[str]


@dataclass(frozen=True)
class _Filed:
    """How the collect pass filed one perk implementation (`_file_perk_impl`).

    `leaves`: the implementation leaves `perk_impls` (a template, or one refused whole).
    `refused`: a rule refused it, so its methods are recorded under `key`, or under
    `refusal_key` when `key` is None (#1501).
    """
    leaves: bool = False
    refused: bool = False
    key: Optional[str] = None


_KEPT = _Filed()
_TEMPLATE = _Filed(leaves=True)
_REFUSED = _Filed(refused=True)
_REFUSED_WHOLE = _Filed(leaves=True, refused=True)


def covering_base(ty: Optional[Type]) -> Optional[str]:
    """The base a template of this target covers: a generic name, or every array."""
    from sushi_lang.semantics.generics.extension_targets import ARRAY_BASE_KEY
    from sushi_lang.semantics.generics.types import GenericTypeRef
    from sushi_lang.semantics.typesys import DynamicArrayType
    if isinstance(ty, GenericTypeRef):
        return ty.base_name
    if isinstance(ty, DynamicArrayType):
        return ARRAY_BASE_KEY
    return None


class PerkCollector:
    """Collector for perk definitions and implementations."""

    def __init__(
        self,
        reporter: Reporter,
        perks: PerkTable,
        perk_impls: PerkImplementationTable,
        is_declared_type: Callable[[str], bool],
        generic_perk_impls: Optional[GenericPerkImplTable] = None,
    ) -> None:
        """Initialize perk collector."""
        self.r = reporter
        # Which bare names are declared types, for reading a generic target's arguments:
        # `Box@(T)` and `Box@(Point)` are spelled identically and mean opposite things.
        self.is_declared_type = is_declared_type
        # The unit being collected. This pass shares one reporter across every
        # unit, so a record it stores has to remember its own file (#473).
        self.current_unit_file: Optional[str] = None
        self.perks = perks
        self.perk_impls = perk_impls
        # The generic-target templates. One copy per instantiation is registered in
        # `perk_impls` after monomorphization; nothing here can be keyed by a target
        # that names a type parameter.
        self.generic_perk_impls = (generic_perk_impls if generic_perk_impls is not None
                                   else GenericPerkImplTable())
        # Which unit is being collected, which units came from a source library, and
        # which unit registered each impl. Together they let a consumer impl replace a
        # library one silently (docs/design/libraries.md section 7).
        self.current_unit_name: Optional[str] = None
        self.refused = RefusedDeclarations()
        self.library_units: Set[str] = set()
        # Library impls a consumer replaced. Their bodies are real Sushi code in a real
        # unit, so unless they are dropped from that unit's AST the backend emits both
        # and the method symbol is defined twice.
        self.shadowed_impls: List[ExtendWithDef] = []
        # The implementation methods that hold a misplaced `expand` (#1070): the
        # analysis stops after the collect pass.
        self.refused_pack_bodies: List[str] = []
        # What the current unit may do with `dont_panic`, and the methods whose marker
        # is a use of the flag (D13). With no gate, nothing judges the marker.
        self.marker_gate: Optional[MarkerGate] = None
        self.marked: List[str] = []
        # Who declared what, for the perk-contract rule (CE4011).
        self.visibility: Optional[VisibilityTable] = None
        # The first template and the first concrete implementation of each perk on
        # each base, with the file and the unit that wrote it: the overlap rule.
        self._templates: Dict[Tuple[str, str], _Written] = {}
        self._concretes: Dict[Tuple[str, str], _Written] = {}

    def collect_definitions(self, root: Program) -> None:
        """Collect all perk definitions from program AST, then judge their superperks.

        A superperk is in this unit or in a unit it imports, and the compilation order
        collects an import first, so each edge of the unit is known here. The cycle check
        runs before any closure walk (CE4021).
        """
        perks = root.perks
        if not isinstance(perks, list):
            return
        for perk in perks:
            if isinstance(perk, PerkDef) and self.refused.admits(perk):
                self._collect_perk_def(perk)
        own = [perk for perk in perks
               if isinstance(perk, PerkDef) and self.perks.get(perk.name) is perk]
        self.perks.reject_cycles(self.r, [perk.name for perk in own])
        for perk in own:
            self._reject_drop_superperk(perk)
        for perk in own:
            self._reject_hierarchy_homes(perk)

    def _reject_drop_superperk(self, perk: PerkDef) -> None:
        """CE4024 (PC17): `Drop` is not a superperk. The edge is cut."""
        for edge in self.perks.direct_superperks(perk.name):
            if edge.name == self.DROP_PERK:
                er.emit_with(self.r, ERR.CE4024, edge.span or perk.name_span,
                             perk=perk.name) \
                    .help("implement 'Drop' on the resource type itself").emit()
                self.perks.cut(perk.name, edge.name)

    def _reject_hierarchy_homes(self, perk: PerkDef) -> None:
        """CE4015 at a perk definition (PC13): each method has one home in its closure.

        Two superperks whose closures declare one name give it two homes: the caret is at
        the later superperk. A clash inside the closure of ONE superperk is that perk's
        own, and it is reported where that perk is written. A diamond reaches one perk
        two times, and one perk is one home. Then a method of the perk itself that a
        superperk declares too is a second home.
        """
        homes: Dict[str, Tuple[str, int]] = {}
        reported: Set[str] = set()
        for index, edge in enumerate(self.perks.direct_superperks(perk.name)):
            for home in (edge.name, *self.perks.superperks_of(edge.name)):
                for method in self._declared_methods(home):
                    first = homes.setdefault(method.name, (home, index))
                    if first[0] == home or first[1] == index or method.name in reported:
                        continue
                    reported.add(method.name)
                    self._emit_second_home(edge.span or perk.name_span, home,
                                           method.name, first[0])
        for method in perk.methods or ():
            first = homes.get(method.name)
            if first is not None and method.name not in reported:
                reported.add(method.name)
                self.perks.hierarchy_homes.add((perk.name, method.name))
                self._emit_second_home(method.name_span or method.loc, perk.name,
                                       method.name, first[0])

    def _declared_methods(self, name: str) -> List[PerkMethodSignature]:
        perk = self.perks.get(name)
        return list(perk.methods or ()) if perk is not None else []

    def _emit_second_home(self, span: Optional[Span], perk: str, method: str,
                          other: str) -> None:
        """One CE4015 of a hierarchy, with a note at the method of the first home."""
        diagnostic = er.emit_with(self.r, ERR.CE4015, span,
                                  perk=perk, method=method, other=other)
        first = next((m for m in self._declared_methods(other) if m.name == method), None)
        first_span = first.name_span if first is not None else None
        if first_span is not None:
            diagnostic = diagnostic.note_at(f"'{other}' provides '{method}' here",
                                            first_span, self.perks.files.get(other))
        diagnostic.help("a method has one home: declare it in one perk of the "
                        "hierarchy").emit()

    def collect_implementations(self, root: Program) -> None:
        """Collect all perk implementations from program AST.

        A GENERIC target is re-filed out of `perk_impls` and into
        `generic_perk_impls`, for the same reason a generic extension is: every later
        walk over `perk_impls` -- the typecheck pass, the backend's declaration and
        definition loops, the fingerprint -- assumes a concrete `self`.

        A REFUSED implementation leaves both lists. A method that declares its own type
        parameters can match no contract, so every later reader would tell the same
        fault again in its own words -- which is what the CE4004 and CE2001 beside the
        real answer were (#704).
        """
        perk_impls = root.perk_impls
        if isinstance(perk_impls, list):
            moved, refused = [], []
            for impl in perk_impls:
                if not isinstance(impl, ExtendWithDef):
                    continue
                if (self._reject_type_params_in_impl(impl)
                        or self._reject_function_target(impl, impl.target_type)
                        or self._reject_iterator_target(impl)
                        or self._reject_clone_impl(impl)):
                    refused.append(impl)
                elif self._file_perk_impl(impl):
                    moved.append(impl)
            if moved or refused:
                dropped = {id(i) for i in (*moved, *refused)}
                root.perk_impls[:] = [i for i in perk_impls
                                      if id(i) not in dropped]
                root.generic_perk_impls.extend(moved)

    # `Drop`'s contract is fixed, and both halves of it are checked: the RECEIVER must be
    # `poke self`, because a destructor writes, and the return must be blank, because a
    # destructor has nowhere to put a Result (CE4012).
    DROP_PERK = "Drop"
    # `Hashable` is the contract of the derived `hash()`: every type the derive pass can
    # hash satisfies it with no implementation, and `extend T with Hashable` is the one
    # override of the derived hash (#696). The constraint check reads this name.
    HASHABLE_PERK = "Hashable"
    # The three contracts the operators, the interpolation hole and `println` read. The
    # compiler derives each for a struct and an enum, and an implementation is the
    # override. `Eq` and `Ord` compare with a second value of the implementing type, so
    # their contracts name it with the `ReceiverType` placeholder.
    EQ_PERK = "Eq"
    ORD_PERK = "Ord"
    DISPLAY_PERK = "Display"
    # `Clone` is structural only: a type satisfies it when it holds no resource, and the
    # built-in `.clone()` is the contract. No implementation is accepted (CE4017).
    CLONE_PERK = "Clone"

    def _predefined_perks(self) -> List[PerkDef]:
        """The perks that ship with the compiler, public and importless."""
        return [
            PerkDef(
                loc=None,
                name=self.DROP_PERK,
                methods=[PerkMethodSignature(
                    name="drop", params=[], ret=BuiltinType.BLANK, self_mode="poke")],
                is_public=True,
            ),
            PerkDef(
                loc=None,
                name=self.HASHABLE_PERK,
                methods=[PerkMethodSignature(name="hash", params=[], ret=BuiltinType.U64)],
                is_public=True,
            ),
            PerkDef(
                loc=None,
                name=self.EQ_PERK,
                methods=[PerkMethodSignature(
                    name="eq", params=[Param(name="other", ty=ReceiverType())],
                    ret=BuiltinType.BOOL)],
                is_public=True,
            ),
            PerkDef(
                loc=None,
                name=self.ORD_PERK,
                methods=[PerkMethodSignature(
                    name="compare", params=[Param(name="other", ty=ReceiverType())],
                    ret=BuiltinType.I32)],
                is_public=True,
                parents=(PerkParent(self.EQ_PERK),),
            ),
            PerkDef(
                loc=None,
                name=self.DISPLAY_PERK,
                methods=[PerkMethodSignature(name="to_str", params=[],
                                             ret=BuiltinType.STRING)],
                is_public=True,
            ),
            PerkDef(
                loc=None,
                name=self.CLONE_PERK,
                methods=[PerkMethodSignature(name="clone", params=[],
                                             ret=ReceiverType())],
                is_public=True,
            ),
        ]

    def register_predefined_perks(self) -> None:
        """Register the perks that ship with the compiler.

        `Drop` declares a resource (HANDLES.md ruling R2): a type that implements it owns
        something RAII must release, whatever its fields say. `Hashable` names the
        derived hash (#696): a type satisfies it when the derive pass can hash it, and
        an implementation is the override. `Eq`, `Ord` and `Display` follow the
        `Hashable` rule for equality, order and the string form. All of them stand
        beside the synthesized enums, so they need no import -- `owns_resource` and a
        constraint ask every program the question, so the answer has to exist in every
        program.
        """
        for perk in self._predefined_perks():
            if self.perks.get(perk.name) is not None:
                continue
            self.perks.register(perk)
            self.perks.files[perk.name] = None

    def _collect_perk_def(self, perk: PerkDef) -> None:
        """Collect perk definition and register in perk table."""
        name = perk.name
        if not isinstance(name, str):
            return
        record_declaration(self.visibility, "perk", perk,
                           unit_name=self.current_unit_name,
                           filename=self.current_unit_file)

        # The definition sweep collected this same declaration already, and the unit it
        # belongs to is being collected now. One node twice is not two perks, so the
        # duplicate rule below must not read it as one (#487).
        if self.perks.get(name) is perk:
            return

        name_span: Optional[Span] = perk.name_span or perk.loc

        # Perks cannot be generic (CE4010). The grammar parses `perk Name<T>:`
        # and the AST builder stores the params, but nothing consumes them - so
        # before this check a generic perk was silently accepted and inert.
        if perk.type_params:
            er.emit(self.r, ERR.CE4010, name_span, name=name)
            return

        # Variadic parameters are not allowed in perk methods (CE0115).
        # The pack half is unreachable today, but the guard must match its
        # documented contract and stay correct by construction (#246).
        for method in perk.methods or []:
            reject_variadic_param(self.r, method.params, name_span, "a perk method")
            if method.is_static:
                _reject_static_receiver(self.r, method)
        if perk.methods:
            kept = _drop_second_names(self.r, name, perk.methods, self.current_unit_file)
            for method in perk.methods:
                if method not in kept:
                    self.perks.second_names.setdefault((name, method.name), []).append(method)
            perk.methods[:] = kept
        self._check_default_bodies(perk)

        # A perk method that promises to RETURN a borrow is the same unsound shape as a
        # plain function returning one (CE2417, #314): the implementation would hand out a
        # view of its own frame. Perk method PARAMETERS stay legal -- that is the one
        # supported reference position.
        for method in perk.methods or []:
            reject_reference_in(self.r, method.ret,
                                method.ret_span
                                or method.name_span or name_span,
                                ERR.CE2417)

        if self.perks.register(perk):
            self.perks.files[name] = self.current_unit_file
            self.perks.units[name] = self.current_unit_name
        else:
            if self._reject_library_clash(name, name_span):
                return
            prev = self.perks.get(name)
            prev_span = prev.name_span if prev else None
            diag = er.emit_with(self.r, ERR.CE4001, name_span, name=name)
            if prev_span is not None:
                diag.note_at("first defined here", prev_span, self.perks.files.get(name))
            diag.emit()
            return

    def _check_default_bodies(self, perk: PerkDef) -> None:
        """The rules of a default body that read no type (#1476), as for a method of an
        implementation: the marker gate, CE0131 for a `??` in a bare default, a misplaced
        `expand`, and CE0134 for `self` in a static default."""
        from sushi_lang.semantics.channel import has_channel
        for method in perk.methods:
            default = method.default
            if default is None:
                continue
            check_dont_panic(self, default)
            if not has_channel(default):
                reject_try_in_body(self.r, default.body, "a perk method")
            if reject_misplaced_expands(self.r, default.body, frozenset(),
                                        default.name_span or perk.loc):
                self.refused_pack_bodies.append(default.name)
            if default.is_static:
                reject_self_in_body(self.r, default.body, default.name)

    def _reject_library_clash(self, name: str, name_span: Optional[Span]) -> bool:
        """CE3011 when a library already took this name PRIVATELY (#705).

        The perk follows the type's rule, because the substance already matches one: the
        table is flat and one perk name is one perk per program. CE4001's note pointed
        into a file the visibility rules say the consumer cannot see, and the user's two
        options -- rename, or ask the library to export the perk -- are the ones CE3011
        leads to. A PUBLIC library perk keeps CE4001: the consumer can read both
        declarations, which is the case that code was written for.
        """
        clash = library_clash_origin(
            self.visibility, "perk", name,
            current_unit=self.current_unit_name, library_units=self.library_units)
        if clash is None or clash.is_public:
            return False
        reject_library_clash(self.r, clash, name_span, kind="perk", name=name,
                             filename=self.current_unit_file)
        return True

    def _reject_type_params_in_impl(self, impl: ExtendWithDef) -> bool:
        """CE4010: an implementation method declares no type parameters of its own.

        A perk cannot be generic, and a CONTRACT method has no `@(...)` slot in the
        grammar at all, so an implementation has no contract to match with one. The
        list was read by nothing: `@(U)` compiled and did nothing when the rest of the
        signature matched, and named an unknown type `U` when it did not (#704).

        The methods ride `impl_method`, which admits the list here for the reason it
        admits `public`: so this diagnostic can point at it.
        """
        perk_name = impl.perk_name if isinstance(impl.perk_name, str) else "?"
        refused = False
        for method in impl.methods or []:
            params = method.type_params or ()
            if not params:
                continue
            span = params[0].loc or method.name_span or method.loc
            er.emit_with(self.r, ERR.CE4010, span, name=perk_name) \
                .help("a perk contract declares no type parameters, so neither does "
                      "its implementation; a generic method is a plain extension "
                      "method ('extend T name@(U)(...)')").emit()
            refused = True
        if refused:
            self._refuse_by_target(impl)
        return refused

    def _reject_bad_drop_target(self, impl: ExtendWithDef, target_type: Optional[Type],
                                type_name: str, span: Optional[Span]) -> bool:
        """The one target `Drop` refuses: a FOREIGN one. True when it was reported.

        CE4012 is ruling R2b: only the unit that declares a type may say what releasing
        it means. A type with no declaration record yet is THIS unit's own -- the record
        is written after the collectors run -- or is synthesized, and both are allowed.

        A GENERIC target reads its BASE name. `type_name` is the key the implementation
        registers under, and for a generic target that key carries the type arguments
        (`Crate<T>`, `Box<i32>`), which matches no declaration record -- so the rule
        would go silent on exactly the shape a generic `Drop` needs.
        """
        from sushi_lang.semantics.generics.types import GenericTypeRef
        if self.visibility is None:
            return False
        declared_name = (target_type.base_name
                         if isinstance(target_type, GenericTypeRef) else type_name)
        for kind in ("struct", "enum"):
            origin = self.visibility.origin(kind, declared_name)
            if origin is None or origin.unit_name is None:
                continue
            if origin.unit_name != self.current_unit_name:
                diag = er.emit_with(self.r, ERR.CE4012, span,
                                    type=declared_name, owner=origin.unit_name)
                if origin.name_span is not None:
                    diag.note_at(f"'{declared_name}' is declared here",
                                 origin.name_span, origin.filename)
                diag.emit()
                return True
        return False

    def _reject_second_home(self, impl: ExtendWithDef, type_name: str) -> bool:
        """CE4015: a method name that another perk already gives this type.

        A name has one home. Two perks that each provide `compare` on one type leave a
        call of it naming neither, and both bodies would take one symbol.
        """
        held = sorted(self.perk_impls.held(type_name=type_name), key=lambda h: h.perk_name)
        return self._reject_shared_name(impl, [_Written(h.impl, None, None) for h in held])

    def _reject_second_home_on_base(self, impl: ExtendWithDef, base: str, *,
                                    template: bool) -> bool:
        """CE4015 where a template takes part: the template and every type it covers.

        A perk's method names are its contract's, so one implementation of each other
        perk on the base is enough to read. A template meets the templates and the
        concrete implementations of its base; a concrete one meets the templates.
        """
        others = [_Written(t.impl, t.filename, t.unit_name)
                  for t in self.generic_perk_impls.templates(base)]
        if template:
            others += [w for (b, _perk), w in sorted(self._concretes.items())
                       if b == base]
        return self._reject_shared_name(impl, others)

    def _reject_shared_name(self, impl: ExtendWithDef, others: List[_Written]) -> bool:
        """One CE4015 for the first method name another perk's implementation gives.

        Each side gives ALL the methods of its perk: the written ones, and the defaults
        that it omits (#1476). An omitted default has its caret at the perk name of the
        implementation, and its note at the default in the perk.

        A clash that the perk definition already reported (a subperk that declares a
        method of its superperk, `hierarchy_homes`) refuses the implementation with no
        second CE4015 (#1493). A different clash is still reported. The caller records
        the refusal (`_refuse_by_target`).
        """
        reported_before = False
        given: List[Tuple[str, Optional[Span]]] = [
            (m.name, m.name_span or m.loc) for m in impl.methods or []]
        given += [(sig.name, impl.perk_name_span or impl.loc)
                  for sig in self.perk_impls.omitted_defaults(impl)]
        for other in others:
            other_perk = other.impl.perk_name
            if other_perk == impl.perk_name:
                continue
            taken: Dict[str, Tuple[Any, Optional[str]]] = {
                m.name: (m, other.filename) for m in other.impl.methods}
            perk_file = self.perks.files.get(other_perk)
            taken.update((sig.name, (sig, perk_file))
                         for sig in self.perk_impls.omitted_defaults(other.impl))
            for name, span in given:
                previous = taken.get(name)
                if previous is None:
                    continue
                if self.perks.same_hierarchy_home(impl.perk_name, other_perk, name):
                    reported_before = True
                    continue
                diag = er.emit_with(self.r, ERR.CE4015, span,
                                    method=name, perk=impl.perk_name, other=other_perk)
                prev_span = previous[0].name_span or previous[0].loc
                if prev_span is not None:
                    diag.note_at(f"perk '{other_perk}' provides '{name}' here",
                                 prev_span, previous[1])
                diag.emit()
                return True
        return reported_before

    def _reject_clone_impl(self, impl: ExtendWithDef) -> bool:
        """CE4017: `Clone` is structural, and the compiler decides it.

        The caller drops the implementation from both lists, and its methods are
        recorded, so the contract check does not judge them again.
        """
        if impl.perk_name != self.CLONE_PERK:
            return False
        from sushi_lang.semantics.generics.type_display import display_type
        target_type = impl.target_type
        er.emit(self.r, ERR.CE4017, impl.perk_name_span or impl.loc,
                type=display_type(target_type))
        self._refuse_by_target(impl)
        return True

    def _refuse_by_target(self, impl: ExtendWithDef, key: Optional[str] = None) -> None:
        """Record the methods of a refused implementation under `key`, or under the
        key of its written target (`refusal_key`). A reference target (CE2420) is keyed
        by its referent, the type of the receiver that a call has (`refusal_keys`)."""
        if key is None:
            target = impl.target_type
            if isinstance(target, ReferenceType):
                target = target.referenced_type
            key = refusal_key(impl, perk_type_name(target))
        if key is not None:
            self._refuse_methods(key, impl)

    def _refuse_methods(self, key: str, impl: ExtendWithDef) -> None:
        """Record a refused implementation, so its calls stay silent: the methods it
        writes, and the defaults of its perk that it omits (#1501). The pair (key, perk)
        keeps a constraint and CE4022 silent (#1521).

        `key` is a base name or an instance name (`refusal_key`)."""
        if isinstance(impl.perk_name, str):
            self.perks.refused_impls.add((key, impl.perk_name))
        for method in impl.methods or []:
            self.generic_perk_impls.refuse(key, method.name)
        for sig in self.perk_impls.omitted_defaults(impl):
            self.generic_perk_impls.refuse(key, sig.name)

    def _reject_function_target(self, impl: ExtendWithDef,
                                target_type: Optional[Type]) -> bool:
        """CE2110: a function type or a tuple type is not a perk-implementation target.

        The extension path's rule (#771, #864, and ruling 5 of tuples). The caller drops
        the implementation from both lists, and its methods are recorded, so the one
        diagnostic is this.
        """
        from sushi_lang.semantics.generics.tuples import is_tuple_type
        if isinstance(target_type, FunctionType):
            kind = "function type"
        elif is_tuple_type(target_type):
            kind = "tuple type"
        else:
            return False
        from sushi_lang.semantics.generics.type_display import display_type
        target = display_type(target_type)
        er.emit(self.r, ERR.CE2110, impl.target_type_span or impl.perk_name_span,
                kind=kind, target=target)
        self._refuse_methods(target, impl)
        return True

    def _reject_iterator_target(self, impl: ExtendWithDef) -> bool:
        """CE4025: an iterator is no target of a perk implementation (#1515).

        An extension method is the way to give an iterator a method, so the help writes
        one, with the name of the first method of the contract. The caller drops the
        implementation, and its methods are recorded, so a call of one adds no second
        diagnostic. A name in the item type that names no type is a fault of its own, and
        it is CE2001 as for the target of an extension method."""
        target_type = impl.target_type
        if not isinstance(target_type, IteratorType):
            return False
        from sushi_lang.semantics.generics.type_display import display_type
        from sushi_lang.semantics.type_walk import walk_named_types
        span = impl.target_type_span or impl.perk_name_span
        declared = {param.name for param in impl.target_params or () if param is not None}
        reported: Set[str] = set()
        for held in walk_named_types(target_type.element_type, through_declarations=False):
            name = self._unknown_item_name(held, declared)
            if name is not None and name not in reported:
                reported.add(name)
                er.emit(self.r, ERR.CE2001, span, name=name)
        target = display_type(target_type)
        names = [param.name for param in impl.target_params or () if param is not None]
        header = f"extend@({', '.join(names)}) {target}" if names else f"extend {target}"
        perk = self.perks.get(impl.perk_name) if self.perks is not None else None
        contract = perk.methods if perk is not None else []
        shown = f"'{header} {contract[0].name}(...)'" if contract else f"'{header} ...'"
        er.emit_with(self.r, ERR.CE4025, span, target=target) \
            .help(f"an extension method gives an iterator a method: {shown}").emit()
        key = refusal_key(impl, perk_type_name(target_type))
        if key is not None:
            self._refuse_methods(key, impl)
        return True

    def _unknown_item_name(self, held: Type, declared: Set[str]) -> Optional[str]:
        """The name in `held` that names no type: a bare name that is no type and no
        declared parameter, or the base of `Strnig@(i32)` that names no generic type."""
        from sushi_lang.semantics.generics.tuples import TUPLE_BASE
        from sushi_lang.semantics.generics.types import GenericTypeRef
        if isinstance(held, UnknownType):
            known = held.name in declared or self.is_declared_type(held.name)
            return None if known else held.name
        if (isinstance(held, GenericTypeRef) and held.base_name != TUPLE_BASE
                and not self.is_declared_type.names_a_generic(held.base_name)):
            return held.base_name
        return None

    def _register_generic_template(self, impl: ExtendWithDef,
                                   target_type: Optional[Type]) -> Optional[_Filed]:
        """Register a GENERIC-target implementation as a template. None when the target
        is not one.

        The signature of every method is rewritten in `TypeParameter`s over the names
        the target declares, exactly as `_collect_extension_def` does for a generic
        extension method, so one substitution answers the whole signature later.

        A REFUSED template leaves `perk_impls` and registers nowhere, and its methods
        are recorded by the base name, which is what keeps one fault to one diagnostic:
        a call of one adds no CE2008 (#860).
        """
        from sushi_lang.semantics.generics.extension_targets import (
            classify_extension_target, reject_bound_on_type, reject_mixed_target,
            reject_undeclared_target_names, reject_unwritable_target)
        from sushi_lang.semantics.generics.types import GenericTypeRef

        if not isinstance(target_type, GenericTypeRef):
            return None
        refused = _Filed(leaves=True, refused=True, key=target_type.base_name)
        span = impl.target_type_span or impl.perk_name_span
        if (reject_undeclared_target_names(self.r, target_type, impl.target_params,
                                           self.is_declared_type, span)
                or reject_bound_on_type(self.r, target_type, impl.target_params,
                                        self.is_declared_type, span)):
            return refused
        shape = classify_extension_target(target_type, self.is_declared_type,
                                          impl.target_params)
        if (reject_mixed_target(self.r, target_type, shape, span, "perk-implementation")
                or reject_unwritable_target(self.r, shape, self.is_declared_type, span)
                or self._reject_drop_bound(impl, target_type, shape)):
            return refused
        if not shape.param_names:
            return None
        if (self._reject_overlap(impl, target_type, target_type.base_name, template=True)
                or self._reject_second_home_on_base(impl, target_type.base_name,
                                                    template=True)):
            return refused

        self._add_template(impl, target_type.base_name, shape.param_names, shape.bounds)
        return _TEMPLATE

    def _reject_drop_bound(self, impl: ExtendWithDef, target_type, shape) -> bool:
        """CE4019: a `Drop` implementation adds no bound to its target (#1070).

        A bound would give `drop()` to some instances of the type and not to the others,
        and an excluded instance would release nothing, with no diagnostic. An array
        target is CE4016 already, so only a generic target asks.
        """
        if impl.perk_name != self.DROP_PERK:
            return False
        from sushi_lang.semantics.generics.extension_targets import written_target
        for bound in shape.bounds:
            if not bound.constraints:
                continue
            perks = " + ".join(bound.written_constraints())
            er.emit_with(self.r, ERR.CE4019, bound.loc or impl.target_type_span,
                         target=written_target(target_type, impl.target_params),
                         param=bound.name, perk=perks) \
                .help(f"put the bound on the type ('struct {target_type.base_name}"
                      f"@({bound.name}: {perks})'), or remove it").emit()
            return True
        return False

    def _register_array_template(self, impl: ExtendWithDef,
                                 target_type: Optional[Type]) -> Optional[_Filed]:
        """Register an `extend T[] with P` implementation as a template. None when the
        target is not one.

        The element position reads as an array extension's does: a declared parameter name
        is the type parameter, a declared or built-in name is ONE array type and
        registers as it stands, and anything else is CE2101. A refused target is
        refused whole, and its methods are recorded by the element base key.
        """
        from sushi_lang.semantics.generics.extension_targets import (
            ARRAY_BASE_KEY, classify_array_extension_target, reject_array_target,
            reject_bound_on_type, reject_undeclared_target_names)
        from sushi_lang.semantics.typesys import DynamicArrayType

        if not isinstance(target_type, DynamicArrayType):
            return None
        refused = _Filed(leaves=True, refused=True, key=ARRAY_BASE_KEY)
        element = target_type.base_type
        span = impl.target_type_span or impl.perk_name_span
        if (reject_undeclared_target_names(self.r, target_type, impl.target_params,
                                           self.is_declared_type, span)
                or reject_bound_on_type(self.r, target_type, impl.target_params,
                                        self.is_declared_type, span)):
            return refused
        shape = classify_array_extension_target(element, self.is_declared_type,
                                                impl.target_params)
        if reject_array_target(self.r, shape, element, span) or shape is None:
            return _REFUSED_WHOLE
        if not shape.param_names:
            return None
        if (self._reject_overlap(impl, target_type, ARRAY_BASE_KEY, template=True)
                or self._reject_second_home_on_base(impl, ARRAY_BASE_KEY, template=True)):
            return refused
        self._add_template(impl, ARRAY_BASE_KEY, shape.param_names, shape.bounds)
        return _TEMPLATE

    def _add_template(self, impl: ExtendWithDef, base_type_name: str,
                      type_params: Tuple[str, ...],
                      target_bounds: Tuple[BoundedTypeParam, ...]) -> None:
        """File a template, its method signatures written in `TypeParameter`s."""
        from sushi_lang.semantics.passes.collect.functions import (
            bare_type_params, deep_type_params)

        params = bare_type_params(type_params)
        for method in impl.methods or []:
            method.ret = deep_type_params(method.ret, params)
            method.err_type = deep_type_params(method.err_type, params)
            for param in method.params:
                param.ty = deep_type_params(param.ty, params)

        self.generic_perk_impls.add(GenericPerkImpl(
            base_type_name=base_type_name,
            type_params=type_params,
            impl=impl,
            unit_name=self.current_unit_name,
            filename=self.current_unit_file,
            target_bounds=target_bounds,
        ))

    def _reject_overlap(self, impl: ExtendWithDef, target_type: Optional[Type],
                        base: str, *, template: bool) -> bool:
        """CE4002 for a second implementation of one perk that covers the same type.

        A template covers every instantiation of its base, so a concrete implementation
        of the same perk on that base is a second implementation for one type, in either
        order, and two templates are the same fault. Sushi has no specialization: the
        most specific does not win (`docs/design/method-resolution.md`). A library's
        implementation stays the one a consumer may replace (`taken_by_a_library`).
        """
        key = (base, impl.perk_name)
        first = self._templates.get(key)
        if first is None and template:
            first = self._concretes.get(key)
        if first is None or taken_by_a_library(
                first.unit_name, current_unit=self.current_unit_name,
                library_units=self.library_units):
            record = self._templates if template else self._concretes
            record.setdefault(key, _Written(impl, self.current_unit_file,
                                            self.current_unit_name))
            return False
        self._emit_duplicate_impl(impl, target_type, first)
        return True

    def _emit_duplicate_impl(self, impl: ExtendWithDef, target_type: Optional[Type],
                             first: Optional[_Written]) -> None:
        """CE4002, with a note at the implementation that came first."""
        from sushi_lang.semantics.generics.type_display import display_type
        diag = er.emit_with(self.r, ERR.CE4002, impl.loc,
                            type=display_type(target_type), perk=impl.perk_name)
        if first is not None:
            span = first.impl.target_type_span or first.impl.loc
            if span is not None:
                diag.note_at("this implementation already covers that type",
                             span, first.filename)
        diag.help("Sushi has no specialization: implement the perk once, on the "
                  "template or on each concrete target").emit()

    def _file_perk_impl(self, impl: ExtendWithDef) -> bool:
        """File one perk implementation (`_collect_perk_impl`). Answers True when it leaves
        `perk_impls`: a TEMPLATE, or an implementation refused whole.

        A template is re-filed by the caller: its target names a type parameter, so it
        registers nothing here and one copy per instantiation is registered later.

        The methods of a refused implementation are recorded (`_refuse_by_target`, the
        one writer that the pre-filters of `collect_implementations` call too), so a call
        of one gives no second diagnostic (#1501).
        """
        filed = self._collect_perk_impl(impl)
        if filed.refused:
            self._refuse_by_target(impl, filed.key)
        return filed.leaves

    def _collect_perk_impl(self, impl: ExtendWithDef) -> _Filed:
        """Judge one perk implementation, and register it when no rule refuses it."""
        # `Self` is the target type in the signatures and the bodies (PC1).
        from sushi_lang.semantics.receiver import normalize_method
        for method in impl.methods or []:
            normalize_method(method, impl.target_type)

        perk_name = impl.perk_name
        if not isinstance(perk_name, str):
            return _KEPT

        # A `??` has no error channel in a BARE perk-impl body (CE0131, #398), the
        # rule every bare body has.
        from sushi_lang.semantics.channel import has_channel
        for method in impl.methods or []:
            check_dont_panic(self, method)
            if not has_channel(method):
                reject_try_in_body(self.r, method.body, "a perk method")
            if reject_misplaced_expands(self.r, method.body, frozenset(),
                                        method.name_span or impl.loc):
                self.refused_pack_bodies.append(method.name)

        if impl.methods:
            impl.methods[:] = _drop_second_names(self.r, perk_name, impl.methods,
                                                 self.current_unit_file)

        # A static method has no receiver (CE0134, #1475): neither a receiver mode nor
        # a `self` in the body. The contract check reads the marker itself (CE4014).
        for method in impl.methods or []:
            if method.is_static:
                _reject_static_receiver(self.r, method)
                reject_self_in_body(self.r, method.body, method.name)

        for method in impl.methods or []:
            reject_variadic_param(self.r, method.params,
                                  method.name_span or impl.loc, "a perk method")

        perk_name_span: Optional[Span] = impl.perk_name_span or impl.loc
        target_type: Optional[Type] = impl.target_type

        # `extend peek T with P` has the same problem as a reference extension target
        # (CE2420, #319): the implementation is registered against a type no receiver ever
        # resolves to, so it is unreachable.
        if reject_reference_in(self.r, target_type,
                               impl.target_type_span
                               or impl.loc, ERR.CE2420):
            return _REFUSED

        type_name = perk_type_name(target_type)
        if type_name is None:
            return _KEPT

        if not self.perks.get(perk_name):
            reject_unknown_perk(self.r, perk_name_span, perk_name, self.perks)
            return _REFUSED

        if perk_name == self.DROP_PERK and _is_built_in(target_type):
            # Refused whole: it leaves `perk_impls`, so no later pass reads its target.
            from sushi_lang.semantics.generics.type_display import display_type
            er.emit(self.r, ERR.CE4016, impl.target_type_span or perk_name_span,
                    type=display_type(target_type))
            return _REFUSED_WHOLE

        if perk_name == self.DROP_PERK and self._reject_bad_drop_target(
                impl, target_type, type_name, perk_name_span):
            return _REFUSED

        # Ruling 3: a private perk keeps its CONTRACT, so another unit may not implement
        # it. The method it provides stays callable, which is the rest of the ruling.
        if reject_private_perk_contract(
                self.r, self.visibility, perk_name, perk_name_span,
                action="implement", current_unit=self.current_unit_name,
                filename=self.current_unit_file):
            return _REFUSED

        filed = (self._register_generic_template(impl, target_type)
                 or self._register_array_template(impl, target_type))
        if filed is not None:
            return filed

        base = covering_base(target_type)
        if base is not None and (
                self._reject_overlap(impl, target_type, base, template=False)
                or self._reject_second_home_on_base(impl, base, template=False)):
            return _REFUSED

        if self._reject_second_home(impl, type_name):
            return _REFUSED

        if not self.perk_impls.register(impl, type_name,
                                        unit_name=self.current_unit_name,
                                        filename=self.current_unit_file):
            owner = self.perk_impls.owner(type_name, perk_name)
            if not taken_by_a_library(owner, current_unit=self.current_unit_name,
                                      library_units=self.library_units):
                first = self.perk_impls.get(type_name, perk_name)
                self._emit_duplicate_impl(
                    impl, target_type,
                    _Written(first, self.current_unit_file, owner)
                    if first is not None and owner == self.current_unit_name else None)
                return _REFUSED
            previous = self.perk_impls.replace(impl, type_name,
                                               unit_name=self.current_unit_name,
                                               filename=self.current_unit_file)
            if previous is not None:
                self.shadowed_impls.append(previous)
        return _KEPT
