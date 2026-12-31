"""`Iterator@(T)`: the item mode, and the one type that a plain item makes.

The compiler's own type, as `HashMap@(K, V)` is (docs/design/iteration.md). The item is
OWNED (`Iterator@(T)`) or LENT (`Iterator@(peek T)`); a tuple item takes the mode per
element (`Iterator@((i64, peek string))`). `IteratorType.peeks` holds the mode, and
`IteratorType.element_type` holds the value type with no `peek` in it.

Three directions, one module: a WRITTEN item to the type (`iterator_of`, the AST builder
and the manifest reader), the type back to its written item (`written_item`, the interned
name and the display), and the identity rule for a plain item (`settle_item_modes`).
"""
from __future__ import annotations

from dataclasses import replace
from types import MappingProxyType
from typing import AbstractSet, Any, Callable, Dict, Mapping, Optional, Tuple, cast

from sushi_lang.semantics.generics.tuples import is_tuple_type, tuple_elements, tuple_ref
from sushi_lang.semantics.typesys import BorrowMode, IteratorType, ReferenceType, Type, deref_type

ITERATOR_BASE = "Iterator"

# The built-in producers of an iterator over a container: `.iter()` on `T[]`, `T[N]` and
# `List@(T)`, and the four HashMap walks. Each answers `Iterator@(peek T)`.
CONTAINER_ITERATORS = frozenset({"iter", "keys", "values", "entries", "pairs"})

# The built-in families whose iterator methods are producers over a container.
_PRODUCER_FAMILIES = frozenset({"array", "list", "hashmap"})

# The built-in producers over the text of a string, with the count of their arguments:
# `chars()` answers `Iterator@(char)`, and `split(d)`, `lines()` and `split_whitespace()`
# answer `Iterator@(peek string)`, each item a view of the text.
TEXT_ITERATORS: Mapping[str, int] = MappingProxyType({
    "chars": 0, "split": 1, "lines": 0, "split_whitespace": 0})

# The text producer that takes a delimiter: its state holds the delimiter too.
SPLIT = "split"


def _receiver_key(name: str) -> str:
    """The key of the receiver of a copy in a substitution. A `@` is in no parameter name."""
    return f"{ITERATOR_BASE}@({name})"


def receiver_entry(template: Any, receiver: Any) -> Dict[str, Type]:
    """The receiver of a copy of an `extend@(T) Iterator@(T)` template, under the key that
    a written `Iterator@(T)` of the copy reads (`written_receiver`). Empty for any other
    template or receiver.

    `T` is the value type of the item in each mode (docs/design/iteration.md, ruling 13),
    so a written `Iterator@(T)` with no mode has owned items. A binding of `self` is the
    one place where it names `self`, its item mode included (#1657). An
    `Iterator@(peek T)` template names its mode itself.
    """
    shape = getattr(getattr(template, "decl", None), "target_shape", None)
    if (shape is None or shape.lends or not shape.param_names
            or not isinstance(receiver, IteratorType) or not receiver.peeks):
        return {}
    return {_receiver_key(shape.param_names[0]): receiver}


def written_receiver(ty: Any, value: Any, substitution: Mapping[str, Any]) -> Optional[Type]:
    """The receiver of a copy (`receiver_entry`) for a written `Iterator@(T)` with no mode that
    is the type of a binding of `self`, or None.

    Only there does the written type name the receiver: `let peek Iterator@(T) c = self`
    (#1657). In any other place a written `Iterator@(T)` keeps `T`, so it can hold an
    iterator with owned items (`self.clone_each()`) also in a copy for a lent receiver."""
    from sushi_lang.semantics.ast import Borrow, Name
    if isinstance(value, Borrow):
        value = value.expr
    if not (isinstance(value, Name) and value.id == "self"):
        return None
    if isinstance(ty, ReferenceType):
        held = written_receiver(ty.referenced_type, value, substitution)
        return None if held is None else replace(ty, referenced_type=held)
    if not isinstance(ty, IteratorType):
        return None
    name = getattr(ty.element_type, "name", None)
    if ty.peeks or not isinstance(name, str):
        return None
    return substitution.get(_receiver_key(name))


def produces_from_a_container(family: Optional[str], method: str, arity: int) -> bool:
    """Is a call of the built-in method `method` of `family`, with `arity` arguments, a
    producer over a container? Each stage that walks SHIR asks this one rule."""
    return arity == 0 and method in CONTAINER_ITERATORS and family in _PRODUCER_FAMILIES


def produces_from_a_text(family: Optional[str], method: str, arity: int) -> bool:
    """Is a call of the built-in method `method` of `family`, with `arity` arguments, a
    producer over the text of a string? Its walk is a walk of a value, never a direct
    walk."""
    return family == "string" and TEXT_ITERATORS.get(method) == arity


