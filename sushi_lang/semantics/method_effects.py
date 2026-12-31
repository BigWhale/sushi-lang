"""What a built-in container method does to its receiver and its arguments: ONE table.

The borrow pass reads it for CE2412, CE2408 and CE2430. The typecheck pass reads `mutates`
to refuse an in-place method on a constant (CE2096), and `consumes_args` for the convention
of an argument (`argument_conventions`). It sits outside both passes, so the typecheck pass
never imports the borrow pass. The module also holds the
partition of the method families by what a method does to its receiver, and the
convention of a receiver (`receiver_convention`, docs/design/ir.md 8.3): the borrow pass
and SLIR lowering read it.
"""

from __future__ import annotations
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.ffi_boundary import STRING_BYTE_VIEW_METHOD
from sushi_lang.semantics.generics.iterators import NEXT
from sushi_lang.semantics.param_modes import Convention

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.callee import BuiltinMethod


@dataclass(frozen=True)
class MethodEffect:
    """The borrow-pass facts about one built-in method name."""
    mutates: bool = False        # changes or releases what the receiver holds (CE2412, CE2408)
    moves_storage: bool = False  # can reallocate, shrink or free the receiver's storage (#956)
    consumes_args: bool = False  # stores each argument, so each is a consuming use
    bulk_writes: bool = False    # grows the receiver from a borrowed source (CE2430)
    refills: bool = False        # frees each slot, then stores a copy of its argument (CE2430)
    drops_held: bool = False     # drops a value that the receiver holds (#1608)
    gives_held: bool = False     # hands a value that the receiver holds to its caller (#1608)


_MUTATES = MethodEffect(mutates=True, moves_storage=True)
_DROPS = MethodEffect(mutates=True, moves_storage=True, drops_held=True)
_GIVES = MethodEffect(mutates=True, moves_storage=True, drops_held=True, gives_held=True)
_WRITES_IN_PLACE = MethodEffect(mutates=True)
_INSERTS = MethodEffect(mutates=True, moves_storage=True, consumes_args=True)
_BULK_WRITES = MethodEffect(mutates=True, moves_storage=True, bulk_writes=True)
_REFILLS = MethodEffect(mutates=True, refills=True, drops_held=True)
_REPLACES = MethodEffect(mutates=True, moves_storage=True, consumes_args=True, drops_held=True)
_STORES = MethodEffect(consumes_args=True)
_NO_EFFECT = MethodEffect()

# Only the METHOD NAME is matched here. A caller that acts on `consumes_args` checks that
# the receiver is a container, so a user extension called `push` is not swept up.
METHOD_EFFECTS: dict[str, MethodEffect] = {
    "push": _INSERTS,
    "insert": _REPLACES,
    "get_or_insert": _INSERTS,
    "alloc": _STORES,
    "extend": _BULK_WRITES,
    "extend_range": _BULK_WRITES,
    "extend_str": _BULK_WRITES,
    "extend_back": _MUTATES,
    "pop": MethodEffect(mutates=True, moves_storage=True, gives_held=True),
    "remove": _GIVES,
    "clear": _DROPS,
    "truncate": _DROPS,
    "reserve": _MUTATES,
    "set_len": _DROPS,
    "shrink_to_fit": _MUTATES,
    "rehash": _MUTATES,
    "destroy": _DROPS,
    "free": _DROPS,
    "resize": _DROPS,
    "fill": _REFILLS,
    "reverse": _WRITES_IN_PLACE,
    "swap": _WRITES_IN_PLACE,
}


def effect_of(method: str) -> MethodEffect:
    """The effect of a method name; a name the table does not carry has none."""
    return METHOD_EFFECTS.get(method, _NO_EFFECT)


