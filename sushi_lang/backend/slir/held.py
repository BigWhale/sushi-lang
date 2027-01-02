"""The value of a local that holds an address (`SlirLocal.by_address`, docs/design/ir.md 8.2).

The address is the place of the value. An answer with no place of its own is in the spare
storage of the local: a slot of the function, or for `_0` the slot that the caller gives. A
local that takes its address out of the spare storage of another local copies the value into
its own, because that storage ends first."""
from __future__ import annotations

from llvmlite import ir

from sushi_lang.backend.expressions.memory import calculate_llvm_type_size
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.slir.state import FunctionState
from sushi_lang.backend.slir.values import operand_value, place_address, type_of_place
from sushi_lang.backend.types.arrays.runs import emit_aggregate_copy
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.slir.place_types import is_inline


def spare_of(state: FunctionState, local: LocalId) -> ir.Value:
    """The spare storage of `local`."""
    spare = state.spares.get(local)
    if spare is None:
        spare = state.spares[local] = entry_alloca(
            state.builder, state.codegen.types.ll_type(state.type_of(local)),
            f"_{local.index}_spare")
    return spare


def hold(state: FunctionState, local: LocalId, rvalue: r.Use) -> None:
    """Give `local` the address of the place that `rvalue` reads, or of a copy of the value in
    its spare storage."""
    slot = state.addresses[local]
    if rvalue.copied or not isinstance(rvalue.operand, p.Copy):
        spare = spare_of(state, local)
        if isinstance(rvalue.operand, p.Const):
            state.builder.store(operand_value(state, rvalue.operand), spare)
        else:
            emit_aggregate_copy(state.codegen, spare, place_address(state, rvalue.operand.place),
                                state.codegen.types.ll_type(state.type_of(local)))
        state.builder.store(spare, slot)
        return
    place = rvalue.operand.place
    address = place_address(state, place)
    state.builder.store(address, slot)
    root = p.root_of(place)
    if (not isinstance(root, p.Local) or root.id not in state.spares
            or not is_inline(state.function, place)):
        return
    spare = spare_of(state, local)
    with state.builder.if_then(_in_the_spare(state, address, root.id)):
        emit_aggregate_copy(state.codegen, spare, address,
                            state.codegen.types.ll_type(type_of_place(state, place)))
        state.builder.store(spare, slot)


def _in_the_spare(state: FunctionState, address: ir.Value, local: LocalId) -> ir.Value:
    """Whether `address` is in the spare storage of `local`."""
    i64 = state.codegen.types.i64
    held = state.codegen.types.ll_type(state.type_of(local))
    offset = state.builder.sub(state.builder.ptrtoint(address, i64),
                               state.builder.ptrtoint(state.spares[local], i64))
    return state.builder.icmp_unsigned(
        "<", offset, ir.Constant(i64, calculate_llvm_type_size(held)))
