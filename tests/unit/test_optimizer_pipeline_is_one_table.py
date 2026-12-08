"""The optimizer pipelines are one table (#882).

`_PIPELINES` in `backend/llvm_optimization.py` maps each `--opt` level to its one pipeline,
and one builder reads it. O1 is a pass list of our own. O2 and O3 are the LLVM default
pipelines of their speed level. A mode with no row is an internal error, never an empty
pipeline.
"""
import ast
from pathlib import Path

import pytest
from llvmlite import binding as llvm

from sushi_lang.backend import llvm_optimization
from sushi_lang.backend.llvm_optimization import (
    _PIPELINES, LLVMOptimizer, _DefaultPipeline, _PassList,
)
from sushi_lang.internals.diagnostics import InternalCompilerError


def test_the_table_covers_every_standard_level():
    assert set(_PIPELINES) == {"o1", "o2", "o3"}
    assert [_PIPELINES[k].speed_level for k in ("o1", "o2", "o3")] == [1, 2, 3]


def test_o2_and_o3_are_the_llvm_default_pipelines():
    assert type(_PIPELINES["o1"]) is _PassList
    assert _PIPELINES["o2"] == _DefaultPipeline(2)
    assert _PIPELINES["o3"] == _DefaultPipeline(3)


@pytest.mark.parametrize("level", sorted(k for k, v in _PIPELINES.items() if isinstance(v, _PassList)))
def test_no_module_pass_is_repeated(level):
    passes = _PIPELINES[level].module_passes
    assert len(set(passes)) == len(passes)


def test_an_unknown_mode_is_an_internal_error():
    llvm.initialize_native_target()
    llvm.initialize_native_asmprinter()
    module = llvm.parse_assembly("define i32 @f() {\n  ret i32 0\n}\n")
    tm = llvm.Target.from_default_triple().create_target_machine()
    with pytest.raises(InternalCompilerError) as caught:
        LLVMOptimizer._apply_standard_optimization(module, tm, "o4")
    assert caught.value.code == "CE0000"


def test_the_builder_is_one():
    tree = ast.parse(Path(llvm_optimization.__file__).read_text(encoding="utf-8"))
    builders = [node.name for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name.startswith("_build_o")]
    assert builders == []