# The built-in method families (`METHOD_TYPE_REGISTRY`) whose methods the table describes.
# A row applies to a call only when one of these families answered it: `string.reverse()`
# and a user extension named `push` are other methods with the same name.
ARRAY_FAMILY = "array"
LIST_FAMILY = "list"
HASHMAP_FAMILY = "hashmap"
OWN_FAMILY = "own"
EFFECT_FAMILIES = frozenset({ARRAY_FAMILY, LIST_FAMILY, HASHMAP_FAMILY, OWN_FAMILY})

PRIMITIVE_FAMILY = "primitive"
STRING_FAMILY = "string"
RESULT_FAMILY = "result"
MAYBE_FAMILY = "maybe"
ITERATOR_FAMILY = "iterator"

# The receiver of a built-in method: each family of `METHOD_TYPE_REGISTRY` is in exactly
# one of the three sets below (ruling R-V, docs/design/ir.md 8.3). The clone family and the
# contract families are in no set.
# Only reads: no method of the family changes or consumes its receiver.
# The one method of a function value is its `clone`, the same rvalue. A method of a `ptr`
# reads the pointer, a plain scalar; a store writes the memory it points to, not the `ptr`.
FUNCTION_FAMILY = "function"
FOREIGN_PTR_FAMILY = "foreign_ptr"
RECEIVER_READ_FAMILIES = frozenset({PRIMITIVE_FAMILY, STRING_FAMILY, FUNCTION_FAMILY,
                                    FOREIGN_PTR_FAMILY})
# The one row of the string family that writes its receiver: the call of the concat
# peephole. Only SLIR lowering makes it, and no program can name it (docs/design/ir.md 8.9).
CONCAT_IN_PLACE = "concat_in_place"
# The rows of the map family that step a `HashMapCursor` walk, one for each view. Only SLIR
# lowering makes them, and no program can name them (docs/design/ir.md 8.6).
CURSOR_NEXT = "cursor_next."
# The rows that answer the ADDRESS of the slot that the method after the prefix reads. Only
# SLIR lowering makes them, for a reference into the slot, and no program can name them
# (docs/design/ir.md 8.6).
ADDRESS_OF = "address_of."
# Consumes: the family has a `nom self` method, so the answer is per method.
CONSUMING_RECEIVER_FAMILIES = frozenset({RESULT_FAMILY, MAYBE_FAMILY, ITERATOR_FAMILY})
# The methods of a family of `CONSUMING_RECEIVER_FAMILIES` that write their receiver
# (`poke self`): `next()` moves the cursor of an iterator.
WRITING_RECEIVER_METHODS = frozenset({(ITERATOR_FAMILY, NEXT)})
# The effect families whose group wrote the receiver rule: a method whose row `mutates`
# takes its receiver `Inout`, every other method reads it. The set can only grow.
RULED_EFFECT_FAMILIES = frozenset({ARRAY_FAMILY, LIST_FAMILY, HASHMAP_FAMILY, OWN_FAMILY})
# The derived `clone` of a struct and an enum is in no set: SLIR lowering makes the rvalue
# `Clone` of every `.clone()`, which reads its receiver (docs/design/ir.md 8.3, 8.7).
CLONE_FAMILY = "derived_clone"
# The families of the contract calls are in no set too: SLIR lowering makes each call an
# intrinsic, which reads each operand (docs/design/ir.md 8.3, 8.6).
ARRAY_HASH_FAMILY = "array_hash"
DERIVED_HASH_FAMILY = "derived_hash"
CONTRACT_FAMILY = "contract"
CONTRACT_FAMILIES = frozenset({ARRAY_HASH_FAMILY, DERIVED_HASH_FAMILY, CONTRACT_FAMILY})


