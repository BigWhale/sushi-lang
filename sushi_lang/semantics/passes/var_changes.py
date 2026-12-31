"""The `effects` pass, second half: which unit `var`s a call can change (#1608).

An OVER-approximation: `var_change_facts.py` reads one body, this module joins the bodies to
a fixed point, and `borrow/var_calls.py` reads the answer. The rule is in
docs/design/unit-storage.md, the mechanism in docs/internals/semantic-passes.md.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, ClassVar, Iterable, NamedTuple, Optional, cast

from sushi_lang.semantics.ast_walk import bodied_with_owner, declared_type_params
from sushi_lang.semantics.drop_set import drop_type_names
from sushi_lang.semantics.ffi_boundary import (ARRAY_INDEX_OF_FROM_METHOD,
                                               ARRAY_LAST_INDEX_BEFORE_METHOD)
from sushi_lang.semantics.generics.contracts import DISPLAY, EQ, ORD
from sushi_lang.semantics.generics.extension_targets import ARRAY_BASE_KEY
from sushi_lang.semantics.generics.iterators import ITERATOR_BASE
from sushi_lang.semantics.generics.types import GenericTypeRef, TypeParameter
from sushi_lang.semantics.ownership import TypeClass, type_class_of
from sushi_lang.semantics.param_modes import ParamMode, receiver_mode
from sushi_lang.semantics.receiver import contains_receiver
from sushi_lang.semantics.type_walk import map_named_types, walk_named_types
from sushi_lang.semantics.typesys import (
    ArrayType, BuiltinType, DynamicArrayType, EnumType, FunctionType, IteratorType,
    ReferenceType, StructType, Type, UnknownType, deref_type)

if TYPE_CHECKING:
    from sushi_lang.semantics.passes.borrow.state import Place
    from sushi_lang.semantics.tables import SymbolTables
    from sushi_lang.semantics.units import Unit


class VarChange(NamedTuple):
    """One change that can free or move storage of a `var`: the symbol of its global, the
    place under it, and whether the change can move the storage of that place."""
    symbol: str
    place: Place
    moves_storage: bool = True


class FunctionCall(NamedTuple):
    """A call of the free function `name` of `unit`. With a unit that declares no such
    function, each function of the name can be the target."""
    unit: Optional[str]
    name: str


class MethodCall(NamedTuple):
    """A call of a method or a static on a type with the base name `base`. With None the
    type is not known, and each method of the name can be the target."""
    name: str
    base: Optional[str] = None


class ValueCall(NamedTuple):
    """A call through a function value with `arity` arguments, or with any count (None)."""
    arity: Optional[int] = None


class LambdaBody(NamedTuple):
    """The body of one lambda, by its number in the walk of the program."""
    number: int


Target = FunctionCall | MethodCall | ValueCall
Declaration = FunctionCall | MethodCall | LambdaBody


@dataclass
class BodyFacts:
    """What one body does itself: the changes that it writes, and the calls that it makes."""
    changes: set[VarChange] = field(default_factory=set)
    calls: set[Target] = field(default_factory=set)


@dataclass(frozen=True)
class Held:
    """What the values of a type hold: the base name of each named type, whether a closure, an
    iterator or a generic name with no arguments hides more, and whether a type parameter
    does."""
    bases: frozenset[str]
    hides_more: bool
    has_a_parameter: bool


# The contracts of the language, and what can run each where the source writes no call of it:
# an operator, and a built-in method by its name. A method with no row can run each contract.
# The `backend/types/contracts.py` and `backend/generics/hashmap/` bodies are the source.
HASHABLE, CLONE = "Hashable", "Clone"
CONTRACT_PERKS = frozenset({EQ, ORD, DISPLAY, HASHABLE, CLONE})
OPERATOR_CONTRACTS: dict[str, frozenset[str]] = {
    "==": frozenset({EQ}), "!=": frozenset({EQ}),
    **dict.fromkeys(("<", "<=", ">", ">="), frozenset({ORD}))}
METHOD_CONTRACTS: dict[str, frozenset[str]] = {
    "eq": frozenset({EQ}), "compare": frozenset({ORD}), "to_str": frozenset({DISPLAY}),
    "hash": frozenset({HASHABLE}), "clone": frozenset({CLONE}),
    **dict.fromkeys(("contains", "index_of", "index_of_from",
                     ARRAY_INDEX_OF_FROM_METHOD, ARRAY_LAST_INDEX_BEFORE_METHOD),
                    frozenset({EQ})),
    **dict.fromkeys(("get", "insert", "get_or_insert", "contains_key", "remove", "rehash"),
                    frozenset({EQ, HASHABLE})),
    **dict.fromkeys((
        "len", "is_empty", "capacity", "iter", "keys", "values", "entries", "pairs", "push",
        "pop", "first", "last", "clear", "reserve", "truncate", "destroy", "free", "swap",
        "reverse", "shrink_to_fit", "is_ok", "is_err", "is_some", "is_none"), frozenset())}


def contracts_of_method(name: str) -> frozenset[str]:
    """The contracts that a built-in method of the name can run."""
    return METHOD_CONTRACTS.get(name, CONTRACT_PERKS)


def with_parameters(ty: Optional[Type], parameters: frozenset[str]) -> Optional[Type]:
    """A written type with each type parameter as one. A parameter can have the name of a
    type of the program, and it hides that type."""
    if not parameters:
        return ty
    return map_named_types(ty, lambda each: (
        TypeParameter(each.name) if isinstance(each, UnknownType) and each.name in parameters
        else each))


def base_name(ty: Optional[Type]) -> Optional[str]:
    """The name that the methods of a type are declared on: the generic base of an instance,
    and one name for every array."""
    ty = deref_type(ty)
    if isinstance(ty, BuiltinType):
        return ty.value
    if isinstance(ty, (ArrayType, DynamicArrayType)):
        return ARRAY_BASE_KEY
    if isinstance(ty, IteratorType):
        return ITERATOR_BASE
    if isinstance(ty, (StructType, EnumType)):
        return ty.generic_base or ty.name
    if isinstance(ty, GenericTypeRef):
        return ty.base_name
    if ty is None or isinstance(ty, (UnknownType, TypeParameter)) or contains_receiver(ty):
        return None
    return type(ty).__name__


class ProgramTypes:
    """The questions of the summary about the types of the program."""

    def __init__(self, tables: SymbolTables) -> None:
        self.tables = tables
        self.drops = drop_type_names(tables.perk_impls)
        self._held: dict[Type, Held] = {}

    def resolve(self, ty: Optional[Type]) -> Optional[Type]:
        if isinstance(ty, (UnknownType, GenericTypeRef)):
            name = ty.name if isinstance(ty, UnknownType) else str(ty)
            return (self.tables.structs.by_name.get(name)
                    or self.tables.enums.by_name.get(name) or ty)
        return ty

    def names_a_type(self, name: str) -> bool:
        tables = self.tables
        return any(name in table.by_name for table in (
            tables.structs, tables.enums, tables.generic_structs, tables.generic_enums))

    def base_of(self, ty: Optional[Type]) -> Optional[str]:
        """`base_name` of a type as a body writes it. None for a type parameter."""
        ty = deref_type(ty)
        if isinstance(ty, UnknownType):
            found = self.resolve(ty)
            if found is ty:
                return ty.name if self.names_a_type(ty.name) else None
            return base_name(found)
        return base_name(ty)

    def owns(self, ty: Optional[Type]) -> bool:
        """Does a value of the type own storage? An unknown type can."""
        if ty is None or self.held(ty).has_a_parameter:
            return True
        resolve = cast(Callable[[Type], Type], self.resolve)
        return type_class_of(ty, self.drops, resolve) is TypeClass.MOVE

    def held(self, ty: Type) -> Held:
        """What a value of the type can hold, through each field, payload and element."""
        known = self._held.get(ty)
        if known is None:
            known = self._held[ty] = self._walk(ty)
        return known

    def _walk(self, ty: Type) -> Held:
        bases: set[str] = set()
        hidden = parameter = False
        templates = (self.tables.generic_structs.by_name, self.tables.generic_enums.by_name)
        work: list[Type] = [ty]
        while work:
            for held in walk_named_types(
                    work.pop(), resolve=self.resolve, struct_type_args=True,
                    stop=lambda each: isinstance(each, (ReferenceType, FunctionType))):
                base = self.base_of(held)
                if isinstance(held, FunctionType):
                    hidden = hidden or held.captures != ()
                elif isinstance(held, IteratorType):
                    hidden = True
                elif base is None:
                    parameter = parameter or not isinstance(held, ReferenceType)
                elif base not in bases:
                    bases.add(base)
                    if isinstance(held, (GenericTypeRef, UnknownType)):
                        bare = isinstance(held, UnknownType) and any(
                            base in each for each in templates)
                        hidden, parameter = hidden or bare, parameter or bare
                        work += [cast(Type, table[base]) for table in templates if base in table]
        return Held(frozenset(bases), hidden, parameter)


class VarChangeSummary:
    """The `var`s that each call of the program can change: the answer of the pass."""
    name: ClassVar[str] = "var_changes"

    def __init__(self, types: Optional[ProgramTypes] = None) -> None:
        self.types = types
        self.bodies: dict[Declaration, BodyFacts] = {}
        self.units: dict[str, UnitFacts] = {}
        # Each declaration and lambda whose value the program takes, with its parameter count.
        self.values: dict[Declaration, int] = {}
        # The methods that write or take their receiver, and what each callable answers.
        self.writers: set[Declaration] = set()
        self.answers: dict[Declaration, list[Optional[Type]]] = {}
        # The declarations with a type that only the caller knows.
        self.templates: set[Declaration] = set()
        # The name of each field that can hold a function: `x.f(...)` can call through it.
        self.function_fields: set[str] = set()
        self._methods: dict[str, list[MethodCall]] = {}
        self._functions: dict[str, list[FunctionCall]] = {}
        # The implementations of the contracts: the perk and the base name of the target.
        self.contracts: dict[tuple[str, Optional[str]], set[str]] = {}
        self._changes: dict[Declaration, frozenset[VarChange]] = {}
        self._answers: dict[Target, tuple[VarChange, ...]] = {}

    @property
    def is_empty(self) -> bool:
        """No body of the program changes a `var` that owns."""
        return not self._changes

    # -- the answers --------------------------------------------------------------------

    def of(self, targets: Iterable[Target]) -> tuple[VarChange, ...]:
        """The changes that a call of one of `targets` can make, in one fixed order."""
        if self.is_empty:
            return ()
        found: set[VarChange] = set()
        for target in targets:
            found.update(self._of_one(target))
        return tuple(sorted(found))

    def _of_one(self, target: Target) -> tuple[VarChange, ...]:
        known = self._answers.get(target)
        if known is None:
            known = tuple(sorted({change for each in self.declarations_of(target)
                                  for change in self._changes.get(each, ())}))
            self._answers[target] = known
        return known

    def declarations_of(self, target: Target) -> list[Declaration]:
        """Each body that a call of `target` can run."""
        if isinstance(target, ValueCall):
            return [held for held, arity in self.values.items()
                    if target.arity is None or arity == target.arity]
        if isinstance(target, FunctionCall):
            if target in self.bodies:
                return [target]
            return list(self._functions.get(target.name, ()))
        bases = {target.base, None} | ({ARRAY_BASE_KEY} if target.base == "List" else set())
        return [held for held in self._methods.get(target.name, ())
                if target.base is None or held.base in bases]

    def drops_of(self, ty: Optional[Type], *, unknown_drops: bool = True) -> list[Target]:
        """The `Drop` bodies that a drop of a value of the type can run. A capture hides its
        type, so each body counts. `unknown_drops` is False in a template, where the caller
        answers for the type arguments (`var_change_facts`)."""
        if self.types is None or "drop" not in self._methods or ty is None:
            return []
        held = self.types.held(ty)
        if held.hides_more or held.has_a_parameter and unknown_drops:
            return [MethodCall("drop")]
        return [MethodCall("drop", base) for base in sorted(held.bases)]

    def contracts_of(self, ty: Optional[Type], perks: frozenset[str], *,
                     unknown_drops: bool = True) -> list[Target]:
        """The implementations of `perks` that a use of a value of the type can run."""
        if self.types is None or not self.contracts:
            return []
        held = None if ty is None else self.types.held(ty)
        # None for a type that can hold each type.
        bases = (None if held is None or held.hides_more or held.has_a_parameter
                 else held.bases)
        found: list[Target] = [
            MethodCall(name, base) for (perk, base), names in self.contracts.items()
            if perk in perks and (bases is None or base is None or base in bases)
            for name in sorted(names)]
        return self.with_type_arguments(found, [ty], unknown_drops=unknown_drops)

    def with_type_arguments(self, targets: list[Target], types: Iterable[Optional[Type]], *,
                            unknown_drops: bool = True) -> list[Target]:
        """`targets`, and for a template among them the `Drop` bodies of `types`: a template
        can drop a value of a type argument that it does not name. A type that is not known
        (None) can hold each type."""
        if "drop" not in self._methods or not any(
                each in self.templates for target in targets
                for each in self.declarations_of(target)):
            return targets
        return targets + [drop for ty in types for drop in (
            [MethodCall("drop")] if ty is None
            else self.drops_of(ty, unknown_drops=unknown_drops))]

    # -- the fixed point ------------------------------------------------------------------

    def add(self, declaration: Declaration) -> BodyFacts:
        """The facts of a declaration. Two declarations of one method name on one base share
        them, because a call of the name can run each."""
        facts = self.bodies.get(declaration)
        if facts is None:
            facts = self.bodies[declaration] = BodyFacts()
            if isinstance(declaration, MethodCall):
                self._methods.setdefault(declaration.name, []).append(declaration)
            elif isinstance(declaration, FunctionCall):
                self._functions.setdefault(declaration.name, []).append(declaration)
        return facts

    def settle(self) -> None:
        """Carry each change back along the calls, from a body to each body that can call it."""
        callers: dict[Declaration, list[Declaration]] = {}
        targets: dict[Target, list[Declaration]] = {}
        for caller, facts in self.bodies.items():
            for target in facts.calls:
                targets.setdefault(target, []).append(caller)
        for target, found in targets.items():
            for callee in self.declarations_of(target):
                callers.setdefault(callee, []).extend(found)
        reached = {each: set(facts.changes) for each, facts in self.bodies.items()
                   if facts.changes}
        work = list(reached)
        while work:
            callee = work.pop()
            for caller in callers.get(callee, ()):
                held = reached.setdefault(caller, set())
                before = len(held)
                held |= reached[callee]
                if len(held) != before:
                    work.append(caller)
        self._changes = {each: frozenset(found) for each, found in reached.items()}

    def record_of(self, unit: str) -> str:
        """The digest of what the borrow pass of `unit` can read here: each call that its
        bodies make, with the changes of the `var`s that they name. A reused unit skips that
        pass, so its record keeps the digest (`unit_reuse.SUMMARIES`). Empty for a unit that
        names no such `var`."""
        facts = self.units.get(unit)
        if facts is None or self.is_empty or not facts.named:
            return ""
        lines = sorted({f"{each}:{change}" for target in facts.calls
                        for each in self.declarations_of(target)
                        for change in self._changes.get(each, ()) if change.symbol in facts.named})
        return hashlib.sha256("\n".join(lines).encode()).hexdigest() if lines else ""

    def changed_for(self, unit: str, record: str) -> bool:
        """Whether the digest of `unit` is another one than its record holds."""
        return self.record_of(unit) != record


@dataclass
class UnitFacts:
    """The `var`s that own and that the bodies of one unit name, and the calls they make."""
    named: set[str] = field(default_factory=set)
    calls: set[Target] = field(default_factory=set)


def parameters_of(decl: object, owner: object) -> frozenset[str]:
    """The names of the type parameters in scope in a body."""
    return frozenset(param.name for each in (decl, owner)
                     for param in declared_type_params(each, methods=False))


def compute_var_changes(units: Iterable[Unit], tables: SymbolTables) -> VarChangeSummary:
    """The summary of the whole program. A program with no `var` that owns walks no body."""
    from sushi_lang.semantics.ast import ExtendWithDef, PerkDef
    from .var_change_facts import read_body, read_initializer, target_of_declaration

    types = ProgramTypes(tables)
    if not any(record.is_var and types.owns(record.const_type)
               for declared in tables.constants.by_unit.values()
               for record in declared.values()):
        return VarChangeSummary()
    summary = VarChangeSummary(types)
    summary.function_fields = {
        name for table in (tables.structs, tables.generic_structs)
        for struct in table.by_name.values()
        for name, ty in struct.fields if isinstance(ty, (FunctionType, TypeParameter))}
    bodies = []
    initializers = []
    for unit in units:
        if unit.ast is None:
            continue
        for _kind, decl, owner in bodied_with_owner(unit.ast):
            declaration = target_of_declaration(types, unit.name, decl, owner)
            summary.add(declaration)
            bodies.append((unit.name, decl, owner, declaration))
            parameters = parameters_of(decl, owner)
            summary.answers.setdefault(declaration, []).extend(
                with_parameters(ty, parameters) for ty in (decl.ret, decl.err_type))
            if parameters or isinstance(owner, PerkDef):
                summary.templates.add(declaration)
            if receiver_mode(decl.self_mode) in (ParamMode.POKE, ParamMode.NOM):
                summary.writers.add(declaration)
            if isinstance(owner, ExtendWithDef) and owner.perk_name in CONTRACT_PERKS:
                key = (owner.perk_name, types.base_of(owner.target_type))
                summary.contracts.setdefault(key, set()).add(decl.name)
        # Only a value of a type that holds a function can hold one.
        initializers += [(unit.name, const.value) for const in unit.ast.constants
                         if const.ty is None or types.held(const.ty).hides_more
                         or types.held(const.ty).has_a_parameter]
    for name, value in initializers:
        read_initializer(summary, tables, name, value)
    for name, decl, owner, declaration in bodies:
        read_body(summary, tables, name, decl, owner, summary.bodies[declaration])
    summary.settle()
    return summary
