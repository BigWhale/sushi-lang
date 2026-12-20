"""HashMap<K, V> mutation method implementations."""

from typing import Any, Callable, Sequence
from sushi_lang.semantics.typesys import StructType
import llvmlite.ir as ir
from ..types import HashMapFields, get_entry_type, get_hashmap_field_ptrs, emit_key_hash, ENTRY_OCCUPIED, ENTRY_TOMBSTONE
from sushi_lang.backend.constants import (
    HASHMAP_CAPACITY_INDICES,
    ENTRY_KEY_INDICES,
    ENTRY_VALUE_INDICES,
    ENTRY_STATE_INDICES,
)
from sushi_lang.semantics.generics.hashmap import parse_hashmap_types
from ..probe import (
    emit_find_key, emit_key_match, emit_lookup_maybe, emit_probe_loop, lookup_key, ProbeSlot,
)
from ..utils import (
    emit_insert_entry,
    emit_destroy_all_entries,
    emit_init_buckets_empty,
    emit_entry_state_check,
    emit_entry_hash,
)
from sushi_lang.backend.generics.container_table import blank
from sushi_lang.backend.generics.container_walk import emit_container_walk
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.backend.memory.heap import emit_malloc
from sushi_lang.backend.expressions.memory import (
    emit_byte_size,
    emit_byte_size_product,
    emit_byte_size_sum,
    saturate_wrapped_need,
)
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.destructors import destroy_old_value


def emit_hashmap_insert(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType,
    args: Sequence[ir.Value],
) -> ir.Value:
    """Emit HashMap<K, V>.insert(K key, V value) -> ~. The key and the value are `Owned`
    operands, and the map stores each shallowly: it owns both from here on."""
    builder = codegen.builder
    key_type, value_type = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")
    key_value, value_value = _entry_operands(args, "insert")

    def replace(entry_key_ptr: ir.Value, entry_value_ptr: ir.Value) -> None:
        # An update REPLACES two owned values, not one. Both arguments were consumed
        # by the call, so the map owns the incoming key and the incoming value; the entry
        # already holds a key and a value it owns as well. Destroy each old half before
        # its store, exactly as `_store_fill_element` does for an array slot -- without
        # it the overwritten value leaked, and so did the key the call consumed (#591).
        # The key equality check already read the old key.
        destroy_old_value(codegen, entry_key_ptr, key_type)
        builder.store(key_value, entry_key_ptr)
        destroy_old_value(codegen, entry_value_ptr, value_type)
        builder.store(value_value, entry_value_ptr)

    _emit_find_or_store(codegen, hashmap_value, hashmap_type, key_value, value_value,
                        on_found=replace, op="insert")
    return blank(codegen)


def emit_hashmap_get_or_insert(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType,
    args: Sequence[ir.Value],
) -> ir.Value:
    """Emit HashMap<K, V>.get_or_insert(K key, V value): the ADDRESS of the value slot. The
    key and the value are `Owned` operands. A key that exists keeps its entry, and the two
    operands are destroyed."""
    builder = codegen.builder
    key_type, value_type = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")
    key_value, value_value = _entry_operands(args, "get_or_insert")

    def drop_the_operands(_entry_key_ptr: ir.Value, _entry_value_ptr: ir.Value) -> None:
        for name, operand, ty in (("unused_key", key_value, key_type),
                                  ("unused_value", value_value, value_type)):
            slot = entry_alloca(builder, operand.type, name=name)
            builder.store(operand, slot)
            destroy_old_value(codegen, slot, ty)

    return _emit_find_or_store(codegen, hashmap_value, hashmap_type, key_value, value_value,
                               on_found=drop_the_operands, op="get_or_insert")


def _entry_operands(args: Sequence[ir.Value], method: str) -> tuple[ir.Value, ir.Value]:
    """The key and the value operand of a method that stores an entry."""
    if len(args) != 2:
        raise_internal_error("CE0023", method=method, expected=2, got=len(args))
    return args[0], args[1]


