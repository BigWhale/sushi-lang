"""The `effects` pass, second half: which unit `var`s a call can change (#1608).

The summary is an OVER-approximation: a name that the walk cannot resolve counts as each
declaration that it can name. `var_change_facts.py` reads what one body does itself, and
this module joins the bodies through their calls to a fixed point. The borrow pass asks the
answer for each body that runs in a body that it walks (`borrow/var_calls.py`). The rule is
in docs/design/unit-storage.md.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Iterable, NamedTuple, Optional, cast

from sushi_lang.semantics.ast_walk import bodied_with_owner
from sushi_lang.semantics.drop_set import drop_type_names
from sushi_lang.semantics.generics.extension_targets import ARRAY_BASE_KEY
from sushi_lang.semantics.generics.iterators import ITERATOR_BASE
from sushi_lang.semantics.generics.types import GenericTypeRef, TypeParameter
from sushi_lang.semantics.ownership import TypeClass, type_class_of
from sushi_lang.semantics.param_modes import ParamMode, receiver_mode
from sushi_lang.semantics.receiver import contains_receiver
from sushi_lang.semantics.type_walk import walk_named_types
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
    """What the values of a type hold: the base name of each named type, and whether a
    closure, an iterator or a type parameter hides more."""
    bases: frozenset[str]
    hides_a_capture: bool
    has_a_parameter: bool


# The perks whose methods the language calls where the source writes no call of them, the
# operators that call one, and the built-in methods that call none.
IMPLICIT_PERKS = frozenset({"Eq", "Ord", "Hashable", "Display", "Clone"})
COMPARISONS = frozenset({"==", "!=", "<", "<=", ">", ">="})
CALLS_NO_CONTRACT = frozenset({
    "len", "is_empty", "capacity", "iter", "keys", "values", "entries", "pairs", "push",
    "pop", "first", "last", "clear", "reserve", "truncate", "destroy", "free", "swap",
    "reverse", "shrink_to_fit", "is_ok", "is_err", "is_some", "is_none"})


def has_type_arguments(ty: Optional[Type]) -> bool:
    """Can a method of the type be a method of a template? A type that is not known can have
    type arguments."""
    return ty is None or bool(getattr(ty, "generic_base", None)) or isinstance(
        ty, (GenericTypeRef, UnknownType, ArrayType, DynamicArrayType, IteratorType))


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
        capture = parameter = False
        templates = (self.tables.generic_structs.by_name, self.tables.generic_enums.by_name)
        work: list[Type] = [ty]
        while work:
            for held in walk_named_types(
                    work.pop(), resolve=self.resolve, struct_type_args=True,
                    stop=lambda each: isinstance(each, (ReferenceType, FunctionType))):
                base = self.base_of(held)
                if isinstance(held, FunctionType):
                    capture = capture or held.captures != ()
                elif isinstance(held, IteratorType):
                    capture = True
                elif base is None:
                    parameter = parameter or not isinstance(held, ReferenceType)
                elif base not in bases:
                    bases.add(base)
                    if isinstance(held, (GenericTypeRef, UnknownType)):
                        work += [cast(Type, table[base]) for table in templates if base in table]
        return Held(frozenset(bases), capture, parameter)


class VarChangeSummary:
    """The `var`s that each call of the program can change: the answer of the pass."""

    def __init__(self, types: Optional[ProgramTypes] = None) -> None:
        self.types = types
        self.bodies: dict[Declaration, BodyFacts] = {}
        self.units: dict[str, UnitFacts] = {}
        # Each declaration and lambda whose value the program takes, with its parameter count.
        self.values: dict[Declaration, int] = {}
        # The methods that write or take their receiver, and what each callable answers.
        self.writers: set[Declaration] = set()
        self.answers: dict[Declaration, list[Optional[Type]]] = {}
        # The name of each field that can hold a function: `x.f(...)` can call through it.
        self.function_fields: set[str] = set()
        self._methods: dict[str, list[MethodCall]] = {}
        self._functions: dict[str, list[FunctionCall]] = {}
        # The method names of each implementation of a perk that the language calls, by base.
        self.contracts: dict[Optional[str], set[str]] = {}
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
        if held.hides_a_capture or held.has_a_parameter and unknown_drops:
            return [MethodCall("drop")]
        return [MethodCall("drop", base) for base in sorted(held.bases)]

    def contracts_of(self, ty: Optional[Type]) -> list[Target]:
        """The bodies of `Eq`, `Ord`, `Hashable`, `Display` and `Clone` that an operator, an
        interpolation or a built-in method can run on a value of the type."""
        if self.types is None or not self.contracts:
            return []
        held = None if ty is None else self.types.held(ty)
        if held is None or held.has_a_parameter:
            bases: Iterable[Optional[str]] = self.contracts
        else:
            bases = [None, *sorted(held.bases)]
        return [MethodCall(name, base) for base in bases
                for name in sorted(self.contracts.get(base, ()))]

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

    def digest_of(self, unit: str) -> str:
        """What the borrow pass of `unit` can read here: each call that its bodies make, with
        the changes of the `var`s that they name. A reused unit skips that pass, so its
        record keeps the digest (`unit_reuse.py`). Empty for a unit that names no such
        `var`."""
        facts = self.units.get(unit)
        if facts is None or self.is_empty or not facts.named:
            return ""
        lines = sorted({f"{target}:{change}" for target in facts.calls
                        for change in self._of_one(target) if change.symbol in facts.named})
        return hashlib.sha256("\n".join(lines).encode()).hexdigest() if lines else ""


@dataclass
class UnitFacts:
    """The `var`s that own and that the bodies of one unit name, and the calls they make."""
    named: set[str] = field(default_factory=set)
    calls: set[Target] = field(default_factory=set)


def compute_var_changes(units: Iterable[Unit], tables: SymbolTables) -> VarChangeSummary:
    """The summary of the whole program. A program with no `var` that owns walks no body."""
    from sushi_lang.semantics.ast import ExtendWithDef
    from .var_change_facts import read_body, target_of_declaration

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
    for unit in units:
        if unit.ast is None:
            continue
        for _kind, decl, owner in bodied_with_owner(unit.ast):
            declaration = target_of_declaration(types, unit.name, decl, owner)
            summary.add(declaration)
            bodies.append((unit.name, decl, owner, declaration))
            summary.answers.setdefault(declaration, []).extend((decl.ret, decl.err_type))
            if receiver_mode(decl.self_mode) in (ParamMode.POKE, ParamMode.NOM):
                summary.writers.add(declaration)
            if isinstance(owner, ExtendWithDef) and owner.perk_name in IMPLICIT_PERKS:
                summary.contracts.setdefault(types.base_of(owner.target_type), set()).add(
                    decl.name)
    for name, decl, owner, declaration in bodies:
        read_body(summary, tables, name, decl, owner, summary.bodies[declaration])
    summary.settle()
    return summary
