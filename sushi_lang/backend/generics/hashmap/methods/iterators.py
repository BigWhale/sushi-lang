"""The four HashMap<K, V> iterators: `keys()`, `values()`, `entries()`, `pairs()`.

SLIR lowering makes a producer an `AggIterator`, so no call reaches the rows of
`HASHMAP_EMITTERS` that name them.

Each walks the buckets, `{Entry<K, V>[] buckets, i64 size, i64 capacity, i64 tombstones}`,
and steps over a bucket that holds no entry. The cursor is the bucket index, the capacity
and the bucket data; `backend/runtime/iterators.py` makes the value of it (#1259).
"""

from typing import Any
import llvmlite.ir as ir
from sushi_lang.semantics.typesys import StructType, Type
from sushi_lang.backend import gep_utils
from sushi_lang.semantics.generics.hashmap import parse_hashmap_types, ensure_entry_type_in_struct_table
from sushi_lang.semantics.generics.tuples import intern_tuple
from sushi_lang.internals.errors import raise_internal_error

# The fields of a HashMap and of its bucket descriptor.
_BUCKETS, _CAPACITY = 0, 2


def bucket_item_type(codegen: Any, hashmap_type: StructType, method: str) -> Type:
    """The item of a HashMap walk: the key, the value, an `Entry<K, V>` or `(K, V)`."""
    key_type, value_type = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")
    if method == "keys":
        return key_type
    if method == "values":
        return value_type
    if method == "entries":
        return ensure_entry_type_in_struct_table(
            codegen.struct_table, codegen.derived_methods, key_type, value_type)
    if method == "pairs":
        return intern_tuple(codegen.struct_table, codegen.enum_table, (key_type, value_type))
    raise_internal_error("CE0085", method=method)
    raise AssertionError("unreachable")


def bucket_source(codegen: Any, hashmap_type: StructType, method: str):
    """The cursor over the buckets of a map, for one of the four methods."""
    from sushi_lang.backend.constants import ENTRY_KEY_INDICES, ENTRY_VALUE_INDICES
    from sushi_lang.backend.generics.hashmap.types import ENTRY_OCCUPIED, get_entry_type
    from sushi_lang.backend.generics.hashmap.utils import emit_entry_state_check
    from sushi_lang.backend.lifecycle import lifecycle_symbol
    from sushi_lang.backend.runtime.iterators import CursorSource

    key_type, value_type = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")
    item_type = bucket_item_type(codegen, hashmap_type, method)

    def entry(codegen: Any, data: ir.Value, index: ir.Value) -> ir.Value:
        return codegen.builder.gep(data, [index], name="bucket")

    def live(codegen: Any, data: ir.Value, index: ir.Value) -> ir.Value:
        return emit_entry_state_check(codegen, entry(codegen, data, index), ENTRY_OCCUPIED,
                                      "occupied")

    def item(codegen: Any, data: ir.Value, index: ir.Value) -> ir.Value:
        b = codegen.builder
        bucket = entry(codegen, data, index)
        if method in ("keys", "values"):
            field = ENTRY_KEY_INDICES if method == "keys" else ENTRY_VALUE_INDICES
            return b.load(b.gep(bucket, field, name="field_ptr"), name=method)
        key = b.load(b.gep(bucket, ENTRY_KEY_INDICES, name="key_ptr"), name="key")
        value = b.load(b.gep(bucket, ENTRY_VALUE_INDICES, name="value_ptr"), name="value")
        pair = ir.Constant(codegen.types.ll_type(item_type), ir.Undefined)
        pair = b.insert_value(pair, key, 0, name="pair_key")
        return b.insert_value(pair, value, 1, name="pair")

    return CursorSource(key=lifecycle_symbol(f"{method}_", hashmap_type),
                        item_type=item_type,
                        data_type=get_entry_type(codegen, key_type, value_type),
                        item=item, live=live)


def bucket_slots(codegen: Any, hashmap_ptr: ir.Value) -> tuple[ir.Value, ir.Value]:
    """The capacity of a map at an address, and its bucket data."""
    b = codegen.builder
    capacity = b.load(gep_utils.gep_struct_field(codegen, hashmap_ptr, _CAPACITY,
                                                 "capacity_ptr"), name="capacity")
    buckets = gep_utils.gep_struct_field(codegen, hashmap_ptr, _BUCKETS, "buckets_ptr")
    data = b.load(gep_utils.gep_dynamic_array_data(codegen, buckets), name="buckets_data")
    return capacity, data
