"""One section for each definition of an ELF object, so that the link can drop the code and
the data that nothing reaches (`--gc-sections`).

The Mach-O linker removes an unreached symbol with `-dead_strip` and needs no section.
The ELF linker removes a SECTION, so each function and each constant global must have its
own, as `-ffunction-sections` and `-fdata-sections` of a C compiler give them. The rules
are in `docs/adr/0003-one-executable-link-plan.md`.
"""
from __future__ import annotations

from llvmlite import ir


def _holds_a_pointer(ty: ir.Type) -> bool:
    if isinstance(ty, ir.PointerType):
        return True
    if isinstance(ty, (ir.ArrayType, ir.VectorType)):
        return _holds_a_pointer(ty.element)
    if isinstance(ty, ir.BaseStructType):
        return any(_holds_a_pointer(element) for element in ty.elements or ())
    return False


def _constant_section(variable: ir.GlobalVariable) -> str:
    # A constant that holds an address needs a relocation, which the loader writes
    # before it makes the page read-only.
    prefix = ".data.rel.ro" if _holds_a_pointer(variable.value_type) else ".rodata"
    return f"{prefix}.{variable.name}"


def assign_elf_sections(module: ir.Module) -> None:
    """Give each defined function, and each defined constant global, a section of its own
    on a Linux host. A string literal (`unnamed_addr`) stays in the merged string section,
    and a mutable global stays in `.data`. On macOS the module does not change."""
    from sushi_lang.backend.platform_detect import get_current_platform
    if not get_current_platform().is_linux:
        return
    for value in module.globals.values():
        if getattr(value, "section", None):
            continue
        if isinstance(value, ir.Function):
            if not value.is_declaration:
                value.section = f".text.{value.name}"
        elif isinstance(value, ir.GlobalVariable):
            if (value.global_constant and value.initializer is not None
                    and not value.unnamed_addr):
                value.section = _constant_section(value)
