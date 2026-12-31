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
from typing import Callable, Iterator, Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.borrowck.touches import (
    Addresses, address_defs, places_of, through)
from sushi_lang.semantics.slir.function import SlirFunction

#: The places that the callee of a call destroys, or that the `next()` of an iterator that
#: the statement makes destroys, by the summary of the callee (`summary.py`).
Destroys: TypeAlias = Callable[[st.Call | st.Assign], tuple[p.Place, ...]]


class Lasting(enum.Enum):
    """Why the check cannot follow a place to the end of its life, for the text of CE2450."""
    ELEMENT = "element"
    CAPTURE = "capture"
    UNIT_VAR = "unit var"
    ITERATOR = "iterator"


@dataclass(frozen=True, slots=True)
class DestroyFault:
    """The `destroy` of `place` at `span`: a place that the check cannot follow (CE2450)."""
    span: Span
    place: p.Place
    why: Lasting


def no_destroy(_node: st.Call | st.Assign) -> tuple[p.Place, ...]:
    return ()


def next_of(stmt: st.SlirStatement) -> Optional[str]:
    """The symbol of the `next()` that the iterator of an `Iterator.new` calls, when `stmt`
    makes one."""
    if not isinstance(stmt, st.Assign) or not isinstance(stmt.rvalue, r.Aggregate):
        return None
    kind = stmt.rvalue.kind
    source = kind.source if isinstance(kind, r.AggIterator) else None
    return source.next_symbol if isinstance(source, r.IterNew) else None


def destroyed_by(call: st.Call, destroys: Destroys) -> tuple[p.Place, ...]:
    """Each place that `call` destroys, as the call names it: the receiver of a `destroy`, and
    what the summary of the callee gives."""
    own: tuple[p.Place, ...] = ()
    if call.args and (call.destroys_receiver or (
            isinstance(call.callee, st.Builtin)
            and getattr(call.callee.method, "name", None) == "destroy"
            and call.args[0][1] is Convention.INOUT)):
        receiver = call.args[0][0]
        own = (receiver.place,) if isinstance(receiver, p.Copy) else ()
    return tuple(dict.fromkeys((*own, *destroys(call))))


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
    return list(_faults(function, destroys, addresses))


def _faults(function: SlirFunction, destroys: Destroys,
            addresses: Addresses) -> Iterator[DestroyFault]:
    for block in function.blocks:
        for stmt in block.statements:
            if isinstance(stmt, st.Assign) and next_of(stmt) is not None:
                for place in destroys(stmt):
                    yield DestroyFault(stmt.span, place, Lasting.ITERATOR)
            if not isinstance(stmt, st.Call):
                continue
            for place in destroyed_by(stmt, destroys):
                why = lasts(place, addresses)
                if why is not None:
                    yield DestroyFault(stmt.span, place, why)