# The methods whose answer is a view of what the receiver holds, by family: a container
# get-out, and a string method whose answer or parts are views of its receiver
# (docs/design/ir.md 7.9). The answer can be a view, or a `Maybe` of a view or of a tuple of
# views. The borrow pass reads the receiver as the owner of the view, and SLIR lowering
# reads it for the destination of the answer. A row is a name, or a name and an argument
# count for a name with two rows: `get(a, b)` of a string answers a view, `get(i)` a `char`.
VIEW_ANSWERS: dict[str, frozenset[str | tuple[str, int]]] = {
    ARRAY_FAMILY: frozenset({"get", "first", "last"}),
    LIST_FAMILY: frozenset({"get", "first", "last"}),
    HASHMAP_FAMILY: frozenset({"get", "get_or_insert"}),
    OWN_FAMILY: frozenset({"get"}),
    STRING_FAMILY: frozenset({"split_once", "rsplit_once", "trim", "tleft", "tright",
                              "strip_prefix", "strip_suffix", ("get", 2), STRING_BYTE_VIEW_METHOD}),
}

# The get-outs that answer `Maybe` of a slot of a container. A `peek` or `poke` binder can
# point into the slot, and the `address_of` row of one answers `Maybe` of its address.
SLOT_GET_OUTS: dict[str, frozenset[str]] = {
    ARRAY_FAMILY: frozenset({"get", "first", "last"}),
    LIST_FAMILY: frozenset({"get", "first", "last"}),
    HASHMAP_FAMILY: frozenset({"get"}),
}

# The arguments of a storing method that only give a position, by family and method: the
# index of `insert` borrows, and only the value is a slot (the `slot` of an array row).
POSITION_ARGUMENTS: dict[tuple[str, str], frozenset[int]] = {
    (ARRAY_FAMILY, "insert"): frozenset({0}),
    (LIST_FAMILY, "insert"): frozenset({0}),
}


def answers_view(method: BuiltinMethod) -> bool:
    """Whether a call of `method` answers a view of what its receiver holds."""
    row = VIEW_ANSWERS.get(method.family, frozenset())
    return (method.name in row or (method.name, method.arity) in row
            or is_string_byte_view(method))


def can_answer_the_payload(method: BuiltinMethod) -> bool:
    """Whether the answer of `method` can hold the payload of its receiver or of an argument:
    a method of a `Result` or a `Maybe` (`realise`, `expect`, `map_err`, `or_err`), and the
    `clone` of an enum. The type of the answer says whether it does."""
    return maps_a_wrapper(method) or method.family == CLONE_FAMILY


def is_string_get(method: BuiltinMethod) -> bool:
    """Whether `method` is `string.get(i)`, which SLIR lowers inline as the checked `s[i]`.
    `get(a, b)` is a call of its generated function."""
    return method.family == STRING_FAMILY and method.name == "get" and method.arity == 1


def is_string_byte_view(method: BuiltinMethod) -> bool:
    """Whether `method` is `string.as_bytes()`, the read-only byte view of a string."""
    return method.family == STRING_FAMILY and method.name == "as_bytes"


def maps_a_wrapper(method: BuiltinMethod) -> bool:
    """Whether `method` is a method of a `Result` or a `Maybe`: an answer that holds the type
    of the payload holds the payload itself (`map_err`, `or_err`)."""
    return method.family in (RESULT_FAMILY, MAYBE_FAMILY)


def steps_a_cursor(method: BuiltinMethod) -> bool:
    """Whether `method` is a `cursor_next` row of the map family."""
    return method.family == HASHMAP_FAMILY and method.name.startswith(CURSOR_NEXT)


def address_row(method: BuiltinMethod) -> BuiltinMethod:
    """The row that answers the address of the slot that `method` reads."""
    return replace(method, name=f"{ADDRESS_OF}{method.name}")


def answers_address(method: BuiltinMethod) -> bool:
    """Whether `method` is an `address_of` row."""
    return method.name.startswith(ADDRESS_OF)


def gives_an_address(method: BuiltinMethod) -> bool:
    """Whether the answer of `method` holds an address into its receiver: an `address_of`
    row, and a `cursor_next` row, whose item is an address of a slot of the map in a walk
    by reference. The check of a view reads each place under that address as a place of
    the receiver."""
    return answers_address(method) or steps_a_cursor(method)