def produces_an_iterator(family: Optional[str], method: str, arity: int) -> bool:
    """Is the call a built-in producer: over a container or over a text?"""
    return (produces_from_a_container(family, method, arity)
            or produces_from_a_text(family, method, arity))


def is_lazy_adapter(family: Optional[str], method: str) -> bool:
    """Is a call of the built-in method `method` of `family` a lazy adapter (`it.map(f)`)?"""
    return family == "iterator" and method in LAZY_ADAPTERS


# The adapters of an iterator (#1228, docs/design/iteration.md): compiler code, no import.
# A LAZY adapter answers a new iterator over its receiver; a CONSUMER walks its receiver
# to the end at the call. Each takes its receiver with `nom self`.
LAZY_ADAPTERS = frozenset({"map", "filter", "enumerate", "zip", "clone_each", "take", "skip",
                           "step_by", "chain", "take_while", "flat_map"})
CONSUMERS = frozenset({"fold", "partition", "collect"})
ADAPTERS = LAZY_ADAPTERS | CONSUMERS

# The lazy adapters that take a count: an index position of any integer type (docs/adr/0001).
COUNTED_ADAPTERS = frozenset({"take", "skip", "step_by"})

# The lazy adapters that take a second iterator: its owners join the owners of the result.
TWO_SOURCE_ADAPTERS = frozenset({"zip", "chain"})

# The lazy adapters that pass each item through in the mode of the receiver.
PASSING_ADAPTERS = frozenset({"filter", "take", "skip", "step_by", "chain", "take_while"})

# `it.next()` reads one item: it moves the cursor of its receiver (`poke self`).
NEXT = "next"

# The built-in methods of the `Iterator` family: `it.clone()` and `it.next()` on a value,
# the adapters, and the static `Iterator.new(nom x)` on the type name. `new` takes its
# argument with `nom`.
ITERATOR_METHOD_ARITY: Mapping[str, int] = MappingProxyType({
    "clone": 0, NEXT: 0, "new": 1, "map": 1, "filter": 1, "enumerate": 0, "zip": 1,
    "clone_each": 0, "fold": 2, "partition": 1, "collect": 0, "take": 1, "skip": 1,
    "step_by": 1, "chain": 1, "take_while": 1, "flat_map": 1})


def _signatures() -> Mapping[str, Any]:
    """`next` and the adapters, each written as a generic extension of `Iterator@(T)` would
    be.

    `T` is the VALUE type of the item, with no `peek`: a function reads the item as a
    borrow, whatever its mode. Every function and every iterator argument is taken with
    `nom`. Each adapter takes its receiver with `nom self`, and `next` with `poke self`.
    The return type is not read from the row: the item mode of the answer follows the item
    mode of the receiver (`adapter_result`, `next_lends`).
    """
    from sushi_lang.semantics.generics.builtin_signatures import BuiltinParam, BuiltinSignature
    from sushi_lang.semantics.generics.types import TypeParameter
    from sushi_lang.semantics.param_modes import ParamMode
    from sushi_lang.semantics.typesys import BuiltinType, FunctionType

    item, out, acc = TypeParameter("T"), TypeParameter("U"), TypeParameter("A")

    def fn(params: Tuple[Type, ...], ret: Type) -> FunctionType:
        # Each item and the accumulator are borrows: the function reads them.
        return FunctionType(param_types=params, ok_type=ret, err_type=None,
                            param_modes=(ParamMode.BORROW,) * len(params))

    def row(params: Tuple[Any, ...] = (), type_params: Tuple[str, ...] = (),
            self_mode: str = "nom") -> Any:
        return BuiltinSignature(receiver_params=("T",), type_params=type_params,
                                params=params, ret_type=BuiltinType.BLANK, self_mode=self_mode)

    predicate = BuiltinParam("pred", fn((item,), BuiltinType.BOOL), is_nom=True)
    count = BuiltinParam("n", BuiltinType.I64)
    return MappingProxyType({
        NEXT: row(self_mode="poke"),
        "map": row((BuiltinParam("f", fn((item,), out), is_nom=True),), ("U",)),
        "filter": row((predicate,)),
        "enumerate": row(),
        "zip": row((BuiltinParam("other", IteratorType(element_type=out), is_nom=True),),
                   ("U",)),
        "clone_each": row(),
        "fold": row((BuiltinParam("init", acc, is_nom=True),
                     BuiltinParam("f", fn((acc, item), acc), is_nom=True)), ("A",)),
        "partition": row((predicate,)),
        "collect": row(),
        "take": row((count,)),
        "skip": row((count,)),
        "step_by": row((count,)),
        "chain": row((BuiltinParam("other", IteratorType(element_type=item), is_nom=True),)),
        "take_while": row((predicate,)),
        "flat_map": row((BuiltinParam("f", fn((item,), IteratorType(element_type=out)),
                                      is_nom=True),), ("U",)),
    })


