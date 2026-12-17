"""The linear-probe loop, and the key lookup over it, once."""

from typing import Any, Callable, NamedTuple, Optional, Sequence

import llvmlite.ir as ir

from sushi_lang.backend.constants import ENTRY_KEY_INDICES, ENTRY_STATE_INDICES
from sushi_lang.semantics.typesys import Type
from .types import ENTRY_EMPTY, ENTRY_OCCUPIED, emit_key_hash, entry_keeps_hash
from .utils import emit_entry_hash
from sushi_lang.backend.types.contracts import emit_value_eq
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.generics.maybe import emit_maybe_none, emit_maybe_some
from sushi_lang.internals.errors import raise_internal_error


class ProbeSlot(NamedTuple):
    """The slot a probe step landed on."""
    entry_ptr: ir.Value   # Entry<K, V>* for this slot
    index: ir.Value       # i64 bucket index
    continue_bb: ir.Block  # branch here to probe the next slot


SlotFn = Callable[[ProbeSlot], None]


def emit_probe_loop(
    codegen: Any,
    buckets_data: ir.Value,
    capacity: ir.Value,
    key_hash: ir.Value,
    *,
    on_empty: SlotFn,
    on_occupied: Optional[SlotFn] = None,
    on_tombstone: Optional[SlotFn] = None,
    exhausted_bb: Optional[ir.Block] = None,
    prefix: str = "probe",
) -> None:
    """Linear-probe the buckets from `key_hash`, dispatching on each slot's state.

    The hash, the offset, the capacity and the slot index are i64.

    A slot state with no handler probes the next slot.
    """
    builder = codegen.builder
    i64 = codegen.types.i64
    i8 = codegen.types.i8
    one = ir.Constant(i64, 1)

    probe_offset = entry_alloca(builder, i64, name=f"{prefix}_offset")
    builder.store(ir.Constant(i64, 0), probe_offset)

    loop_bb = builder.append_basic_block(name=f"{prefix}_loop")
    empty_bb = builder.append_basic_block(name=f"{prefix}_empty")
    occupied_bb = builder.append_basic_block(name=f"{prefix}_occupied")
    tombstone_bb = builder.append_basic_block(name=f"{prefix}_tombstone")
    continue_bb = builder.append_basic_block(name=f"{prefix}_continue")

    builder.branch(loop_bb)

    builder.position_at_end(loop_bb)
    offset = builder.load(probe_offset, name=f"{prefix}_offset_val")

    if exhausted_bb is not None:
        within_bb = builder.append_basic_block(name=f"{prefix}_within_limit")
        limit_reached = builder.icmp_signed(">=", offset, capacity, name=f"{prefix}_limit_reached")
        builder.cbranch(limit_reached, exhausted_bb, within_bb)
        builder.position_at_end(within_bb)

    # index = (hash + offset) & (capacity - 1) -- an AND, not a modulo, which is
    # only correct because every capacity in the growth table is a power of two.
    hash_plus_offset = builder.add(key_hash, offset, name="hash_plus_offset")
    capacity_minus_1 = builder.sub(capacity, one, name="capacity_minus_1")
    index = builder.and_(hash_plus_offset, capacity_minus_1, name="index")

    entry_ptr = builder.gep(buckets_data, [index], name="entry_ptr")
    state_ptr = builder.gep(entry_ptr, ENTRY_STATE_INDICES, name="state_ptr")
    state = builder.load(state_ptr, name="state")

    is_empty = builder.icmp_unsigned("==", state, ir.Constant(i8, ENTRY_EMPTY), name="is_empty")
    check_occupied_bb = builder.append_basic_block(name=f"{prefix}_check_occupied")
    builder.cbranch(is_empty, empty_bb, check_occupied_bb)

    builder.position_at_end(check_occupied_bb)
    is_occupied = builder.icmp_unsigned("==", state, ir.Constant(i8, ENTRY_OCCUPIED), name="is_occupied")
    builder.cbranch(is_occupied, occupied_bb, tombstone_bb)

    slot = ProbeSlot(entry_ptr=entry_ptr, index=index, continue_bb=continue_bb)

    builder.position_at_end(empty_bb)
    on_empty(slot)
    _probe_on(builder, continue_bb)

    builder.position_at_end(occupied_bb)
    if on_occupied is not None:
        on_occupied(slot)
    _probe_on(builder, continue_bb)

    builder.position_at_end(tombstone_bb)
    if on_tombstone is not None:
        on_tombstone(slot)
    _probe_on(builder, continue_bb)

    builder.position_at_end(continue_bb)
    offset = builder.load(probe_offset, name=f"{prefix}_offset_val")
    builder.store(builder.add(offset, one, name=f"{prefix}_offset_next"), probe_offset)
    builder.branch(loop_bb)