def _emit_find_or_store(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType,
    key_value: ir.Value,
    value_value: ir.Value,
    *,
    on_found: Callable[[ir.Value, ir.Value], None],
    op: str,
) -> ir.Value:
    """Grow the map when it is full, then find the key or store the key and the value in a
    free slot. `on_found` gets the addresses of the key and of the value of an entry that
    holds the key. Answers the address of the value slot."""
    builder = codegen.builder
    key_type, _ = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")
    i64 = codegen.types.i64
    one = ir.Constant(i64, 1)

    # Get pointers to HashMap fields
    # hashmap_value should be a POINTER to the HashMap struct (like array_value for arrays)
    # HashMap struct: {buckets, size, capacity, tombstones}
    fields = get_hashmap_field_ptrs(codegen, hashmap_value)
    size_ptr, capacity_ptr = fields.size, fields.capacity
    tombstones_ptr, buckets_data_ptr = fields.tombstones, fields.buckets_data

    size = builder.load(size_ptr, name="size")
    capacity = builder.load(capacity_ptr, name="capacity")
    tombstones = builder.load(tombstones_ptr, name="tombstones")

    buckets_data = builder.load(buckets_data_ptr, name="buckets_data")

    # Grow above a load factor of 0.75: (size + tombstones) * 4 > capacity * 3, saturated.
    occupied = emit_byte_size_sum(builder, size, tombstones, name="occupied")
    load_needed = emit_byte_size_product(builder, occupied, ir.Constant(i64, 4),
                                         name="load_needed")
    load_limit = emit_byte_size_product(builder, capacity, ir.Constant(i64, 3),
                                        name="load_limit")
    should_resize = builder.icmp_unsigned(">", load_needed, load_limit, name="should_resize")

    resize_bb = builder.append_basic_block(name="resize_hashmap")
    continue_insert_bb = builder.append_basic_block(name="continue_insert")
    builder.cbranch(should_resize, resize_bb, continue_insert_bb)

    builder.position_at_end(resize_bb)
    # A double that is not a positive i64 saturates: its byte size saturates too, and the
    # allocation answers NULL (RE2021).
    doubled = builder.shl(capacity, ir.Constant(i64, 1), name="doubled_capacity")
    new_capacity = saturate_wrapped_need(builder, doubled, name="new_capacity")

    emit_hashmap_resize_to_capacity(codegen, hashmap_value, hashmap_type, new_capacity)
    builder.branch(continue_insert_bb)

    builder.position_at_end(continue_insert_bb)
    capacity = builder.load(capacity_ptr, name="capacity_current")
    buckets_data = builder.load(buckets_data_ptr, name="buckets_data_current")

    key_hash = emit_key_hash(codegen, key_type, key_value)

    insert_done_bb = builder.append_basic_block(name=f"{op}_done")
    slots: list[tuple[ir.Value, ir.Block]] = []

    def done(entry_value_ptr: ir.Value) -> None:
        slots.append((entry_value_ptr, builder.block))
        builder.branch(insert_done_bb)

    # Loop-carried across probe steps: the first tombstone this chain passed, or
    # -1. The key may still be live further along the chain, so a tombstone cannot
    # end the probe -- but if the chain runs out, that slot is where the key goes.
    first_tombstone_idx = entry_alloca(builder, i64, name="first_tombstone_idx")
    no_tombstone = ir.Constant(i64, -1)
    builder.store(no_tombstone, first_tombstone_idx)

    def on_occupied(slot: ProbeSlot) -> None:
        update_value_bb = builder.append_basic_block(name="update_value")
        entry_key_ptr = emit_key_match(codegen, slot, key_type, key_value, key_hash,
                                       update_value_bb)

        builder.position_at_end(update_value_bb)
        entry_value_ptr = builder.gep(slot.entry_ptr, ENTRY_VALUE_INDICES, name="entry_value_ptr")
        on_found(entry_key_ptr, entry_value_ptr)
        done(entry_value_ptr)

    def on_tombstone(slot: ProbeSlot) -> None:
        first_tombstone = builder.load(first_tombstone_idx, name="first_tombstone")
        is_first = builder.icmp_signed("==", first_tombstone, no_tombstone, name="is_first_tombstone")

        record_tombstone_bb = builder.append_basic_block(name="record_tombstone")
        builder.cbranch(is_first, record_tombstone_bb, slot.continue_bb)

        builder.position_at_end(record_tombstone_bb)
        builder.store(slot.index, first_tombstone_idx)
        builder.branch(slot.continue_bb)

    def on_empty(slot: ProbeSlot) -> None:
        first_tombstone = builder.load(first_tombstone_idx, name="first_tombstone_final")
        has_tombstone = builder.icmp_signed("!=", first_tombstone, no_tombstone, name="has_tombstone")

        use_tombstone_bb = builder.append_basic_block(name="use_tombstone")
        use_empty_bb = builder.append_basic_block(name="use_empty")
        builder.cbranch(has_tombstone, use_tombstone_bb, use_empty_bb)

        builder.position_at_end(use_tombstone_bb)
        tombstone_entry_ptr = builder.gep(buckets_data, [first_tombstone], name="tombstone_entry_ptr")
        emit_insert_entry(codegen, tombstone_entry_ptr, key_value, value_value, key_type,
                          key_hash)
        builder.store(builder.add(size, one, name="new_size"), size_ptr)
        builder.store(builder.sub(tombstones, one, name="new_tombstones"), tombstones_ptr)
        done(builder.gep(tombstone_entry_ptr, ENTRY_VALUE_INDICES, name="entry_value_ptr"))

        builder.position_at_end(use_empty_bb)
        emit_insert_entry(codegen, slot.entry_ptr, key_value, value_value, key_type, key_hash)
        builder.store(builder.add(size, one, name="new_size"), size_ptr)
        done(builder.gep(slot.entry_ptr, ENTRY_VALUE_INDICES, name="entry_value_ptr"))

    # A live map always resizes below a 0.75 load factor, so there is always an
    # empty slot and the probe always ends. A DESTROYED map has capacity 0 and null
    # buckets, and reaches here: without the guard the probe masks the hash with
    # -1 and GEPs off the null pointer. Trap instead of corrupting memory.
    no_slot_bb = builder.append_basic_block(name=f"{op}_no_slot")

    emit_probe_loop(
        codegen, buckets_data, capacity, key_hash,
        on_occupied=on_occupied, on_empty=on_empty, on_tombstone=on_tombstone,
        exhausted_bb=no_slot_bb, prefix="probe",
    )

    builder.position_at_end(no_slot_bb)
    codegen.runtime.errors.emit_runtime_error("RE2022")
    builder.unreachable()

    builder.position_at_end(insert_done_bb)
    slot_address = builder.phi(slots[0][0].type, name="value_slot")
    for address, block in slots:
        slot_address.add_incoming(address, block)
    return slot_address