ITERATOR_METHOD_SIGNATURES: Mapping[str, Any] = _signatures()


def iterator_method_modes() -> Any:
    """The parameter modes of the family (`BuiltinModes`): `new` takes `nom x`, and each
    adapter reads its modes from its signature row."""
    from sushi_lang.semantics.param_modes import BuiltinModes, ParamMode
    signed = BuiltinModes.from_signatures(ITERATOR_METHOD_SIGNATURES)
    rows = dict(signed.rows)
    rows["new"] = (ParamMode.NOM,)
    return BuiltinModes(rows=MappingProxyType(rows), nom_self=signed.nom_self)


def answers_an_iterator(ty: Any) -> bool:
    """Is `ty` an iterator, or a `Result` whose `Ok` is one (`peek Iterator@(T) | E`)? The
    answer of a `peek` return of such a type owns its value, and it borrows its sources."""
    from sushi_lang.semantics.generics.results import result_ok_err
    from sushi_lang.semantics.type_predicates import is_instance_of
    return isinstance(ty, IteratorType) or (is_instance_of(ty, "Result")
                                            and isinstance(result_ok_err(ty)[0], IteratorType))


def holds_an_iterator(ty: Any) -> bool:
    """Is `ty` an iterator, or a `Result` or a `Maybe` whose success payload is one?"""
    from sushi_lang.semantics.type_predicates import is_instance_of
    return answers_an_iterator(ty) or (
        is_instance_of(ty, "Maybe") and isinstance(ty.generic_args[0], IteratorType))


def lends_items(ty: Any) -> bool:
    """Is `ty`, under a reference, an iterator that lends a part of an item, or a `Result` of
    such an iterator?"""
    from sushi_lang.semantics.generics.results import result_ok_err
    held = deref_type(ty)
    if not answers_an_iterator(held):
        return False
    return lends_a_part(held if isinstance(held, IteratorType) else result_ok_err(held)[0])


def lent_whole(iterator: IteratorType) -> Optional[bool]:
    """Is the item lent as a whole? None for a tuple item whose parts differ in mode."""
    if not iterator.peeks:
        return False
    if all(iterator.peeks):
        return True
    return None


def next_lends(iterator: IteratorType, owns: Callable[[Type], bool]) -> Optional[bool]:
    """Does `next()` answer a view? True when the item lends a part and no owned part owns
    a resource: the answer borrows what the iterator walks. False for an owned item. None
    when an owned part owns beside a lent part: one `Maybe@(T)` cannot both own and lend."""
    if not lends_a_part(iterator):
        return False
    owned = (part for part, lent in zip(item_parts(iterator), iterator.peeks, strict=True)
             if not lent)
    return None if any(owns(part) for part in owned) else True


def lends_a_part(iterator: IteratorType) -> bool:
    """Does an item lend any part? `collect` and `partition` cannot keep such an item."""
    return any(iterator.peeks)


def enumerated(iterator: IteratorType) -> Optional[IteratorType]:
    """`enumerate`: `(i64, item)`, the item in its own mode, or None when that mode would
    stand deeper than one tuple element (a tuple item with parts of two modes)."""
    from sushi_lang.semantics.typesys import BuiltinType
    lent = lent_whole(iterator)
    if lent is None:
        return None
    return IteratorType(element_type=tuple_ref((BuiltinType.I64, iterator.element_type)),
                        peeks=(False, lent))


def zipped(left: IteratorType, right: IteratorType) -> Optional[IteratorType]:
    """`zip`: `(left item, right item)`, each side in its own mode, or None as for
    `enumerated`."""
    left_lent, right_lent = lent_whole(left), lent_whole(right)
    if left_lent is None or right_lent is None:
        return None
    return IteratorType(element_type=tuple_ref((left.element_type, right.element_type)),
                        peeks=(left_lent, right_lent))


def lent_iterator(item: Type) -> IteratorType:
    """`Iterator@(peek T)`: the type a built-in producer answers over items of `item`."""
    return iterator_of(_lent(item))

# A part of an item that names one of these is not concrete: its mode is decided at the
# instance, never in a template (the template does not know whether `T` owns).
_OPEN_KINDS = frozenset({"TypeParameter", "UnknownType", "GenericTypeRef", "TypePack"})


