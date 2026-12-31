"""The destroy summary: which places a call destroys for its caller (docs/design/ir.md 8.13).

The answer for one function is the set of the places of its `poke` parameters (`self`
included) that a `destroy` ended on some path to a `return`, with no new value after it. The
dataflow of `moves.py` gives it, so a function that restores the place destroys nothing. The
functions are joined to a fixed point along the calls, over the SLIR of the whole program.

The key of a function is its symbol, so the name of another function changes no answer. A
call whose target the compiler does not know takes the union of the possible targets: each
function whose value the program takes at the type of the function value, and, in the check of
a template, each implementation of the perk method that a constraint gives.

A reused unit has no SLIR. Its record (`semantics/unit_reuse.py`) holds the answers of its
functions, and each question that its bodies asked of the rest of the program with the answer
that they got. The unit cannot stay reused when an answer changed (`changed_for`).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import astuple, dataclass, field
from typing import Any, ClassVar, Iterable, Iterator, Optional, TypeAlias

from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.destroys import (
    Destroys, destroyed_by, next_of, no_destroy)
from sushi_lang.semantics.slir.borrowck.moves import destroyed_at_return
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.place_types import type_of_place
from sushi_lang.semantics.typesys import FunctionType, ReferenceType, Type, deref_type

#: The steps from a parameter to a part of it: a field, a variant, or None for a `Deref`.
Path: TypeAlias = tuple[int | str | None, ...]
#: The index of an argument, and the part of it that the callee destroys.
Effect: TypeAlias = tuple[int, Path]

#: The most steps of a path. A recursive function over a recursive type has no longest path,
#: so a longer one ends here: it names the holder, which holds more than the function destroys.
MAX_STEPS = 8


@dataclass(frozen=True, slots=True)
class Contract:
    """A perk method, by the perk that declares it: what a body implements, and what a call
    through a constraint asks."""
    perk: str
    method: str


@dataclass(frozen=True, slots=True)
class Named:
    """A call of a declared function: its symbol, and in the check of a template the unit and
    the written name of the declaration, whose template can be the only body."""
    symbol: str
    unit: Optional[str] = None
    name: Optional[str] = None


@dataclass(frozen=True, slots=True)
class Value:
    """A call through a function value of the type. In the check of a template, the function
    values of the templates count too."""
    type: str
    in_template: bool


Question: TypeAlias = Named | Contract | Value
_QUESTIONS: dict[str, type] = {cls.__name__: cls for cls in (Named, Contract, Value)}


@dataclass(slots=True)
class _Known:
    """One function of the summary. `function` is None for a function of a reused unit."""
    unit: str
    in_template: bool
    function: Optional[SlirFunction] = None
    implements: Optional[Contract] = None
    written: Optional[str] = None
    questions: tuple[Question, ...] = ()
    #: Whether the body destroys a place itself.
    destroys: bool = False


@dataclass(slots=True)
class DestroySummary:
    """The answers of the whole program. `add`, `add_value` and `add_record` fill it, then
    `settle` finds the fixed point."""
    name: ClassVar[str] = "destroys"
    known: dict[str, _Known] = field(default_factory=dict)
    values: dict[str, dict[str, bool]] = field(default_factory=dict)
    value_units: set[tuple[str, str, str]] = field(default_factory=set)
    effects: dict[str, frozenset[Effect]] = field(default_factory=dict)
    _by_name: dict[tuple[Optional[str], str], list[str]] = field(
        default_factory=lambda: defaultdict(list))
    _by_contract: dict[Contract, list[str]] = field(default_factory=lambda: defaultdict(list))

    # -- the facts -----------------------------------------------------------------------

    def add(self, function: SlirFunction, implements: Optional[Contract] = None,
            written: Optional[str] = None) -> None:
        """A function of the program, with each function that lowering cut from its lambdas.
        `implements` is the perk method that it implements, and `written` the name that a
        call in a template has for it (`Direct.template`), when it is a template."""
        for each in (function, *function.lifted):
            asked = tuple(dict.fromkeys(q for call in _calls(each)
                                        if (q := _question(each, call)) is not None))
            own = each is function
            self._enter(_key(each), _Known(
                each.unit, each.check_only, each, implements if own else None,
                written if own else None, asked,
                any(destroyed_by(call, no_destroy) for call in _calls(each)
                    if isinstance(call, st.Call))))
        for each in (function, *function.lifted):
            for ty, symbol in _function_values(each):
                self.add_value(ty, symbol, each.unit, each.check_only)

    def add_value(self, ty: Optional[Type], symbol: str, unit: str,
                  in_template: bool = False) -> None:
        """A place of `unit` where the program takes the value of the function `symbol`, at
        the type `ty`."""
        if not isinstance(ty, FunctionType) or not any(
                isinstance(each, ReferenceType) and each.is_poke() for each in ty.param_types):
            return
        inner = _template_key(unit, symbol)
        key = inner if in_template and inner in self.known else symbol
        held = self.values.setdefault(str(ty), {})
        held[key] = held.get(key, True) and in_template
        self.value_units.add((unit, str(ty), key))

    def _enter(self, key: str, known: _Known) -> None:
        self.known[key] = known
        if known.implements is not None:
            self._by_contract[known.implements].append(key)
        if known.written is not None:
            self._by_name[(known.unit, known.written)].append(key)
            if known.implements is not None:
                # A perk method has one implementation for a type, and its call no unit.
                self._by_name[(None, known.written)].append(key)

    # -- the fixed point -----------------------------------------------------------------

    def settle(self) -> None:
        """Carry each answer from a function to each function that can call it."""
        callers: dict[str, set[str]] = defaultdict(set)
        for key, known in self.known.items():
            for question in known.questions:
                for target in self._targets(question):
                    callers[target].add(key)
        work = [key for key, known in self.known.items() if known.destroys]
        work += [caller for key, found in self.effects.items() if found
                 for caller in callers[key]]
        while work:
            key = work.pop()
            function = self.known[key].function
            if function is None:
                continue
            found = frozenset(
                effect for place in destroyed_at_return(function, self.destroys_in(function))
                if (effect := _effect(function, place)) is not None)
            if found != self.effects.get(key, frozenset()):
                self.effects[key] = found
                work.extend(callers[key])

    def _targets(self, question: Question) -> list[str]:
        if isinstance(question, Value):
            return [key for key, in_template in self.values.get(question.type, {}).items()
                    if question.in_template or not in_template]
        if isinstance(question, Contract):
            return self._by_contract.get(question, [])
        named = [] if question.name is None else self._by_name.get(
            (question.unit, question.name), [])
        return [question.symbol, *named]

    # -- the answers ---------------------------------------------------------------------

    def answer(self, question: Question) -> frozenset[Effect]:
        return frozenset(effect for key in self._targets(question)
                         for effect in self.effects.get(key, ()))

    def destroys_in(self, function: SlirFunction) -> Destroys:
        """The places that the callee of a call of `function` destroys, as the call names
        them, in one fixed order."""
        def destroys(node: st.Call | st.Assign) -> tuple[p.Place, ...]:
            question = _question(function, node)
            if question is None:
                return ()
            operands = _arguments(node)
            return tuple(_part(operand.place, path)
                         for index, path in sorted(self.answer(question), key=repr)
                         if index < len(operands)
                         and isinstance(operand := operands[index], (p.Copy, p.Move)))
        return destroys

    # -- the record of a reused unit -------------------------------------------------------

    def record_of(self, unit: str) -> dict[str, Any]:
        """What a later build needs of `unit` when it reuses it, as JSON."""
        mine = {key: known for key, known in self.known.items() if known.unit == unit}
        asked = {q for known in mine.values() for q in known.questions
                 if not (isinstance(q, Named) and q.symbol in mine)}
        return {
            "functions": [
                [key, known.in_template, known.implements and astuple(known.implements),
                 known.written, _plain(self.effects[key])]
                for key, known in sorted(mine.items()) if self.effects.get(key)],
            "values": sorted([ty, key, self.values[ty][key]]
                             for home, ty, key in self.value_units if home == unit),
            "asked": [[[type(q).__name__, *astuple(q)], _plain(self.answer(q))]
                      for q in sorted(asked, key=repr)]}

    def add_record(self, unit: str, record: dict[str, Any]) -> None:
        for key, in_template, implements, written, effects in record["functions"]:
            self._enter(key, _Known(unit, in_template, None,
                                    Contract(*implements) if implements else None, written))
            self.effects[key] = _effects(effects)
        for ty, key, in_template in record["values"]:
            held = self.values.setdefault(ty, {})
            held[key] = held.get(key, True) and in_template

    def changed_for(self, _unit: str, record: dict[str, Any]) -> bool:
        """Whether a question of the record has another answer in this program."""
        return any(self.answer(_QUESTIONS[kind](*parts)) != _effects(answer)
                   for (kind, *parts), answer in record["asked"])


def _plain(effects: Iterable[Effect]) -> list[list[Any]]:
    return sorted(([index, list(path)] for index, path in effects), key=repr)


def _effects(plain: Iterable[list[Any]]) -> frozenset[Effect]:
    return frozenset((index, tuple(path)) for index, path in plain)


def _template_key(unit: str, name: str) -> str:
    return f"template {unit}::{name}"


def _key(function: SlirFunction) -> str:
    """The symbol of a function of the program. The SLIR of a template body has no symbol in
    a module, so it has a key of its own."""
    return (_template_key(function.unit, function.symbol) if function.check_only
            else function.symbol)


def _calls(function: SlirFunction) -> Iterator[st.Call | st.Assign]:
    """Each call, and each iterator over a `next()` that the program declares."""
    for block in function.blocks:
        for stmt in block.statements:
            if isinstance(stmt, st.Call) or next_of(stmt) is not None:
                yield stmt  # type: ignore[misc]


def _arguments(node: st.Call | st.Assign) -> tuple[p.Operand, ...]:
    if isinstance(node, st.Call):
        return tuple(operand for operand, _ in node.args)
    return node.rvalue.parts if isinstance(node.rvalue, r.Aggregate) else ()


def _question(function: SlirFunction, node: st.Call | st.Assign) -> Optional[Question]:
    """What a call of `function` asks: None for a call that can destroy no argument."""
    if isinstance(node, st.Assign):
        symbol = next_of(node)
        return None if symbol is None else Named(symbol)
    if not any(convention is Convention.INOUT for _, convention in node.args):
        return None
    callee = node.callee
    if isinstance(callee, st.Direct):
        if callee.perk is not None:
            return Contract(callee.perk, callee.name.rpartition(".")[2])
        return Named(callee.symbol, *(callee.template or ()))
    if isinstance(callee, st.Indirect) and isinstance(callee.operand, (p.Copy, p.Move)):
        ty = type_of_place(function, callee.operand.place)
        held = None if ty is None else deref_type(ty)
        if isinstance(held, FunctionType):
            return Value(str(held), function.check_only)
    return None


def _function_values(function: SlirFunction) -> Iterator[tuple[Type, str]]:
    """Each function whose value a statement of `function` takes, with the type of the
    value."""
    for block in function.blocks:
        for stmt in block.statements:
            if isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Aggregate) \
                    and isinstance(stmt.rvalue.kind, r.AggClosure):
                target = stmt.rvalue.parts[0]
                if isinstance(target, p.Const) and isinstance(target.constant, k.FnRef):
                    yield stmt.rvalue.kind.ty, target.constant.symbol
            for part in st.operands_of(stmt):
                if isinstance(part, p.Const):
                    yield from _in_constant(part.constant)


def _in_constant(constant: k.Constant) -> Iterator[tuple[Type, str]]:
    for part in constant.parts if isinstance(constant, k.Aggregate) else ():
        if isinstance(part, k.FnRef):
            yield constant.ty, part.symbol  # type: ignore[union-attr]
        else:
            yield from _in_constant(part)


def _effect(function: SlirFunction, place: p.Place) -> Optional[Effect]:
    """`place` of a parameter as an effect: the index counts the arguments of a call, which
    has no argument for the environment of a lambda."""
    params = [local for local, _ in function.params if local != function.environment]
    root, *steps = p.with_bases(place)[::-1]
    if not isinstance(root, p.Local) or root.id not in params:
        return None
    path = tuple(step.index if isinstance(step, p.Field)
                 else step.variant if isinstance(step, p.Downcast) else None for step in steps)
    return params.index(root.id), path[:MAX_STEPS]


def _part(place: p.Place, path: Path) -> p.Place:
    for step in path:
        place = (p.Deref(place) if step is None else p.Downcast(place, step)
                 if isinstance(step, str) else p.Field(place, step))
    return place
