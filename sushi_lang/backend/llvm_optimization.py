"""LLVM optimization pipeline and verification for the Sushi language compiler."""
from __future__ import annotations

import typing
from typing import Optional, Any, Callable, Dict, NamedTuple

from llvmlite import binding as llvm
from sushi_lang.internals.errors import raise_internal_error
if typing.TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


_F = llvm.FunctionPassManager
_M = llvm.ModulePassManager
_FunctionPass = Callable[[llvm.FunctionPassManager], None]
_ModulePass = Callable[[llvm.ModulePassManager], None]


# The code generation level of the target machine for each `--opt` mode.
_CODEGEN_LEVEL: dict[str, int] = {"none": 0, "o0": 0, "mem2reg": 2, "o1": 1, "o2": 2, "o3": 3}


def codegen_level(mode: str | None) -> int:
    """The code generation level of the target machine for the `--opt` mode `mode`."""
    level = _CODEGEN_LEVEL.get((mode or "none").lower())
    if level is None:
        raise_internal_error("CE0000", detail=f"no code generation level for mode '{mode}'")
    return level


class _PassList(NamedTuple):
    """A pass list of our own: the function passes on each defined function, then the
    module passes."""
    speed_level: int
    function_passes: tuple[_FunctionPass, ...]
    module_passes: tuple[_ModulePass, ...]

    def run(self, llmod: llvm.ModuleRef, pb: llvm.PassBuilder) -> None:
        fpm = llvm.create_new_function_pass_manager()
        for add_function_pass in self.function_passes:
            add_function_pass(fpm)
        mpm = llvm.create_new_module_pass_manager()
        for add_module_pass in self.module_passes:
            add_module_pass(mpm)

        for fn in llmod.functions:
            if not fn.is_declaration:
                fpm.run(fn, pb)

        mpm.run(llmod, pb)


class _DefaultPipeline(NamedTuple):
    """The LLVM default module pipeline of the speed level (`default<O2>`, `default<O3>`)."""
    speed_level: int

    def run(self, llmod: llvm.ModuleRef, pb: llvm.PassBuilder) -> None:
        pb.getModulePassManager().run(llmod, pb)


_PIPELINES: dict[str, _PassList | _DefaultPipeline] = {
    "o1": _PassList(
        1,
        (_F.add_sroa_pass, _F.add_simplify_cfg_pass, _F.add_instruction_combine_pass,
         _F.add_dead_code_elimination_pass),
        (_M.add_global_dead_code_eliminate_pass, _M.add_strip_dead_prototype_pass),
    ),
    "o2": _DefaultPipeline(2),
    "o3": _DefaultPipeline(3),
}


_llvm_initialized = False


def _ensure_llvm() -> None:
    """Initialize the LLVM native target and assembly printer, one time."""
    global _llvm_initialized
    if _llvm_initialized:
        return
    llvm.initialize_native_target()
    llvm.initialize_native_asmprinter()
    _llvm_initialized = True


def create_target_machine(target_triple: str | None = None, level: int = 2) -> llvm.TargetMachine:
    """The one factory of a target machine: the triple (the host triple by default), the
    relocation model of the platform, and the code generation level `level`."""
    _ensure_llvm()
    triple = target_triple or llvm.get_default_triple()
    target = llvm.Target.from_triple(triple)

    reloc = "default"
    if "linux" in triple.lower():
        reloc = "pic"

    return target.create_target_machine(opt=level, reloc=reloc)


class LLVMOptimizer:
    """Handles LLVM optimization pipeline, verification, and target setup."""

    def __init__(self, codegen: 'LLVMCodegen') -> None:
        """Initialize optimizer with reference to main codegen instance."""
        self.codegen = codegen
        self._tm_cache: Dict[tuple[str, int], llvm.TargetMachine] = {}

    def optimize(self, llmod: llvm.ModuleRef, mode: str = "mem2reg") -> None:
        """Apply optimization passes to LLVM module."""
        m = (mode or "none").lower()
        if m in ("none", "o0"):
            return

        tm = self._target_machine(llmod.triple or None, codegen_level(m))

        if m == "mem2reg":
            self._apply_mem2reg_optimization(llmod, tm)
        else:
            self._apply_standard_optimization(llmod, tm, m)

    @staticmethod
    def _apply_mem2reg_optimization(llmod: llvm.ModuleRef, tm: llvm.TargetMachine) -> None:
        """Apply minimal SROA (mem2reg-equivalent) optimization."""
        pto = llvm.PipelineTuningOptions(speed_level=0, size_level=0)
        pb = llvm.PassBuilder(tm, pto)

        fpm = llvm.create_new_function_pass_manager()
        fpm.add_sroa_pass()

        for fn in llmod.functions:
            if not fn.is_declaration:
                fpm.run(fn, pb)

    @staticmethod
    def _apply_standard_optimization(llmod: llvm.ModuleRef, tm: llvm.TargetMachine, mode: str) -> None:
        """Apply the O1/O2/O3 pipeline that `_PIPELINES` holds for `mode`."""
        pipeline = _PIPELINES.get(mode)
        if pipeline is None:
            raise_internal_error("CE0000", detail=f"no optimization pipeline for mode '{mode}'")
            return

        pto = llvm.PipelineTuningOptions(speed_level=pipeline.speed_level, size_level=0)
        pipeline.run(llmod, llvm.PassBuilder(tm, pto))

    @staticmethod
    def verify(llmod: llvm.ModuleRef, when: str = "unspecified") -> None:
        """Verify LLVM IR correctness and structure."""
        try:
            llmod.verify()
        except Exception as e:
            raise_internal_error("CE0015", message=f"LLVM IR verification failed ({when}): {e}")

    @staticmethod
    def ensure_llvm() -> None:
        """Initialize LLVM native target and assembly printer."""
        _ensure_llvm()

    def ensure_target(self, mod: Optional[Any] = None, opt: str = "mem2reg",
                      target_triple: str | None = None) -> llvm.TargetMachine:
        """Ensure module has target triple and data layout, return the TargetMachine of the
        code generation level of the `--opt` mode `opt`."""
        _ensure_llvm()

        triple = target_triple or llvm.get_default_triple()
        tm = self._target_machine(triple, codegen_level(opt))

        if mod is not None:
            mod.triple = triple
            mod.data_layout = str(tm.target_data)

        return tm

    def _target_machine(self, triple: str | None, level: int) -> llvm.TargetMachine:
        """The cached target machine of the triple (the host triple by default) and the level."""
        key = (triple or llvm.get_default_triple(), level)
        tm = self._tm_cache.get(key)
        if tm is None:
            tm = create_target_machine(*key)
            self._tm_cache[key] = tm
        return tm

    @staticmethod
    def get_default_triple() -> str:
        """Get the default target triple for this platform."""
        return llvm.get_default_triple()
