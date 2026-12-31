"""What a call destroys, and the places that no `destroy` can name (docs/design/ir.md 8.13).

A `destroy` ends the value of a place. `moves.py` keeps the place until a rebind and refuses
each later use, so the check must follow the place to the end of its life. It cannot follow
four kinds, and the `destroy` itself is CE2450 there (`check_destroys`): an element of a
container, whose index is not always known; a captured value, which the next call of the
lambda reads; a part of a unit `var`, which each function can read; and a part of the state
of an `Iterator.new`, which the next `next()` reads.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Callable, Iterator, Mapping, Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.touches import (
    Addresses, address_defs, places_of, through)
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.rows import none, row_of


class Lasting(enum.Enum):
    """Why the check cannot follow a place to the end of its life, for the text of CE2450."""
    ELEMENT = "element"
    CAPTURE = "capture"
    UNIT_VAR = "unit var"
    ITERATOR = "iterator"


@dataclass(frozen=True, slots=True)
class CallSite:
    """A call that a statement makes, or the `next()` that the iterator of the statement
    calls later (`callee` is then the `IterNew`, and `lasting` is `ITERATOR`)."""
    callee: st.SlirCallee | r.IterNew
    args: tuple[tuple[p.Operand, Convention], ...]
    span: Span
    #: Whether the call is a built-in `destroy` of its receiver. The summary answers for a
    #: method of the program, also for one named `destroy`.
    ends_receiver: bool = False
    lasting: Optional[Lasting] = None


#: The places that the callee of a call destroys, by its summary (`summary.py`).
Destroys: TypeAlias = Callable[[CallSite], tuple[p.Place, ...]]



@dataclass(frozen=True, slots=True)
class Declared:
    """Where the source declares a function. `name` is None for a lambda."""
    name: Optional[str]
    span: Optional[Span]
    filename: Optional[str]


@dataclass(frozen=True, slots=True)
class Destroyer:
    """A function that a call through a function value of the type `type` can reach, and that
    destroys the argument, or a part of it (`part`)."""
    type: str
    declared: Declared
    part: bool


#: The function that can destroy the place, as the call names it: None for a call whose one
#: target is known.
Destroyers: TypeAlias = Callable[[CallSite, p.Place], Optional[Destroyer]]


@dataclass(frozen=True, slots=True)
class DestroyFault:
    """The `destroy` of `place` at `span`: a place that the check cannot follow (CE2450)."""
    span: Span
    place: p.Place
    why: Lasting


def no_destroyer(_site: CallSite, _place: p.Place) -> Optional[Destroyer]:
    return None


def no_destroy(_site: CallSite) -> tuple[p.Place, ...]:
    return ()


def call_of(node: st.SlirStatement | tm.SlirTerminator) -> Optional[CallSite]:
    """The call that `node` makes, or None."""
    return row_of(CALLS, node, "calls")(node)


def calls_of(function: SlirFunction) -> Iterator[CallSite]:
    """Each call of `function`, in the order of the blocks."""
    for block in function.blocks:
        for node in (*block.statements, block.terminator):
            site = call_of(node)
            if site is not None:
                yield site


def _of_call(call: st.Call) -> CallSite:
    ends = (bool(call.args) and isinstance(call.callee, st.Builtin)
            and getattr(call.callee.method, "name", None) == "destroy"
            and call.args[0][1] is Convention.INOUT)
    return CallSite(call.callee, call.args, call.span, ends_receiver=ends)


def _of_iterator(stmt: st.Assign) -> Optional[CallSite]:
    value = stmt.rvalue
    if (not isinstance(value, r.Aggregate) or not isinstance(value.kind, r.AggIterator)
            or not isinstance(value.kind.source, r.IterNew)):
        return None
    source = value.kind.source
    return CallSite(source, tuple((part, source.receiver) for part in value.parts),
                    stmt.span, lasting=Lasting.ITERATOR)


#: The row of each class in `call_of`.
CALLS: Mapping[type, Callable[..., Optional[CallSite]]] = {
    st.Assign: _of_iterator, st.Call: _of_call, st.Drop: none, st.DropIfSet: none,
    st.BeginBorrow: none, st.StorageLive: none, st.StorageDead: none,
    tm.Goto: none, tm.SwitchInt: none, tm.Choice: none, tm.Return: none, tm.Trap: none,
    tm.Unreachable: none,
}


def destroyed_by(site: CallSite, destroys: Destroys) -> tuple[p.Place, ...]:
    """Each place that the call destroys, as the call names it: the receiver of a
    built-in `destroy`, and what the summary of the callee gives."""
    receiver = site.args[0][0] if site.ends_receiver else None
    own = (receiver.place,) if isinstance(receiver, p.Copy) else ()
    return tuple(dict.fromkeys((*own, *destroys(site))))


def lasts(place: p.Place, addresses: Addresses) -> Optional[Lasting]:
    """Why `place`, or a place that it names through a reference, is one that the check
    cannot follow. None for a place of the function itself."""
    for each in (place, *through(place, addresses)):
        if p.in_an_element(each):
            return Lasting.ELEMENT
        root = p.root_of(each)
        if isinstance(root, p.Capture):
            return Lasting.CAPTURE
        if isinstance(root, p.Global) and each != root:
            return Lasting.UNIT_VAR
    return None


def check_destroys(function: SlirFunction, destroys: Destroys = no_destroy
                   ) -> list[DestroyFault]:
    """Each `destroy` of `function` of a place that the check cannot follow, in the order of
    the blocks."""
    addresses = places_of(address_defs(function).values())
    return [DestroyFault(site.span, place, why) for site in calls_of(function)
            for place in destroyed_by(site, destroys)
            if (why := site.lasting or lasts(place, addresses)) is not None]
