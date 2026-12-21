"""What an LTO link does to its whole-program module before the optimizer (ruling U8).

An LTO build has the module of every unit and of the stdlib in one module. Only what the
C side names by its symbol stays external: the C entry `main`. Sushi has no reverse FFI
(`docs/ffi.md`), so no C library names another Sushi function or a unit variable. All
other definitions become internal, so that the optimizer can inline them and drop the
ones that nothing reaches. The automatic LTO build keeps the linkage
(`LLVMDriver.link_lto`, `keep_linkage`) and removes what `main` does not reach
(`drop_unreached`). The user rules are in `docs/compiler-reference.md`.
"""
from __future__ import annotations

from itertools import chain
from typing import Iterator

from llvmlite import binding as llvm

# The definitions that code outside the module names by their symbol.
EXTERNAL_SYMBOLS = frozenset({"main"})

_KEPT_LINKAGES = frozenset({llvm.Linkage.internal, llvm.Linkage.private,
                            llvm.Linkage.appending})


def _definitions(llmod: llvm.ModuleRef) -> Iterator[llvm.ValueRef]:
    """Each function and each global variable that `llmod` defines."""
    return (value for value in chain(llmod.functions, llmod.global_variables)
            if not value.is_declaration)


def internalize(llmod: llvm.ModuleRef) -> None:
    """Give internal linkage to each definition of `llmod` that is not in
    `EXTERNAL_SYMBOLS`. A declaration and an LLVM special global (`llvm.*`) do not change."""
    for value in _definitions(llmod):
        if (value.name in EXTERNAL_SYMBOLS or value.name.startswith("llvm.")
                or value.linkage in _KEPT_LINKAGES):
            continue
        value.linkage = llvm.Linkage.internal


def drop_unreached(llmod: llvm.ModuleRef, tm: llvm.TargetMachine) -> None:
    """Remove each definition of `llmod` that no symbol of `EXTERNAL_SYMBOLS` reaches. Each
    one that stays keeps its linkage.

    LLVM removes an internal definition only, so each one is internal for this pass alone."""
    linkages = {value.name: value.linkage for value in _definitions(llmod)}
    internalize(llmod)
    passes = llvm.create_new_module_pass_manager()
    passes.add_global_dead_code_eliminate_pass()
    passes.run(llmod, llvm.PassBuilder(tm, llvm.PipelineTuningOptions(speed_level=0)))
    for value in _definitions(llmod):
        if value.linkage != linkages[value.name]:
            value.linkage = linkages[value.name]
