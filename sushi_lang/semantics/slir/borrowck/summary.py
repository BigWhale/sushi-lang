"""The destroy summary: which places a call destroys for its caller (docs/design/ir.md 8.13).

The answer for one function is the set of the places of its `poke` parameters (`self`
included) that a `destroy` ended on some path to a `return`, with no new value after it. The
dataflow of `moves.py` gives it, so a function that restores the place destroys nothing. The
functions are joined to a fixed point along the calls, over the SLIR of the whole program.

The key of a function is its symbol, so the name of another function changes no answer. A
call through a function value takes the union of the possible targets: each function whose
value the program takes at the type of the function value.

A call in the check of a template asks only when the template knows the one target. A method
of a type parameter, a method with no template of its own (a default body) and a function
value get no answer there: each copy of the template has a known target, and the check of the
copy reports the fault.

A reused unit has no SLIR. Its record (`semantics/unit_reuse.py`) holds the answers of its
functions, and each question that its bodies asked of the rest of the program with the answer
that they got. The unit cannot stay reused when an answer changed (`changed_for`).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import astuple, dataclass, field
from typing import Any, Callable, ClassVar, Iterable, Iterator, Mapping, Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.opaque import holds_opaque
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.destroys import (
    CallSite, Declared, Destroyer, Destroyers, Destroys, calls_of, destroyed_by, no_destroy)
from sushi_lang.semantics.slir.borrowck.moves import destroyed_at_return
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.place_types import type_of_place
from sushi_lang.semantics.slir.rows import none, row_of
from sushi_lang.semantics.typesys import FunctionType, ReferenceType, Type, deref_type

#: The steps from a parameter to a part of it: a field, a variant, or None for a `Deref`.
Path: TypeAlias = tuple[int | str | None, ...]
#: The index of an argument, and the part of it that the callee destroys.
Effect: TypeAlias = tuple[int, Path]
#: The unit and the name that a call in a template has for a template.
Written: TypeAlias = tuple[Optional[str], str]

#: The most steps of a path. A recursive function over a recursive type has no longest path,
#: so a longer one ends here: it names the holder, which holds more than the function destroys.
MAX_STEPS = 8


@dataclass(frozen=True, slots=True)
class Named:
    """A call of a declared function: its symbol, and in the check of a template the unit and
    the written name of the declaration, whose template can be the only body."""
    symbol: str
    unit: Optional[str] = None
    name: Optional[str] = None


@dataclass(frozen=True, slots=True)
class Value:
    """A call through a function value of the type."""
    type: str


Question: TypeAlias = Named | Value
_QUESTIONS: dict[str, type] = {cls.__name__: cls for cls in (Named, Value)}


@dataclass(slots=True)
class _Known:
    """One function of the summary. `function` is None for a function of a reused unit."""
    unit: str
    declared: Declared
    function: Optional[SlirFunction] = None
    written: Optional[Written] = None
    questions: tuple[Question, ...] = ()
    #: Whether the body destroys a place itself.
    destroys: bool = False


@dataclass(slots=True)
class DestroySummary:
    """The answers of the whole program. `add`, `add_value` and `add_record` fill it, then
    `settle` finds the fixed point."""
    name: ClassVar[str] = "destroys"
    known: dict[str, _Known] = field(default_factory=dict)
    #: The type of a function value, then each function whose value the program takes at it,
    #: with the units that take it.
    values: dict[str, dict[str, set[str]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(set)))
    effects: dict[str, frozenset[Effect]] = field(default_factory=dict)
    _by_name: dict[Written, list[str]] = field(default_factory=lambda: defaultdict(list))

    # -- the facts -----------------------------------------------------------------------

    def add(self, function: SlirFunction, written: Optional[Written] = None,
            filename: Optional[str] = None, name: Optional[str] = None) -> None:
        """A function of the program, with each function that lowering cut from its lambdas.
        `written` is what a call in a template has for it (`Direct.template`), when it is a
        template. `filename` is the file that declares it, and `name` its name
        for a diagnostic, when it is not the name of `function`."""
        for each in (function, *function.lifted):
            calls = tuple(calls_of(each))
            asked = tuple(dict.fromkeys(
                q for call in calls if (q := _question(each, call)) is not None))
            self._enter(_key(each), _Known(
                each.unit, Declared(None if each.environment is not None else name or each.name,
                                    each.loc, filename),
                each, written if each is function else None, asked,
                any(destroyed_by(call, no_destroy) for call in calls)))
            for ty, symbol in () if each.check_only else _function_values(each):
                self.add_value(ty, symbol, each.unit)

    def add_value(self, ty: Optional[Type], symbol: str, unit: str) -> None:
        """A place of `unit` where the program takes the value of the function `symbol`, at
        the type `ty`."""
        if isinstance(ty, FunctionType) and any(
                isinstance(each, ReferenceType) and each.is_poke() for each in ty.param_types):
            self.values[str(ty)][symbol].add(unit)

    def _enter(self, key: str, known: _Known) -> None:
        self.known[key] = known
        if known.written is not None:
            self._by_name[known.written].append(key)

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
            return list(self.values.get(question.type, ()))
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
        def destroys(site: CallSite) -> tuple[p.Place, ...]:
            question = _question(function, site)
            if question is None:
                return ()
            return tuple(place for effect in sorted(self.answer(question), key=repr)
                         if (place := _place_of(site, effect)) is not None)
        return destroys

    def destroyers_in(self, function: SlirFunction) -> Destroyers:
        """The function that a call of `function` through a function value can reach, and
        that destroys the place: the first one in the order of the symbols."""
        def destroyer(site: CallSite, place: p.Place) -> Optional[Destroyer]:
            question = _question(function, site)
            if not isinstance(question, Value) or not isinstance(site.callee, st.Indirect):
                return None
            ty = display_type(_type_of_value(function, site.callee))
            return next((Destroyer(ty, self.known[key].declared, bool(effect[1]))
                         for key in sorted(self._targets(question))
                         for effect in sorted(self.effects.get(key, ()), key=repr)
                         if _place_of(site, effect) == place), None)
        return destroyer

    # -- the record of a reused unit -------------------------------------------------------

    def record_of(self, unit: str) -> dict[str, Any]:
        """What a later build needs of `unit` when it reuses it, as JSON."""
        mine = {key: known for key, known in self.known.items() if known.unit == unit}
        asked = {q for known in mine.values() for q in known.questions
                 if not (isinstance(q, Named) and q.symbol in mine)}
        return {
            "functions": [[key, known.written, _plain(self.effects[key]),
                           _declared(known.declared)]
                          for key, known in sorted(mine.items()) if self.effects.get(key)],
            "values": sorted([ty, symbol] for ty, held in self.values.items()
                             for symbol, units in held.items() if unit in units),
            "asked": [[[type(q).__name__, *astuple(q)], _plain(self.answer(q))]
                      for q in sorted(asked, key=repr)]}

    def add_record(self, unit: str, record: dict[str, Any],
                   filename: Optional[str] = None) -> None:
        for key, written, effects, (name, span) in record["functions"]:
            self._enter(key, _Known(
                unit, Declared(name, Span(*span) if span else None, filename), None,
                tuple(written) if written else None))
            self.effects[key] = _effects(effects)
        for ty, symbol in record["values"]:
            self.values[ty][symbol].add(unit)

    def changed_for(self, _unit: str, record: dict[str, Any]) -> bool:
        """Whether a question of the record has another answer in this program."""
        return any(self.answer(_QUESTIONS[kind](*parts)) != _effects(answer)
                   for (kind, *parts), answer in record["asked"])


def _plain(effects: Iterable[Effect]) -> list[list[Any]]:
    return sorted(([index, list(path)] for index, path in effects), key=repr)


def _effects(plain: Iterable[list[Any]]) -> frozenset[Effect]:
    return frozenset((index, tuple(path)) for index, path in plain)


def _declared(declared: Declared) -> list[Any]:
    """The name and the span of a function of a record. The file is the file of the unit,
    which another build can hold at another path."""
    span = declared.span
    return [declared.name,
            span and [span.line, span.col, span.end_line, span.end_col]]


def _key(function: SlirFunction) -> str:
    """The symbol of a function of the program. The SLIR of a template body has no symbol in
    a module, so it has a key of its own."""
    return (f"template {function.unit}::{function.symbol}" if function.check_only
            else function.symbol)


def _question(function: SlirFunction, site: CallSite) -> Optional[Question]:
    """What a call of `function` asks: None for a call that can destroy no argument, and for
    a call of a template body whose target only a copy knows."""
    if not any(convention is Convention.INOUT for _, convention in site.args):
        return None
    return row_of(ASKS, site.callee, "questions")(function, site.callee)


def _of_direct(function: SlirFunction, callee: st.Direct) -> Optional[Question]:
    if function.check_only and callee.template is None:
        return None
    return Named(callee.symbol, *(callee.template or ()))


def _of_value(function: SlirFunction, callee: st.Indirect) -> Optional[Question]:
    held = None if function.check_only else _type_of_value(function, callee)
    return Value(str(held)) if isinstance(held, FunctionType) else None


def _type_of_value(function: SlirFunction, callee: st.Indirect) -> Optional[Type]:
    ty = (type_of_place(function, callee.operand.place)
          if isinstance(callee.operand, (p.Copy, p.Move)) else None)
    return None if ty is None else deref_type(ty)


def _of_next(function: SlirFunction, source: r.IterNew) -> Optional[Question]:
    if function.check_only and holds_opaque(source.value):
        return None
    return Named(source.next_symbol)


#: What a callee asks, by its class. A built-in method answers for itself (`destroyed_by`).
ASKS: Mapping[type, Callable[..., Optional[Question]]] = {
    st.Direct: _of_direct, st.Indirect: _of_value, st.Builtin: none, r.IterNew: _of_next,
}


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


def _place_of(site: CallSite, effect: Effect) -> Optional[p.Place]:
    """The place that `effect` names at the call `site`, or None for an argument that has
    no place."""
    index, path = effect
    operand = site.args[index][0] if index < len(site.args) else None
    return _part(operand.place, path) if isinstance(operand, (p.Copy, p.Move)) else None


def _part(place: p.Place, path: Path) -> p.Place:
    for step in path:
        place = (p.Deref(place) if step is None else p.Downcast(place, step)
                 if isinstance(step, str) else p.Field(place, step))
    return place
