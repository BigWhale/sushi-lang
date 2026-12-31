"""The type of a SLIR place, and what the drop of a value of that type runs."""
from __future__ import annotations

from typing import TYPE_CHECKING, AbstractSet, Any, Callable, Optional, TypeAlias

from sushi_lang.semantics.generics.list import parse_list_types
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.typesys import (
    ArrayType, DynamicArrayType, EnumType, PointerType, ReferenceType, StructType, Type,
    deref_type)

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.lower import Lowering

#: What holds the locals of a place: a finished function, or the lowering of one.
HasLocals: TypeAlias = "SlirFunction | Lowering"


def is_inline(function: HasLocals, place: p.Place) -> bool:
    """Whether `place` is in the storage of its root local: each step is a field, a payload,
    or an element of a fixed array."""
    return isinstance(p.root_of(place), p.Local) and all(
        isinstance(type_of_place(function, each.base), ArrayType)
        if isinstance(each, p.Index) else not isinstance(each, p.Deref)
        for each in p.with_bases(place))


def type_of_place(function: HasLocals, place: p.Place,
                  tables: Any = None) -> Optional[Type]:
    """The type of each kind of place: a local, a `var`, a field or a captured value, an
    element of an array, the payload of a variant, and the value behind a pointer, a
    reference or an address local (whose type is the type of its place), also a part of
    it. An element of a `List@(T)` has a type only with the `tables` of the program (what
    `parse_list_types` reads). None when the type is not known: a caller with no tables then
    assumes the worst."""
    if isinstance(place, p.Local):
        return function.locals[place.id.index].ty
    if isinstance(place, (p.Global, p.Static)):
        return place.ty
    if isinstance(place, p.Field) and isinstance(place.base, p.Downcast):
        enum = type_of_place(function, place.base.base, tables)
        variant = next((each for each in getattr(enum, "variants", ())
                        if each.name == place.base.variant), None)
        types = variant.associated_types if variant is not None else ()
        return types[place.index] if 0 <= place.index < len(types) else None
    base = type_of_place(function, place.base, tables) if isinstance(
        place, (p.Field, p.Index, p.Deref)) else None
    if isinstance(place, (p.Field, p.Index)) and isinstance(base, ReferenceType):
        base = base.referenced_type
    if isinstance(place, p.Field):
        fields = base.fields if isinstance(base, StructType) else ()
        return fields[place.index][1] if 0 <= place.index < len(fields) else None
    if isinstance(place, p.Index):
        if tables is not None and isinstance(base, StructType):
            return parse_list_types(base, tables)
        return base.base_type if isinstance(base, (ArrayType, DynamicArrayType)) else None
    if isinstance(place, p.Deref):
        if isinstance(base, ReferenceType):
            return base.referenced_type
        return base.pointee_type if isinstance(base, PointerType) else base
    return None


def runs_a_drop(function: SlirFunction, drops: AbstractSet[str]) -> Callable[[p.Place], bool]:
    """Whether the drop of the value of a place runs a `drop()` that the program declares for
    the type of that value itself (the `Drop` perk)."""
    def runs(place: p.Place) -> bool:
        ty = type_of_place(function, place)
        held = None if ty is None else deref_type(ty)
        return isinstance(held, (StructType, EnumType)) and held.name in drops
    return runs