def gets_a_slot(method: BuiltinMethod) -> bool:
    """Whether `method` is a get-out of `SLOT_GET_OUTS`, or the `address_of` row of one."""
    return (method.name.removeprefix(ADDRESS_OF)
            in SLOT_GET_OUTS.get(method.family, frozenset()))


def receiver_convention(method: BuiltinMethod) -> Convention:
    """The convention of the receiver of a call of `method`.

    A family of `RECEIVER_READ_FAMILIES` reads its receiver (`Guaranteed`), but
    `concat_in_place` of the string family writes it (`Inout`). A `cursor_next` row of the
    map family reads the map where it is (`InGuaranteed`), and so does the `address_of`
    row of a get-out of `SLOT_GET_OUTS`: its answer points into the receiver. Any other
    `address_of` row has the answer of its method. A method of a
    family of `CONSUMING_RECEIVER_FAMILIES` takes its receiver (`Owned`) when it declares
    `nom self`, writes it (`Inout`) when it is a row of `WRITING_RECEIVER_METHODS`, and
    reads it otherwise. A method of a family of `RULED_EFFECT_FAMILIES`
    writes its receiver (`Inout`) when its row `mutates`, and reads it otherwise. The clone
    family and a family of `CONTRACT_FAMILIES` read their receiver. Any other family in no
    set is an internal error.
    """
    if method.family == STRING_FAMILY and method.name == CONCAT_IN_PLACE:
        return Convention.INOUT
    if steps_a_cursor(method) or (answers_address(method) and gets_a_slot(method)):
        return Convention.IN_GUARANTEED
    if (method.family in RECEIVER_READ_FAMILIES or method.family == CLONE_FAMILY
            or method.family in CONTRACT_FAMILIES):
        return Convention.GUARANTEED
    if method.family in CONSUMING_RECEIVER_FAMILIES:
        if method.nom_self:
            return Convention.OWNED
        if (method.family, method.name) in WRITING_RECEIVER_METHODS:
            return Convention.INOUT
        return Convention.GUARANTEED
    if method.family in RULED_EFFECT_FAMILIES:
        effect = effect_of(method.name.removeprefix(ADDRESS_OF))
        return Convention.INOUT if effect.mutates else Convention.GUARANTEED
    raise_internal_error("CE0000", detail=f"the method family '{method.family}' is in no "
                                          f"receiver set of `semantics/method_effects.py`")


def argument_conventions(family: str, method: str, count: int) -> tuple[Convention, ...]:
    """The convention of each of the `count` arguments of a call of `method` of the effect
    family `family`, a method or a static of `BUILTIN_STATICS` (docs/design/ir.md 8.3). A
    method whose row `consumes_args` takes each argument (`Owned`): a container insert, and
    `Own.alloc`, but an argument of `POSITION_ARGUMENTS`. Each other argument is a borrow
    (`Guaranteed`). An `address_of` row has the answer of its method. A family that is not
    an effect family is an internal error."""
    if family not in EFFECT_FAMILIES:
        raise_internal_error("CE0000", detail=f"the method family '{family}' has no argument "
                                              f"rule in `semantics/method_effects.py`")
    method = method.removeprefix(ADDRESS_OF)
    owned = effect_of(method).consumes_args
    positions = POSITION_ARGUMENTS.get((family, method), frozenset())
    return tuple(Convention.OWNED if owned and index not in positions
                 else Convention.GUARANTEED for index in range(count))


def methods_where(flag: str) -> frozenset[str]:
    """Every method name whose effect sets `flag`."""
    return frozenset(name for name, effect in METHOD_EFFECTS.items()
                     if getattr(effect, flag))


MUTATING_METHODS = methods_where("mutates")
CONTAINER_INSERT_METHODS = methods_where("consumes_args")
