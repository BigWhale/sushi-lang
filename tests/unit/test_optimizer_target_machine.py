"""The optimizer gets its target machine from the triple of the module and the level of the
`--opt` mode (#1434).

The pass builder of `LLVMOptimizer.optimize` gets the same target machine that
`ensure_target` gives the emitter: one factory, one cache keyed on (triple, level).
"""
import pytest
from llvmlite import binding as llvm

from sushi_lang.backend import llvm_optimization
from sushi_lang.backend.llvm_optimization import LLVMOptimizer, codegen_level

_MODES = ("mem2reg", "o1", "o2", "o3")


def _module() -> llvm.ModuleRef:
    return llvm.parse_assembly("define i32 @f() {\n  ret i32 0\n}\n")


@pytest.fixture
def made(monkeypatch):
    """Each (triple, level) that the factory gets, and each target machine a pass builder gets."""
    record: dict[str, list] = {"factory": [], "pass_builder": []}
    real_factory = llvm_optimization.create_target_machine
    real_pass_builder = llvm.PassBuilder

    def factory(target_triple=None, level=2):
        record["factory"].append((target_triple, level))
        return real_factory(target_triple, level)

    def pass_builder(tm, pto):
        record["pass_builder"].append(tm)
        return real_pass_builder(tm, pto)

    monkeypatch.setattr(llvm_optimization, "create_target_machine", factory)
    monkeypatch.setattr(llvm, "PassBuilder", pass_builder)
    return record


@pytest.mark.parametrize("mode", _MODES)
def test_optimize_uses_the_target_machine_of_the_triple_and_the_level(mode, made):
    optimizer = LLVMOptimizer(None)  # type: ignore[arg-type]
    module = _module()
    tm = optimizer.ensure_target(module, mode)

    optimizer.optimize(module, mode)

    assert made["factory"] == [(module.triple, codegen_level(mode))]
    assert made["pass_builder"] and all(used is tm for used in made["pass_builder"])


def test_o3_does_not_use_the_target_machine_of_o2(made):
    optimizer = LLVMOptimizer(None)  # type: ignore[arg-type]
    module = _module()
    o2 = optimizer.ensure_target(module, "o2")

    optimizer.optimize(module, "o3")

    assert made["pass_builder"] and all(used is not o2 for used in made["pass_builder"])
    assert made["factory"][-1] == (module.triple, 3)
