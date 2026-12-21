"""What crosses the C boundary, and how it crosses (docs/design/ffi-memory.md).

One home for the rule, because four readers ask it: the collector interns what a
signature names, the `externs` pass refuses what cannot cross, the backend lowers and
marshals it, and the CW5001 notes describe it.
"""
from __future__ import annotations

from typing import Any, Optional

from sushi_lang.semantics.generics.types import GenericTypeRef
from sushi_lang.semantics.type_predicates import BUILTIN_NUMERIC_TYPES
from sushi_lang.semantics.typesys import (
    BuiltinType, DynamicArrayType, EnumType, ForeignPtrType, ReferenceType, Type)

# The C ABI's own allowlist. It is not the numeric set plus two: a `~` crosses the
# boundary as void, and nothing else here is a numeric rule.
C_ABI_BUILTINS = BUILTIN_NUMERIC_TYPES | {
    BuiltinType.BOOL, BuiltinType.STRING, BuiltinType.BLANK,
}


def is_pointer_value(ty: Optional[Type]) -> bool:
    """A value that crosses as a C pointer and that C may answer NULL for."""
    return isinstance(ty, ForeignPtrType) or ty == BuiltinType.STRING


def nullable_payload(ty: Optional[Type]) -> Optional[Type]:
    """The pointer a `Maybe@(string)` / `Maybe@(ptr)` wraps, else None (#1085).

    Written (`GenericTypeRef`) or interned (`EnumType`) alike, because the `externs` pass
    reads the declaration and the backend reads the collected signature.
    """
    if isinstance(ty, GenericTypeRef) and ty.base_name == "Maybe":
        args = ty.type_args
    elif isinstance(ty, EnumType) and ty.generic_base == "Maybe":
        args = ty.generic_args or ()
    else:
        return None
    if len(args) == 1 and is_pointer_value(args[0]):
        return args[0]
    return None


def is_c_abi_scalar(ty: Optional[Type]) -> bool:
    """A value C holds as itself: a number, `bool`, `string`, `ptr` or `~`.

    This is the whole rule for a trailing variadic argument (CE5005), which has no
    declared type to say how to marshal anything else.
    """
    if isinstance(ty, ForeignPtrType):
        return True
    return isinstance(ty, BuiltinType) and ty in C_ABI_BUILTINS


def is_c_abi_type(ty: Optional[Type]) -> bool:
    """Strict allowlist for a declared parameter or return."""
    return is_c_abi_scalar(ty) or nullable_payload(ty) is not None


def is_byte_buffer(ty: Optional[Type]) -> bool:
    """A `u8[]`, bare or `peek` / `poke`: it crosses as the pointer to its first byte (#1088).

    A parameter only. C cannot answer a Sushi array, and a C callee cannot take one, so
    a return is CE5003 and `nom` is CE2428 like every `nom` at the boundary.
    """
    if isinstance(ty, ReferenceType):
        ty = ty.referenced_type
    return isinstance(ty, DynamicArrayType) and ty.base_type == BuiltinType.U8


def is_c_abi_param(ty: Optional[Type]) -> bool:
    """The allowlist of a declared parameter: the return's, plus a byte buffer."""
    return is_c_abi_type(ty) or is_byte_buffer(ty)


def is_c_abi_variable(ty: Optional[Type]) -> bool:
    """The allowlist of an external variable (#1090): a number, `bool`, `ptr` or
    `Maybe@(ptr)`. A `char*` global is a `ptr`: a `string` would copy at every read."""
    if ty == BuiltinType.STRING or ty == BuiltinType.BLANK:
        return False
    return is_c_abi_scalar(ty) or isinstance(nullable_payload(ty), ForeignPtrType)


def intern_boundary_type(ty: Optional[Type], enums: Any) -> Optional[Type]:
    """The type a collected signature holds: a nullable pointer is the interned Maybe."""
    payload = nullable_payload(ty)
    if payload is None or isinstance(ty, EnumType):
        return ty
    from sushi_lang.semantics.generics.maybe import ensure_maybe_type_in_table
    return ensure_maybe_type_in_table(enums, payload) or ty


#: The built-in that reads the calling thread's `errno` (#1087). A declaration of the
#: same name wins over it, as a declaration wins over every stdlib row.
ERRNO_FUNCTION = "errno"

#: The stdlib-only built-in that repairs bytes from outside the program into a `string`
#: through the one repair seam (Ruling R7). Only a bundled stdlib unit may call it
#: (`MarkerGate.stdlib`); in any other unit the call is CE0165.
STRING_REPAIRED_FUNCTION = "__sushi_string_repaired"

#: The stdlib-only built-in that gives the buffer of a `u8[]` of valid UTF-8 to a `string`
#: with no check. Only a bundled stdlib unit may call it (`MarkerGate.stdlib`); in any other
#: unit the call is CE0165.
STRING_FROM_VALID_BYTES_FUNCTION = "__sushi_string_from_valid_bytes"

#: The stdlib-only method of `string` that gives a view at a byte offset, with no check of the
#: bounds or of the character boundaries: CE0165 in any other unit. It is a method, so that its
#: row of `VIEW_ANSWERS` gives it the borrow rule of `trim`.
STRING_BYTE_VIEW_METHOD = "__sushi_byte_view"

#: The stdlib-only method of `string` that answers the cached ASCII bit and reads no byte. A
#: clear bit means "not known", so `is_ascii()` is the method for a program: CE0165 in any
#: other unit.
STRING_ASCII_BIT_METHOD = "__sushi_ascii_bit"

#: The methods of `string` that only a bundled stdlib unit may call (CE0165).
STDLIB_ONLY_STRING_METHODS = frozenset({STRING_BYTE_VIEW_METHOD, STRING_ASCII_BIT_METHOD})

#: The stdlib-only method of a `u8[]` and an `i8[]` that is `index_of_from` with no clamp of
#: the start. The caller promises a start from 0 to the length: CE0165 in any other unit.
ARRAY_INDEX_OF_FROM_METHOD = "__sushi_index_of_from"

#: The stdlib-only method of a `u8[]` and an `i8[]` that gives the last index of a byte below
#: an end, or -1, as an `i64`. The caller promises an end that is not above the length: CE0165
#: in any other unit.
ARRAY_LAST_INDEX_BEFORE_METHOD = "__sushi_last_index_before"


def unit_declares_external_block(external_table: Any, unit_name: Optional[str]) -> bool:
    """Does this unit declare an `unsafe external` block? The confinement of CE5009."""
    if external_table is None:
        return False
    return any(sig.unit_name == unit_name for sig in external_table.records())
