"""LLVM type helpers and constants for HashMap<K, V>."""

from typing import Any, NamedTuple
from sushi_lang.semantics.typesys import BuiltinType, Type
import llvmlite.ir as ir


from sushi_lang.backend.constants import (
    HASHMAP_BUCKETS_INDICES,
    HASHMAP_SIZE_INDICES,
    HASHMAP_CAPACITY_INDICES,
    HASHMAP_TOMBSTONES_INDICES,
    BUCKETS_DATA_INDICES,
)


ENTRY_EMPTY = 0      # Slot is empty (never used)
ENTRY_OCCUPIED = 1   # Slot contains valid key-value pair
ENTRY_TOMBSTONE = 2  # Slot was deleted (marks probe chain)


def entry_keeps_hash(key_type: Type) -> bool:
    """True if a bucket entry keeps the hash of its key.

    A key of a scalar built-in type hashes and compares in a few instructions, so its entry
    does not keep the hash and stays small. Every other key keeps it: a resize does not hash
    the key again, and the probe compares the hash before the key.
    """
    return not (isinstance(key_type, BuiltinType) and key_type is not BuiltinType.STRING)


def get_entry_type(codegen: Any, key_type: Type, value_type: Type) -> ir.Type:
    """Get LLVM struct type for the bucket Entry<K, V>: `{K, V, i8 state, i64 hash}`, or
    `{K, V, i8 state}` when the entry does not keep the hash (`entry_keeps_hash`).

    The field order is the order of the ENTRY_*_INDICES constants. `hash` is the
    `emit_key_hash` of the key and is valid only in an OCCUPIED slot.
    """
    fields = [codegen.types.ll_type(key_type), codegen.types.ll_type(value_type),
              codegen.types.i8]
    if entry_keeps_hash(key_type):
        fields.append(codegen.types.i64)
    return ir.LiteralStructType(fields)


class HashMapFields(NamedTuple):
    """Pointers to the fields of a HashMap<K, V> struct."""
    buckets_data: ir.Value
    size: ir.Value
    capacity: ir.Value
    tombstones: ir.Value


def get_hashmap_field_ptrs(codegen: Any, hashmap_ptr: ir.Value) -> HashMapFields:
    """GEP the four HashMap<K, V> fields at once."""
    builder = codegen.builder
    buckets_ptr = builder.gep(hashmap_ptr, HASHMAP_BUCKETS_INDICES, name="buckets_ptr")
    return HashMapFields(
        buckets_data=builder.gep(buckets_ptr, BUCKETS_DATA_INDICES, name="buckets_data_ptr"),
        size=builder.gep(hashmap_ptr, HASHMAP_SIZE_INDICES, name="size_ptr"),
        capacity=builder.gep(hashmap_ptr, HASHMAP_CAPACITY_INDICES, name="capacity_ptr"),
        tombstones=builder.gep(hashmap_ptr, HASHMAP_TOMBSTONES_INDICES, name="tombstones_ptr"),
    )


def emit_key_hash(codegen: Any, key_type: Type, key_value: ir.Value) -> ir.Value:
    """The probe start of a key: its whole 64-bit hash, which the probe masks by the i64
    capacity.

    A key is a held value, so it hashes through `emit_value_hash`: a perk
    implementation wins, exactly as it does for `.hash()` and in every other held
    position -- otherwise the map would probe with the derived hash while `.hash()`
    answers the override.
    """
    from sushi_lang.backend.types.value_hash import emit_value_hash

    return emit_value_hash(codegen, key_value, key_type)

