"""A stdlib allocation is checked before its pointer is used (#931).

`emit_checked_malloc` (`sushi_stdlib/src/string_helpers.py`) is the one seam: it calls
`malloc`, compares the answer with `null`, and branches to the one RE2021 block of the
function. This gate emits each function of the string methods
(`backend/runtime/string_methods.py`) into one module and reads each `call @malloc` in
it: the first instruction that uses the answer must be the `icmp eq` with `null`.

`UNCHECKED` names the functions that still allocate with no check. It is a ratchet: it may
only shrink, and a name that is checked now must go.
"""
from __future__ import annotations

import re

import llvmlite.ir as ir

from sushi_lang.backend.runtime.string_methods import FUNCTION_EMITTERS, emit_string_append

UNCHECKED: frozenset[str] = frozenset()

_DEFINE = re.compile(r'^define .*?@"?([A-Za-z0-9_.$]+)"?\(')
_MALLOC = re.compile(r'^\s*(%"[^"]+"|%[A-Za-z0-9_.$]+) = call i8\* @"?malloc"?\(')


def _functions(text: str) -> dict[str, list[str]]:
    bodies: dict[str, list[str]] = {}
    name = None
    for line in text.splitlines():
        match = _DEFINE.match(line)
        if match:
            name = match.group(1)
            bodies[name] = []
        elif line.startswith("}"):
            name = None
        elif name is not None:
            bodies[name].append(line)
    return bodies


def _uses(line: str, value: str) -> bool:
    return re.search(re.escape(value) + r'(?![A-Za-z0-9_.$"])', line) is not None


def _first_use_is_a_null_check(body: list[str], index: int, value: str) -> bool:
    for line in body[index + 1:]:
        if _uses(line, value):
            return re.match(r'^\s*%\S+ = icmp eq i8\* ' + re.escape(value) + r', null$',
                            line) is not None
    return False


def _emitted_module() -> ir.Module:
    module = ir.Module(name="string_methods")
    for emit in FUNCTION_EMITTERS.values():
        emit(module)
    emit_string_append(module)
    return module


def _unchecked_functions() -> set[str]:
    found: set[str] = set()
    for name, body in _functions(str(_emitted_module())).items():
        for index, line in enumerate(body):
            match = _MALLOC.match(line)
            if match and not _first_use_is_a_null_check(body, index, match.group(1)):
                found.add(name)
    return found


def test_the_gate_sees_a_malloc_call():
    text = str(_emitted_module())
    assert any(_MALLOC.match(line) for line in text.splitlines())


def test_every_stdlib_malloc_is_checked_before_use():
    found = _unchecked_functions()
    assert found <= UNCHECKED, sorted(found - UNCHECKED)
    assert UNCHECKED <= found, f"checked now, remove from UNCHECKED: {sorted(UNCHECKED - found)}"


def test_the_strings_unit_verifies():
    """A checked malloc splits its block, so a phi after it must name the new block."""
    from llvmlite import binding as llvm

    llvm.parse_assembly(str(_emitted_module())).verify()