def iterator_of(item: Type, *, base_name: Optional[str] = None,
                namespace: Optional[str] = None) -> IteratorType:
    """The iterator over a WRITTEN item: a `peek` on the item, or on a tuple element.

    A lent tuple item lends each element, so a tuple item has one spelling. The caller
    has refused every other borrow: `poke`, and `peek` on a tuple written whole.
    """
    if isinstance(item, ReferenceType):
        if is_tuple_type(item.referenced_type):
            elements = tuple_elements(item.referenced_type)
            return IteratorType(element_type=item.referenced_type,
                                peeks=(True,) * len(elements),
                                base_name=base_name, namespace=namespace)
        return IteratorType(element_type=item.referenced_type, peeks=(True,),
                            base_name=base_name, namespace=namespace)
    if is_tuple_type(item):
        elements = tuple_elements(item)
        peeks = tuple(isinstance(element, ReferenceType) for element in elements)
        if any(peeks):
            values = (element.referenced_type if isinstance(element, ReferenceType)
                      else element for element in elements)
            return IteratorType(element_type=tuple_ref(values), peeks=peeks,
                                base_name=base_name, namespace=namespace)
    return IteratorType(element_type=item, base_name=base_name, namespace=namespace)


def written_item(iterator: IteratorType) -> Type:
    """The item as a program writes it: `peek string`, or `(i64, peek string)`."""
    if not iterator.peeks:
        return iterator.element_type
    if len(iterator.peeks) == 1:
        return _lent(iterator.element_type)
    return tuple_ref(_lent(part) if lent else part
                     for part, lent in zip(item_parts(iterator), iterator.peeks,
                                           strict=True))


def item_parts(iterator: IteratorType) -> Tuple[Type, ...]:
    """The parts the item mode describes: the item, or each element of a tuple item."""
    if len(iterator.peeks) > 1:
        return tuple_elements(iterator.element_type)
    return (iterator.element_type,)


def settle_item_modes(ty: Optional[Type], owns: Callable[[Type], bool]) -> Optional[Type]:
    """`ty` with every iterator in it in its one form: a lent part that owns nothing is owned.

    For a plain item `Iterator@(peek T)` and `Iterator@(T)` are one type. `owns` is the
    caller's `owns_resource`, with the program's `Drop` set and its resolver. A part that
    is not concrete keeps its mode, because only an instance knows what its `T` holds.
    """
    from sushi_lang.semantics.type_walk import map_named_types

    def settle(held: Type) -> Type:
        if not isinstance(held, IteratorType) or not held.peeks:
            return held
        peeks = tuple(lent and not (_is_concrete(part) and not owns(part))
                      for part, lent in zip(item_parts(held), held.peeks, strict=True))
        return held if peeks == held.peeks else replace(held, peeks=peeks)

    return map_named_types(ty, settle)


def item_owner(drops: Callable[[], AbstractSet[str]], structs: Mapping[str, Any],
               enums: Mapping[str, Any]) -> Callable[[Type], bool]:
    """Does a part of an item own a resource: `owns_resource` over the tables.

    `drops` reads the program's `Drop` set when it is asked, so one owner serves a pass
    that runs while the perk table still grows. The one builder of the answer for every
    caller of `settle_item_modes`.
    """
    from sushi_lang.semantics.type_resolution import resolve_unknown_type
    from sushi_lang.semantics.typesys import owns_resource

    def owns(part: Type) -> bool:
        return owns_resource(part, drops(), resolve=lambda held: resolve_unknown_type(
            held, cast(Dict[str, Any], structs), cast(Dict[str, Any], enums)))

    return owns


def install_item_owner(tables: Any) -> None:
    """Give the program's enum table the owner of an item, for the interning seams.

    An instance that holds an iterator is interned with its items in their one form
    (`settle_in_tables`), so `Maybe@(Iterator@(peek i32))` and `Maybe@(Iterator@(i32))`
    are one instance. The owner is carried on the table, as `EnumTable.derived` is,
    because those seams hold the table and nothing more.
    """
    from sushi_lang.semantics.drop_set import drop_type_names

    tables.enums.item_owner = item_owner(lambda: drop_type_names(tables.perk_impls),
                                         tables.structs.by_name, tables.enums.by_name)


def settle_in_tables(ty: Type, enum_table: Any) -> Type:
    """`ty` with its items in their one form, by the owner the table carries.

    A table with no owner (a scratch table, the stdlib build) leaves every mode as it is.
    """
    owner = getattr(enum_table, "item_owner", None)
    if owner is None:
        return ty
    settled = settle_item_modes(ty, owner)
    return ty if settled is None else settled


def _lent(part: Type) -> ReferenceType:
    return ReferenceType(referenced_type=part, mutability=BorrowMode.PEEK)


def _is_concrete(part: Type) -> bool:
    from sushi_lang.semantics.type_walk import walk_named_types

    return not any(type(held).__name__ in _OPEN_KINDS
                   for held in walk_named_types(part, through_declarations=False))
