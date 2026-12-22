"""The type algebra the borrow checker needs, answered from the collect pass's tables alone."""

from __future__ import annotations
from typing import TYPE_CHECKING, Collection, Optional

from sushi_lang.semantics.type_predicates import generic_base_of, is_instance_of
from sushi_lang.semantics.generics.types import GenericTypeRef, TypeParameter
from sushi_lang.semantics.drop_set import drop_type_names
from sushi_lang.semantics.ownership import TypeClass, type_class_of
from sushi_lang.semantics.type_walk import walk_named_types
from sushi_lang.semantics.typesys import (
    ArrayType,
    DynamicArrayType,
    EnumType,
    PointerType,
    ReferenceType,
    StructType,
    Type,
    UnknownType,
    deref_type,
    owns_resource,
)

from .state import BorrowState

if TYPE_CHECKING:
    from sushi_lang.semantics.tables import SymbolTables


def _generic_parts(ty: Optional[Type]) -> tuple[Optional[str], tuple]:
    """The base name and the type arguments of a generic instance, written or interned."""
    if isinstance(ty, GenericTypeRef):
        return ty.base_name, ty.type_args
    if isinstance(ty, StructType):
        return ty.generic_base, ty.generic_args or ()
    return None, ()


class TypeQueries:
    """Resolves and classifies types for the checker. Reads `tables`, nothing else."""

    def __init__(self, tables: SymbolTables) -> None:
        """Hold the collect pass's tables -- the sole authority for a named type's contents."""
        self.tables = tables

    def resolve_named(self, ty: Optional[Type]):
        """Resolve an `UnknownType` or a `GenericTypeRef` against the struct/enum tables.

        A `GenericTypeRef` spells its own interned name, so the monomorphized type IS
        reachable by lookup -- and it has to be. A `let Result@(i32[], StdError) r`
        keeps the ref as its declared type, and an unresolved ref answers PLAIN: this
        pass would then classify a Result holding a dynamic array as owning nothing,
        while the backend, which resolves it, classifies it MOVE. That disagreement is
        a use after move with no diagnostic in front of it.
        """
        if not isinstance(ty, (UnknownType, GenericTypeRef)):
            return ty
        name = ty.name if isinstance(ty, UnknownType) else str(ty)
        return (self.tables.structs.by_name.get(name)
                or self.tables.enums.by_name.get(name)
                or ty)

    def variant_payload_types(self, enum_type: Optional[Type],
                             variant_name: str) -> tuple:
        """The associated types of `variant_name`, or () when the enum is not resolved."""
        resolved = self.resolve_named(enum_type)
        if not isinstance(resolved, EnumType):
            return ()
        variant = resolved.get_variant(variant_name)
        return tuple(variant.associated_types) if variant is not None else ()

    def tuple_element_types(self, tuple_type: Optional[Type]) -> tuple:
        """The element types of a tuple, or () when the type is not a resolved tuple."""
        from sushi_lang.semantics.generics.tuples import is_tuple_type, tuple_elements

        resolved = self.resolve_named(tuple_type)
        return tuple_elements(resolved) if is_tuple_type(resolved) else ()

    def own_payload(self, ty: Optional[Type]) -> Optional[Type]:
        """The `T` inside an `Own@(T)`, for an OwnPattern's inner binding."""
        ty = self.resolve_named(ty)
        if isinstance(ty, GenericTypeRef) and ty.base_name == "Own" and ty.type_args:
            return ty.type_args[0]
        if isinstance(ty, StructType) and is_instance_of(ty, "Own") and ty.fields:
            value_field = ty.fields[0][1]
            if isinstance(value_field, PointerType):
                return value_field.pointee_type
        return None

    def element_type(self, ty: Optional[Type]) -> Optional[Type]:
        """What a `.get()` on a receiver of type `ty` reads out."""
        ty = self.resolve_named(ty)
        if isinstance(ty, ReferenceType):
            ty = self.resolve_named(ty.referenced_type)
        if isinstance(ty, (DynamicArrayType, ArrayType)):
            return ty.base_type
        base, args = _generic_parts(ty)
        if base == "List" and args:
            return args[0]
        if base == "HashMap" and len(args) == 2:
            return args[1]
        return self.own_payload(ty)

    @property
    def drops(self) -> frozenset:
        """The type names that implement `Drop`, read from the perk table."""
        return drop_type_names(self.tables.perk_impls)

    def type_class(self, ty: Optional[Type]) -> TypeClass:
        """Classify a type as PLAIN or MOVE, resolving named types first."""
        return type_class_of(ty, self.drops, self.resolve_named)

    def owns_in_a_copy(self, ty: Optional[Type], plain: Collection[TypeParameter]) -> bool:
        """Can `ty` own a resource in a copy with a plain type for each type parameter of
        `plain`, and a type that owns for each other one? A `Drop` of one instance counts."""
        dropped = {generic_base_of(self.resolve_named(UnknownType(name))) for name in self.drops}
        return self._owns(ty, plain, dropped - {None})

    def params_to_own(self, ty: Optional[Type]) -> Optional[frozenset[TypeParameter]]:
        """The type parameters that decide whether `ty` owns a resource: it owns when one of
        them does. None when it owns in every copy."""
        dropped = {template.base_type_name for template in self.tables.generic_perk_impls.held()
                   if template.impl.perk_name == "Drop"}
        held = {param for param in walk_named_types(ty, resolve=self.resolve_named)
                if isinstance(param, TypeParameter)}
        if self._owns(ty, held, dropped):
            return None
        return frozenset(param for param in held if self._owns(ty, held - {param}, dropped))

    def _owns(self, ty: Optional[Type], plain: Collection[TypeParameter],
              dropped: Collection[str]) -> bool:
        """Does `ty` own a resource, when each instance of a generic of `dropped` has a `Drop`?"""
        instances = {name for table in (self.tables.structs, self.tables.enums)
                     for name, held in table.by_name.items()
                     if generic_base_of(held) in dropped} if dropped else set()
        return owns_resource(deref_type(ty), self.drops | instances, self.resolve_named,
                             opaque_owns=lambda param: param not in plain)

    def type_class_of_source(self, state: Optional[BorrowState],
                             ty: Optional[Type]) -> TypeClass:
        """Classify the SOURCE of a consuming use, applying option B."""
        if state is not None and state.owns_no_heap:
            return TypeClass.PLAIN
        return self.type_class(ty)
