"""`assign_elf_sections` puts each defined function and each constant global in a section
of its own on Linux, so `--gc-sections` can drop the code that no call reaches. On macOS
`-dead_strip` needs no section, and the module does not change."""
from __future__ import annotations

import pytest
from llvmlite import ir

from sushi_lang.backend import platform_detect
from sushi_lang.backend.object_sections import assign_elf_sections

I32 = ir.IntType(32)


def _module() -> ir.Module:
    module = ir.Module(name="sections")
    for name in ("f", "g"):
        fn = ir.Function(module, ir.FunctionType(I32, []), name)
        ir.IRBuilder(fn.append_basic_block()).ret(ir.Constant(I32, 0))
    ir.Function(module, ir.FunctionType(I32, []), "declared")

    table = ir.GlobalVariable(module, ir.ArrayType(I32, 4), "t")
    table.global_constant = True
    table.initializer = ir.Constant(table.value_type, [1, 2, 3, 4])

    pointers = ir.GlobalVariable(module, ir.ArrayType(I32.as_pointer(), 1), "p")
    pointers.global_constant = True
    pointers.initializer = ir.Constant(pointers.value_type, [table.gep(
        [ir.Constant(I32, 0), ir.Constant(I32, 0)])])

    text = ir.GlobalVariable(module, ir.ArrayType(ir.IntType(8), 3), "s")
    text.global_constant = True
    text.unnamed_addr = True
    text.initializer = ir.Constant(text.value_type, bytearray(b"ok\0"))

    storage = ir.GlobalVariable(module, I32, "v")
    storage.initializer = ir.Constant(I32, 7)
    return module


def _sections(module: ir.Module) -> dict[str, object]:
    return {name: getattr(value, "section", None) or None
            for name, value in module.globals.items()}


def _on(monkeypatch, triple: str) -> None:
    monkeypatch.setattr(platform_detect, "get_current_platform",
                        lambda: platform_detect.parse_triple(triple))


def test_linux_gives_each_definition_its_section(monkeypatch):
    _on(monkeypatch, "x86_64-unknown-linux-gnu")
    module = _module()
    assign_elf_sections(module)
    assert _sections(module) == {
        "f": ".text.f", "g": ".text.g", "declared": None,
        "t": ".rodata.t", "p": ".data.rel.ro.p", "s": None, "v": None,
    }


def test_a_section_that_is_there_stays(monkeypatch):
    _on(monkeypatch, "x86_64-unknown-linux-gnu")
    module = _module()
    module.globals["f"].section = "keep"
    assign_elf_sections(module)
    assert module.globals["f"].section == "keep"


@pytest.mark.parametrize("triple", ["arm64-apple-darwin25.0.0", "x86_64-apple-darwin"])
def test_macos_changes_nothing(monkeypatch, triple):
    _on(monkeypatch, triple)
    module = _module()
    assign_elf_sections(module)
    assert set(_sections(module).values()) == {None}
