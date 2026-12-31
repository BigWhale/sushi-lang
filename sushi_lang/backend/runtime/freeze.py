"""The `freeze` instruction, which the `IRBuilder` of llvmlite does not have."""
from __future__ import annotations

import llvmlite.ir as ir


class _Freeze(ir.instructions.Instruction):
    def __init__(self, parent: ir.Block, value: ir.Value, name: str) -> None:
        super().__init__(parent, value.type, "freeze", [value], name=name)

    def descr(self, buf: list[str]) -> None:
        value = self.operands[0]
        buf.append(f"freeze {value.type} {value.get_reference()}\n")


def freeze(builder: ir.IRBuilder, value: ir.Value, name: str = "") -> ir.Value:
    """`value` with no structure that the scalar evolution of LLVM can look through."""
    frozen = _Freeze(builder.block, value, name)
    builder._insert(frozen)
    return frozen