def emit_hashmap_remove(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType,
    args: Sequence[ir.Value],
) -> ir.Value:
    """Emit HashMap<K, V>.remove(K key) -> Maybe<V>"""
    builder = codegen.builder

    key_type, value_type = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")
    one = ir.Constant(codegen.types.i64, 1)
    key_value = lookup_key(args, "remove")

    fields = get_hashmap_field_ptrs(codegen, hashmap_value)
    size_ptr, capacity_ptr = fields.size, fields.capacity
    tombstones_ptr, buckets_data_ptr = fields.tombstones, fields.buckets_data

    size = builder.load(size_ptr, name="size")
    capacity = builder.load(capacity_ptr, name="capacity")
    tombstones = builder.load(tombstones_ptr, name="tombstones")

    buckets_data = builder.load(buckets_data_ptr, name="buckets_data")

    lookup = emit_find_key(codegen, buckets_data, capacity, key_type, key_value, "remove")

    builder.position_at_end(lookup.found)
    state_ptr = builder.gep(lookup.entry_ptr, ENTRY_STATE_INDICES, name="state_ptr")

    entry_value_ptr = builder.gep(lookup.entry_ptr, ENTRY_VALUE_INDICES, name="entry_value_ptr")
    entry_value = builder.load(entry_value_ptr, name="entry_value")

    # Destroy the removed key (the map owned it); the value is moved out into the
    # returned Maybe.Some, so it must NOT be destroyed. Without this, a heap-owning
    # key (e.g. a string) is leaked when its entry becomes a tombstone.
    from sushi_lang.backend.destructors import emit_value_destructor
    emit_value_destructor(codegen, lookup.entry_key_ptr, key_type)

    builder.store(ir.Constant(codegen.types.i8, ENTRY_TOMBSTONE), state_ptr)

    new_size = builder.sub(size, one, name="new_size")
    builder.store(new_size, size_ptr)
    new_tombstones = builder.add(tombstones, one, name="new_tombstones")
    builder.store(new_tombstones, tombstones_ptr)

    return emit_lookup_maybe(codegen, lookup, value_type, entry_value, "remove_result")


