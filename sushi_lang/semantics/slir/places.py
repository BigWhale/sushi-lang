"""The SLIR places and operands (docs/design/ir.md 8.4).

A place is storage: a local, a unit-level `var`, the read-only home of a constant, or a
projection of a place. An operand reads a place or holds a constant. `Copy` and `Move` are
the answer of the `borrow` pass (`classify()` runs one time there), and lowering writes that
answer into the operand.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Optional, TypeAlias

from sushi_lang.internals.report import Span
from sushi_lang.semantics.slir.constants import Constant, Str
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.typesys import Type


@dataclass(frozen=True, slots=True)
class Local:
    id: LocalId


@dataclass(frozen=True, slots=True)
class Global:
    """A unit-level `var`, and its declared type. It is never moved out of
    (docs/design/unit-storage.md)."""
    symbol: str
    ty: Type


@dataclass(frozen=True, slots=True)
class Static:
    """The one read-only copy of the aggregate constant `constant` in the module, and its
    type. A read of a part of a constant reads it in place; nothing writes, moves or drops
    it (ir.md 8.4)."""
    constant: Constant
    ty: Type


@dataclass(frozen=True, slots=True)
class Field:
    base: Place
    index: int


@dataclass(frozen=True, slots=True)
class Capture(Field):
    """The slot `index` of the environment `base` of a function that lowering cut from a
    lambda (`Field(_1, k)`, ir.md 8.4)."""


@dataclass(frozen=True, slots=True)
class Index:
    base: Place
    index: Operand


@dataclass(frozen=True, slots=True)
class Downcast:
    """The enum in `base`, read as the variant `variant`: valid only under that variant."""
    base: Place
    variant: str


@dataclass(frozen=True, slots=True)
class Deref:
    base: Place


Place: TypeAlias = Local | Global | Static | Field | Capture | Index | Downcast | Deref


@dataclass(frozen=True, slots=True)
class Copy:
    """The value is plain, or the source is a borrow. `span` is where the source writes the
    operand, for a diagnostic only: it takes no part in the identity of the operand."""
    place: Place
    span: Optional[Span] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class Move:
    """Ownership goes to the reader; the source is dead after it. For a diagnostic only, and
    in no part of the identity of the operand: `span` is where the source writes the
    operand, `statement` the span of the source statement that holds it, and `method` the
    `nom self` method that takes it as its receiver."""
    place: Place
    span: Optional[Span] = field(default=None, compare=False)
    statement: Optional[Span] = field(default=None, compare=False)
    method: Optional[str] = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class Const:
    constant: Constant


Operand: TypeAlias = Copy | Move | Const


#: The index of a place that the check of a view reads (`borrowck/`) and that no code reads:
#: any element of a container, and any key of a map. The two are disjoint: a write of a value
#: slot of a map reaches no key (ir.md 8.6).
ANY_SLOT = Const(Str(b"[]"))
KEY_SLOT = Const(Str(b"[key]"))


def root_of(place: Place, *, keep_fields: bool = False) -> Place:
    """The local, the `var`, the constant or the capture that holds `place`. A capture is a
    place of its own: a borrow of one capture is no borrow of another. With `keep_fields`,
    the field place: the root and its fields, to the first step that is no field (an
    element, a downcast or a deref reads as any part of its base). A region keeps its owner
    as a field place (ir.md 8.6), as `borrow` keeps the field path of a change
    (`Place.fields` of the borrow pass)."""
    kept = place
    while isinstance(place, (Field, Index, Downcast, Deref)) and not isinstance(place, Capture):
        if not isinstance(place, Field):
            kept = place.base
        place = place.base
    return kept if keep_fields else place


def with_bases(place: Place) -> tuple[Place, ...]:
    """`place`, then each place that holds it, to its root."""
    found = [place]
    while isinstance(place, (Field, Index, Downcast, Deref)):
        place = place.base
        found.append(place)
    return tuple(found)


def within(outer: Place, place: Place) -> bool:
    """Whether `place` is `outer` or a projection of it."""
    return outer in with_bases(place)


def overlaps(one: Place, other: Place) -> bool:
    """Do `one` and `other` share storage: is one of them the other or a projection of it?
    A sibling field is no overlap."""
    return within(one, other) or within(other, one)


def rebased(place: Place, old: Place, new: Place) -> Place:
    """`place` with its base `old` replaced by `new`."""
    if place == old:
        return new
    if isinstance(place, (Field, Index, Downcast, Deref)):
        return replace(place, base=rebased(place.base, old, new))
    return place


def in_an_element(place: Place) -> bool:
    """Whether `place` is an element or a part of one: a view of the storage of its array."""
    if isinstance(place, Index):
        return True
    return isinstance(place, (Field, Downcast, Deref)) and in_an_element(place.base)


def locals_read(place: Place) -> tuple[LocalId, ...]:
    """The locals that a read of `place` reads: its root, and the local of each index."""
    if isinstance(place, Local):
        return (place.id,)
    if isinstance(place, (Global, Static)):
        return ()
    found = locals_read(place.base)
    if isinstance(place, Index) and isinstance(place.index, (Copy, Move)):
        found += locals_read(place.index.place)
    return found
