"""The automatic LTO link removes what the program does not reach, before the optimizer.

`drop_unreached` in `backend/lto.py` keeps the linkage of each definition that stays: an
external function must stay external, because LLVM inlines an internal function with one
caller early.
"""
import ast
from pathlib import Path

import pytest
from llvmlite import binding as llvm

from sushi_lang.backend import driver
from sushi_lang.backend.llvm_optimization import create_target_machine
from sushi_lang.backend.lto import drop_unreached

_MODULE = """
@table = constant i32 42
@private_table = internal constant i32 7
@lost_table = constant i32 0
@llvm.used = appending global [1 x ptr] [ptr @named_by_used], section "llvm.metadata"

declare i32 @puts(ptr)

define void @named_by_used() {
  ret void
}

define i32 @reached() {
  %a = load i32, ptr @table
  %b = call i32 @reached_helper()
  %c = add i32 %a, %b
  ret i32 %c
}

define internal i32 @reached_helper() {
  %a = load i32, ptr @private_table
  ret i32 %a
}

define linkonce_odr i32 @shared() {
  ret i32 1
}

define i32 @reached_by_address() {
  ret i32 2
}

define i32 @lost() {
  %a = load i32, ptr @lost_table
  %b = call i32 @lost_helper()
  %c = call i32 @lost()
  %d = add i32 %a, %b
  ret i32 %d
}

define internal i32 @lost_helper() {
  ret i32 3
}

define i32 @main() {
  %a = call i32 @reached()
  %b = call i32 @shared()
  %c = call i32 @puts(ptr @reached_by_address)
  ret i32 %a
}
"""


@pytest.fixture(scope="module")
def dropped() -> dict[str, llvm.Linkage]:
    """The linkage of each definition that stays."""
    module = llvm.parse_assembly(_MODULE)
    drop_unreached(module, create_target_machine())
    module.verify()
    return {value.name: value.linkage
            for values in (module.functions, module.global_variables)
            for value in values if not value.is_declaration}


def test_what_main_does_not_reach_is_gone(dropped):
    assert not {"lost", "lost_helper", "lost_table"} & set(dropped)


def test_each_reached_definition_keeps_its_linkage(dropped):
    assert dropped == {
        "main": llvm.Linkage.external,
        "reached": llvm.Linkage.external,
        "reached_by_address": llvm.Linkage.external,
        "named_by_used": llvm.Linkage.external,
        "table": llvm.Linkage.external,
        "shared": llvm.Linkage.linkonce_odr,
        "reached_helper": llvm.Linkage.internal,
        "private_table": llvm.Linkage.internal,
        "llvm.used": llvm.Linkage.appending,
    }


def test_the_lto_link_is_the_caller():
    tree = ast.parse(Path(driver.__file__).read_text(encoding="utf-8"))
    callers = [node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
               if any(isinstance(name, ast.Name) and name.id == "drop_unreached"
                      for name in ast.walk(node))]
    assert callers == ["link_lto"]


def test_the_removal_is_before_the_optimizer():
    tree = ast.parse(Path(driver.__file__).read_text(encoding="utf-8"))
    link_lto = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == "link_lto")
    lines = {name: [call.lineno for call in ast.walk(link_lto) if isinstance(call, ast.Call)
                    and name in (getattr(call.func, "id", None), getattr(call.func, "attr", None))]
             for name in ("drop_unreached", "_verify_and_optimize")}
    assert all(lines.values()), lines
    assert max(lines["drop_unreached"]) < min(lines["_verify_and_optimize"])