def emit_hashmap_resize_to_capacity(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType,
    new_capacity: ir.Value
) -> None:
    """Internal helper: resize HashMap to a specific capacity."""
    builder = codegen.builder

    key_type, value_type = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")

    entry_type = get_entry_type(codegen, key_type, value_type)

    zero = ir.Constant(codegen.types.i64, 0)

    fields = get_hashmap_field_ptrs(codegen, hashmap_value)
    capacity_ptr = fields.capacity
    tombstones_ptr, buckets_data_ptr = fields.tombstones, fields.buckets_data

    old_capacity = builder.load(capacity_ptr, name="old_capacity")

    old_buckets_data = builder.load(buckets_data_ptr, name="old_buckets_data")

    total_bytes = emit_byte_size(codegen, new_capacity, entry_type, name="bucket_bytes")
    new_bucket_ptr_i8 = emit_malloc(codegen, builder, total_bytes)
    new_bucket_ptr = builder.bitcast(new_bucket_ptr_i8, ir.PointerType(entry_type), name="new_buckets_ptr")

    emit_init_buckets_empty(codegen, new_bucket_ptr, new_capacity)

    def occupied(old_entry_ptr: ir.Value, _index: ir.Value) -> ir.Value:
        return emit_entry_state_check(codegen, old_entry_ptr, ENTRY_OCCUPIED, "is_occupied")

    def reinsert(old_entry_ptr: ir.Value, _index: ir.Value) -> None:
        old_key_ptr = builder.gep(old_entry_ptr, ENTRY_KEY_INDICES, name="old_key_ptr")
        old_key = builder.load(old_key_ptr, name="old_key")
        old_value_ptr = builder.gep(old_entry_ptr, ENTRY_VALUE_INDICES, name="old_value_ptr")
        old_value = builder.load(old_value_ptr, name="old_value")

        key_hash = emit_entry_hash(codegen, old_entry_ptr, key_type)
        inserted_bb = builder.append_basic_block(name="rehash_inserted")
        no_slot_bb = builder.append_basic_block(name="rehash_no_slot")

        # Linear probe for an empty slot in the NEW buckets. A rehash never collides
        # with an equal key (the old table had none) and the new table has no
        # tombstones, so only the empty case does anything.
        def on_empty(slot: ProbeSlot) -> None:
            emit_insert_entry(codegen, slot.entry_ptr, old_key, old_value, key_type, key_hash)
            builder.branch(inserted_bb)

        emit_probe_loop(
            codegen, new_bucket_ptr, new_capacity, key_hash,
            on_empty=on_empty, exhausted_bb=no_slot_bb, prefix="rehash_probe",
        )

        # The new table is freshly allocated and strictly larger than the live entry
        # count, so it always has room. Unreachable in a correct compiler; guarded so a
        # bug here cannot become an unbounded loop.
        builder.position_at_end(no_slot_bb)
        codegen.runtime.errors.emit_runtime_error("RE2022")
        builder.unreachable()

        builder.position_at_end(inserted_bb)

    emit_container_walk(codegen, old_buckets_data, old_capacity, reinsert,
                        should_visit=occupied, prefix="rehash")

    builder.store(new_bucket_ptr, buckets_data_ptr)

    builder.store(new_capacity, capacity_ptr)

    builder.store(zero, tombstones_ptr)

    # Free old buckets to prevent memory leak
    old_buckets_void_ptr = builder.bitcast(old_buckets_data, ir.PointerType(codegen.types.i8), name="old_buckets_void_ptr")
    free_func = codegen.get_free_func()
    builder.call(free_func, [old_buckets_void_ptr])


