"""The `llvm.mem*` intrinsics have one home: `backend/expressions/memory.py` (#874).

`emit_memcpy_bytes`, `emit_memmove_bytes` and `emit_memset_bytes` are the entries. Each one declares the
i64-length form and zero-extends the byte count, so a caller cannot pass a raw i32 length
(#149, #151, #152). A second declaration beside them is a copy that can lose that rule,
so a `declare_intrinsic('llvm.mem...')` anywhere else under `sushi_lang/backend/` is
refused, and every declaration under `sushi_lang/` has an i64 length.

A byte size that goes to an allocation is `emit_byte_size` / `emit_byte_size_product` /
`emit_byte_size_sum` of the same module (#1429). They saturate, so the allocator answers
NULL (RE2021); a raw `add` / `mul` / `shl` wraps and gives a buffer that is too small.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "sushi_lang"
BACKEND = PACKAGE / "backend"

SEAM_MODULE = "backend/expressions/memory.py"

# The allocation entries, and the index of the argument that is the byte size.
_ALLOCATION_SIZE_ARG = {"emit_malloc": 2, "emit_realloc_call": 2, "emit_new": 1}
_RAW_ARITHMETIC = {"add", "mul", "shl"}

# An i32 length is a copy of the old form; `i64`, `ir.IntType(64)` and
# `ir.IntType(INT64_BIT_WIDTH)` are the i64 spellings.
_I32_LENGTH = re.compile(r"\bi32\b|IntType\(32\)|INT32_BIT_WIDTH")


def _mem_intrinsic_declarations(source: str) -> list[ast.Call]:
    """Every `declare_intrinsic` call that names an `llvm.mem*` intrinsic, or a name
    the scan cannot read."""
    calls = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "declare_intrinsic" and node.args):
            continue
        name = node.args[0]
        if not (isinstance(name, ast.Constant) and isinstance(name.value, str)) \
                or name.value.startswith("llvm.mem"):
            calls.append(node)
    return sorted(calls, key=lambda call: call.lineno)


def _every_declaration() -> list[tuple[str, ast.Call]]:
    """`(path under sushi_lang/, call)` for every declaration in the package."""
    return [(path.relative_to(PACKAGE).as_posix(), call)
            for path in sorted(PACKAGE.rglob("*.py"))
            for call in _mem_intrinsic_declarations(path.read_text(encoding="utf-8"))]


def _i32_length(call: ast.Call) -> str | None:
    """The length type of a declaration when it is an i32, else None."""
    if len(call.args) < 2 or not isinstance(call.args[1], ast.List) or not call.args[1].elts:
        return None
    length = ast.unparse(call.args[1].elts[-1])
    return length if _I32_LENGTH.search(length) else None


def test_no_mem_intrinsic_declared_outside_the_seam():
    found = [f"{rel}:{call.lineno}" for rel, call in _every_declaration()
             if rel.startswith("backend/") and rel != SEAM_MODULE]
    assert not found, (
        "declare llvm.mem* only in backend/expressions/memory.py; call "
        "emit_memcpy_bytes / emit_memmove_bytes / emit_memset_bytes:\n" + "\n".join(found))


def test_mem_intrinsics_declare_i64_length():
    found = [f"{rel}:{call.lineno}: length {_i32_length(call)!r}"
             for rel, call in _every_declaration() if _i32_length(call)]
    assert not found, (
        "llvm.mem* intrinsics must use an i64 (size_t) length; zero-extend the i32 "
        "size at the call site (issues #149/#151, docs/design/string-representation.md):\n"
        + "\n".join(found))


def test_the_seam_declares_the_three_intrinsics():
    source = (PACKAGE / SEAM_MODULE).read_text()
    assert "'llvm.memcpy'" in source and "'llvm.memmove'" in source
    assert "'llvm.memset'" in source
    assert len(_mem_intrinsic_declarations(source)) == 3


def test_the_gate_sees_a_declaration():
    source = '''
def shift(codegen, i8p, i64, i32):
    fn = codegen.module.declare_intrinsic(
        'llvm.memmove', [i8p, i8p, i64])
    other = codegen.module.declare_intrinsic(intrinsic_name, [i8p])
    codegen.module.declare_intrinsic('llvm.ctpop', [i64])
    codegen.module.declare_intrinsic('llvm.memset', [i8p, ir.IntType(8), i32])
'''
    calls = _mem_intrinsic_declarations(source)
    assert [call.lineno for call in calls] == [3, 5, 7]
    assert [_i32_length(call) for call in calls] == [None, None, "i32"]


def _is_raw_arithmetic(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in _RAW_ARITHMETIC)


def _raw_byte_sizes(source: str) -> list[int]:
    """The lines of a raw `add` / `mul` / `shl` whose value goes to an allocation size:
    in the argument, through a name of the same function, or through the return of a
    function of the same module."""
    functions = {node.name: node for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.FunctionDef)}

    def values_of(function: ast.FunctionDef, name: str) -> list[ast.expr]:
        values = []
        for node in ast.walk(function):
            if isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == name
                    for target in node.targets):
                values.append(node.value)
            elif (isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None
                  and isinstance(node.target, ast.Name) and node.target.id == name):
                values.append(node.value)
        return values

    def raw_source(expr: ast.expr, function: ast.FunctionDef, seen: set) -> ast.AST | None:
        if _is_raw_arithmetic(expr):
            return expr
        sources: list[tuple[ast.expr, ast.FunctionDef]] = []
        if isinstance(expr, ast.Name) and (function.name, expr.id) not in seen:
            seen.add((function.name, expr.id))
            sources = [(value, function) for value in values_of(function, expr.id)]
        elif (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
              and expr.func.id in functions and expr.func.id not in seen):
            seen.add(expr.func.id)
            callee = functions[expr.func.id]
            sources = [(node.value, callee) for node in ast.walk(callee)
                       if isinstance(node, ast.Return) and node.value is not None]
        for value, owner in sources:
            found = raw_source(value, owner, seen)
            if found is not None:
                return found
        return None

    lines = set()
    for function in functions.values():
        for node in ast.walk(function):
            if not isinstance(node, ast.Call):
                continue
            callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(
                node.func, "id", None)
            index = _ALLOCATION_SIZE_ARG.get(callee)
            if index is None or index >= len(node.args):
                continue
            found = raw_source(node.args[index], function, set())
            if found is not None:
                lines.add(found.lineno)
    return sorted(lines)


def test_allocation_sizes_use_the_byte_size_seam():
    found = [f"{path.relative_to(PACKAGE).as_posix()}:{line}"
             for path in sorted(BACKEND.rglob("*.py"))
             for line in _raw_byte_sizes(path.read_text(encoding="utf-8"))]
    assert not found, (
        "a byte size for an allocation is emit_byte_size / emit_byte_size_product / "
        "emit_byte_size_sum (backend/expressions/memory.py), not a raw add / mul / shl:\n"
        + "\n".join(found))


def test_the_gate_sees_a_raw_byte_size():
    source = '''
def repair(codegen, builder, size, i64):
    out = emit_malloc(codegen, builder, builder.mul(size, three))
    total = builder.add(size, one)
    emit_malloc(codegen, builder, total)
    emit_malloc(codegen, builder, emit_byte_size_sum(builder, size, one))
    index = builder.add(size, one)
    builder.gep(out, [index])

def _capacity(codegen, bounds):
    total = ir.Constant(i64, 0)
    for bound in bounds:
        total = codegen.builder.add(total, bound)
    return total

def interpolate(codegen, bounds):
    sb.emit_new(codegen, _capacity(codegen, bounds))
    emit_realloc_call(codegen, old, builder.shl(size, one))
'''
    assert _raw_byte_sizes(source) == [3, 4, 13, 18]
