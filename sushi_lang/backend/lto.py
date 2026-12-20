"""The linkage of a whole-program module before `--lto` optimizes it (ruling U8).

An LTO build has the module of every unit and of the stdlib in one module. Only what the
C side names by its symbol stays external: the C entry `main`. Sushi has no reverse FFI
(`docs/ffi.md`), so no C library names another Sushi function or a unit variable. All
other definitions become internal, so that the optimizer can inline them and drop the
ones that nothing reaches. The automatic LTO build does not do this step
(`LLVMDriver.link_lto`, `keep_linkage`). The user rules are in `docs/compiler-reference.md`.
"""
from __future__ import annotations

from itertools import chain

from llvmlite import binding as llvm

# The definitions that code outside the module names by their symbol.
EXTERNAL_SYMBOLS = frozenset({"main"})

_KEPT_LINKAGES = frozenset({llvm.Linkage.internal, llvm.Linkage.private,
                            llvm.Linkage.appending})


def internalize(llmod: llvm.ModuleRef) -> None:
    """Give internal linkage to each definition of `llmod` that is not in
    `EXTERNAL_SYMBOLS`. A declaration and an LLVM special global (`llvm.*`) do not change."""
    for value in chain(llmod.functions, llmod.global_variables):
        if (value.is_declaration or value.name in EXTERNAL_SYMBOLS
                or value.name.startswith("llvm.") or value.linkage in _KEPT_LINKAGES):
            continue
        value.linkage = llvm.Linkage.internal