def emit_hashmap_rehash(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType
) -> ir.Value:
    """Emit HashMap<K, V>.rehash() -> ~"""
    builder = codegen.builder

    capacity_ptr = builder.gep(hashmap_value, HASHMAP_CAPACITY_INDICES, name="capacity_ptr")
    capacity = builder.load(capacity_ptr, name="capacity")

    emit_hashmap_resize_to_capacity(codegen, hashmap_value, hashmap_type, capacity)

    return blank(codegen)


def emit_hashmap_free(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType
) -> ir.Value:
    """Emit HashMap<K, V>.free() -> ~ -- the map stays usable, empty, at the initial capacity."""
    builder = codegen.builder

    zero = ir.Constant(codegen.types.i64, 0)
    initial_capacity = ir.Constant(codegen.types.i64, 16)

    fields, entry_type = _release_buckets(codegen, hashmap_value, hashmap_type, null_guard=False)

    total_bytes = emit_byte_size(codegen, initial_capacity, entry_type, name="bucket_bytes")
    new_bucket_ptr_i8 = emit_malloc(codegen, builder, total_bytes)
    new_bucket_ptr = builder.bitcast(new_bucket_ptr_i8, ir.PointerType(entry_type), name="new_buckets_ptr")

    emit_init_buckets_empty(codegen, new_bucket_ptr, initial_capacity)

    builder.store(zero, fields.size)
    builder.store(initial_capacity, fields.capacity)
    builder.store(zero, fields.tombstones)
    builder.store(new_bucket_ptr, fields.buckets_data)

    return blank(codegen)


def emit_hashmap_destroy(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType
) -> ir.Value:
    """Emit HashMap<K, V>.destroy() -> ~ -- the map keeps no buckets and capacity 0."""
    builder = codegen.builder

    zero = ir.Constant(codegen.types.i64, 0)

    fields, entry_type = _release_buckets(codegen, hashmap_value, hashmap_type, null_guard=True)

    builder.store(zero, fields.size)
    builder.store(zero, fields.capacity)
    builder.store(zero, fields.tombstones)
    builder.store(ir.Constant(ir.PointerType(entry_type), None), fields.buckets_data)

    return blank(codegen)


def _release_buckets(
    codegen: Any,
    hashmap_value: ir.Value,
    hashmap_type: StructType,
    *,
    null_guard: bool,
) -> tuple[HashMapFields, ir.Type]:
    """Destroy every entry of a map and free its buckets.

    A destroyed map has null buckets, so a caller that can meet one sets `null_guard`.
    """
    builder = codegen.builder

    key_type, value_type = parse_hashmap_types(hashmap_type, codegen, on_missing="raise")
    entry_type = get_entry_type(codegen, key_type, value_type)

    fields = get_hashmap_field_ptrs(codegen, hashmap_value)
    old_capacity = builder.load(fields.capacity, name="old_capacity")
    old_buckets_data = builder.load(fields.buckets_data, name="old_buckets_data")

    emit_destroy_all_entries(codegen, old_buckets_data, old_capacity, key_type,
                             value_type, null_guard=null_guard)

    def free_buckets() -> None:
        old_buckets_void_ptr = builder.bitcast(old_buckets_data, ir.PointerType(codegen.types.i8), name="old_buckets_void_ptr")
        builder.call(codegen.get_free_func(), [old_buckets_void_ptr])

    if not null_guard:
        free_buckets()
        return fields, entry_type

    is_not_null = builder.icmp_unsigned("!=", old_buckets_data, ir.Constant(ir.PointerType(entry_type), None))
    with builder.if_then(is_not_null):
        free_buckets()
    return fields, entry_type