def _probe_on(builder: ir.IRBuilder, continue_bb: ir.Block) -> None:
    """Probe the next slot, unless the handler already left the loop."""
    if builder.block.terminator is None:
        builder.branch(continue_bb)


def emit_key_match(
    codegen: Any,
    slot: ProbeSlot,
    key_type: Type,
    key_value: ir.Value,
    key_hash: ir.Value,
    match_bb: ir.Block,
) -> ir.Value:
    """In an OCCUPIED slot: branch to `match_bb` if the slot holds `key_value`, else probe on.

    If the entry keeps the hash, the hash is compared first, so a slot with a different
    hash does not read its key.
    Returns the address of the key of the slot.
    """
    builder = codegen.builder
    entry_key_ptr = builder.gep(slot.entry_ptr, ENTRY_KEY_INDICES, name="entry_key_ptr")
    if entry_keeps_hash(key_type):
        same_hash = builder.icmp_unsigned(
            "==", emit_entry_hash(codegen, slot.entry_ptr, key_type), key_hash,
            name="same_hash")
        compare_bb = builder.append_basic_block(name="compare_key")
        builder.cbranch(same_hash, compare_bb, slot.continue_bb)
        builder.position_at_end(compare_bb)

    entry_key = builder.load(entry_key_ptr, name="entry_key")
    keys_equal = emit_value_eq(codegen, key_value, entry_key, key_type)
    builder.cbranch(keys_equal, match_bb, slot.continue_bb)
    return entry_key_ptr


class KeyLookup(NamedTuple):
    """Where a key lookup goes. `entry_ptr` and `entry_key_ptr` are valid in `found` only."""
    found: ir.Block
    not_found: ir.Block
    done: ir.Block
    entry_ptr: ir.Value
    entry_key_ptr: ir.Value


def emit_find_key(
    codegen: Any,
    buckets_data: ir.Value,
    capacity: ir.Value,
    key_type: Type,
    key_value: ir.Value,
    op: str,
) -> KeyLookup:
    """Probe for `key_value` and branch to `{op}_found` or `{op}_not_found`.

    Both blocks are empty; the caller fills them and joins them in `{op}_done`.
    """
    builder = codegen.builder
    key_hash = emit_key_hash(codegen, key_type, key_value)

    found_bb = builder.append_basic_block(name=f"{op}_found")
    not_found_bb = builder.append_basic_block(name=f"{op}_not_found")
    done_bb = builder.append_basic_block(name=f"{op}_done")

    # The matching slot, captured out of the probe. It dominates found_bb, because
    # that block is only reachable from the probe.
    matched: dict[str, ir.Value] = {}

    def on_empty(slot: ProbeSlot) -> None:
        # A never-used slot ends the chain: the key was never here.
        builder.branch(not_found_bb)

    def on_occupied(slot: ProbeSlot) -> None:
        matched["entry_ptr"] = slot.entry_ptr
        matched["entry_key_ptr"] = emit_key_match(
            codegen, slot, key_type, key_value, key_hash, found_bb)

    emit_probe_loop(
        codegen, buckets_data, capacity, key_hash,
        on_occupied=on_occupied, on_empty=on_empty,
        exhausted_bb=not_found_bb, prefix=f"{op}_probe",
    )

    return KeyLookup(found_bb, not_found_bb, done_bb,
                     matched["entry_ptr"], matched["entry_key_ptr"])


def lookup_key(args: Sequence[ir.Value], method: str) -> ir.Value:
    """The value of the one key operand of a lookup: a lookup reads the key and keeps
    nothing."""
    if len(args) != 1:
        raise_internal_error("CE0023", method=method, expected=1, got=len(args))
    return args[0]


def emit_lookup_maybe(
    codegen: Any,
    lookup: KeyLookup,
    value_type: Type,
    found_value: ir.Value,
    name: str,
) -> ir.Value:
    """Join a lookup into `Maybe.Some(found_value)` or `Maybe.None`.

    The builder is at the end of the found path, where `found_value` is ready.
    """
    builder = codegen.builder
    maybe_some = emit_maybe_some(codegen, value_type, found_value)
    some_pred_bb = builder.block
    builder.branch(lookup.done)

    builder.position_at_end(lookup.not_found)
    maybe_none = emit_maybe_none(codegen, value_type)
    builder.branch(lookup.done)

    builder.position_at_end(lookup.done)
    result_phi = builder.phi(maybe_some.type, name=name)
    result_phi.add_incoming(maybe_some, some_pred_bb)
    result_phi.add_incoming(maybe_none, lookup.not_found)
    return result_phi
