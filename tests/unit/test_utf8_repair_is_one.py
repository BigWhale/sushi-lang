"""Bytes from outside the program become a string at ONE seam: `emit_utf8_repair` in
`backend/string_repair.py` (Ruling R7 a2, docs/design/string-representation.md).

Every `string` holds valid UTF-8. argv and the answer of a C function of the type `string`
are bytes that the program did not make, so each goes through the repair: valid bytes stay,
and each maximal bad subsequence becomes U+FFFD. A second repair would be a second rule
for a bad byte, and a C string copied with no repair would break the promise.

Bytes from outside the program that are not repaired are checked: `string.from_bytes` and
`ptr.to_string` answer `string | Utf8Error` through ONE emitter, `emit_checked_text`. There
is no unchecked conversion of bytes to a string: no method of `u8[]` makes a string.

The gate holds these facts:
- `string_repair.py` is the one module that defines `emit_utf8_repair` and names the
  helper `sushi_utf8_repair`;
- the argv conversion (`runtime/args.py`), the C answer (`slir/foreign.py`,
  `_pointer_value`) and the stdlib-only intrinsic `__sushi_string_repaired`
  (`slir/intrinsics.py`, `_string_repaired`) call `emit_utf8_repair`;
- only `src_sushi/io/files.sushi` (directory names) calls `__sushi_string_repaired`, and no
  stdlib Sushi source declares `strstr` (the old trick that reached the repair through a C
  answer);
- only `src_sushi/collections/string_builder.sushi` (`StringBuilder.finish`, whose bytes are
  valid UTF-8 by construction), `src_sushi/collections/strings.sushi` (`radix_digits`, ASCII
  digits), `src_sushi/encoding/base64.sushi`, `src_sushi/encoding/hex.sushi`,
  `src_sushi/cli/term.sushi` (`Graphemes.next`, a cluster of a valid text, and `cut`,
  whole pieces of a valid text) and `src_sushi/time/date.sushi` (`to_rfc3339`, ASCII digits
  and separators) call `__sushi_string_from_valid_bytes`;
- no module of the backend other than `string_repair.py` writes the bytes of U+FFFD;
- the checked string (`emit_checked_text`) has two callers: `string.from_bytes`
  (`slir/intrinsics.py`, `_string_from_bytes`) and `ptr.to_string` (`slir/foreign.py`,
  `emit_foreign_ptr_method`);
- the raw copy of a C string (`_c_string_copy`) has one caller, `emit_foreign_ptr_method`,
  which gives the copy to `emit_checked_text`;
- the string view of a C string (`emit_cstr_to_fat_pointer`) has two callers, the number
  formatters, whose bytes the program makes;
- the old unchecked emitters (`emit_cstr_to_owned_fat_pointer`,
  `emit_byte_array_to_string`, `emit_byte_array_to_string_checked`) are gone.
"""
from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "sushi_lang" / "backend"
SEAM = BACKEND / "string_repair.py"
ENTRY = "emit_utf8_repair"
HELPER_SYMBOL = "sushi_utf8_repair"
REPAIRED_ENTRY_POINTS = {
    BACKEND / "runtime" / "args.py": "populate_string_array_from_argv",
    BACKEND / "slir" / "foreign.py": "_pointer_value",
    BACKEND / "slir" / "intrinsics.py": "_string_repaired",
}
STDLIB_SUSHI = BACKEND.parent / "sushi_stdlib" / "src_sushi"
REPAIR_INTRINSIC = "__sushi_string_repaired"
REPAIR_INTRINSIC_CALLERS = {STDLIB_SUSHI / "io" / "files.sushi"}
VALID_BYTES_INTRINSIC = "__sushi_string_from_valid_bytes"
VALID_BYTES_INTRINSIC_CALLERS = {
    STDLIB_SUSHI / "cli" / "term.sushi",
    STDLIB_SUSHI / "collections" / "string_builder.sushi",
    STDLIB_SUSHI / "collections" / "strings.sushi",
    STDLIB_SUSHI / "encoding" / "base64.sushi",
    STDLIB_SUSHI / "encoding" / "hex.sushi",
    STDLIB_SUSHI / "time" / "date.sushi",
}
FOREIGN = BACKEND / "slir" / "foreign.py"
CHECKED_TEXT = "emit_checked_text"
CHECKED_TEXT_CALLERS = {
    (BACKEND / "slir" / "intrinsics.py", "_string_from_bytes"),
    (FOREIGN, "emit_foreign_ptr_method"),
}
RAW_COPY = "_c_string_copy"
RAW_COPY_CALLERS = {(FOREIGN, "emit_foreign_ptr_method")}
C_STRING_VIEW = "emit_cstr_to_fat_pointer"
C_STRING_VIEW_CALLERS = {
    (BACKEND / "runtime" / "formatting.py", "emit_integer_to_string"),
    (BACKEND / "runtime" / "formatting.py", "emit_float_to_string"),
}
GONE = ("emit_cstr_to_owned_fat_pointer", "emit_byte_array_to_string",
        "emit_byte_array_to_string_checked")
REPLACEMENT = (0xEF, 0xBF, 0xBD)


def _backend_modules() -> list[Path]:
    return sorted(p for p in BACKEND.rglob("*.py") if "__pycache__" not in p.parts)


def _functions(tree: ast.AST) -> list[ast.FunctionDef]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]


def _called_names(fn: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
    return names


def test_the_seam_is_defined_once():
    owners = [path for path in _backend_modules()
              if any(fn.name == ENTRY for fn in _functions(ast.parse(path.read_text())))]
    assert owners == [SEAM]


def test_the_helper_symbol_is_named_once():
    owners = [path for path in _backend_modules() if f'"{HELPER_SYMBOL}"' in path.read_text()]
    assert owners == [SEAM]


def test_argv_and_the_c_answer_call_the_seam():
    for path, name in REPAIRED_ENTRY_POINTS.items():
        functions = {fn.name: fn for fn in _functions(ast.parse(path.read_text()))}
        assert name in functions, f"{path.name}: no function '{name}'"
        assert ENTRY in _called_names(functions[name]), (
            f"{path.name}:{name} makes a string of outside bytes with no {ENTRY}")


def _writes_the_replacement(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Tuple):
            values = tuple(e.value for e in node.elts if isinstance(e, ast.Constant))
            if values == REPLACEMENT:
                return True
    return False


def test_no_second_repair():
    writers = [path for path in _backend_modules()
               if _writes_the_replacement(ast.parse(path.read_text()))]
    assert writers == [SEAM]


def _callers(name: str) -> set[tuple[Path, str]]:
    callers = set()
    for path in _backend_modules():
        for fn in _functions(ast.parse(path.read_text())):
            if fn.name != name and name in _called_names(fn):
                callers.add((path, fn.name))
    return callers


def test_the_checked_string_has_two_callers():
    assert _callers(CHECKED_TEXT) == CHECKED_TEXT_CALLERS


def test_the_raw_c_string_copy_goes_to_the_check():
    assert _callers(RAW_COPY) == RAW_COPY_CALLERS
    for path, name in RAW_COPY_CALLERS:
        functions = {fn.name: fn for fn in _functions(ast.parse(path.read_text()))}
        assert CHECKED_TEXT in _called_names(functions[name])


def test_the_c_string_view_has_only_the_number_formatters():
    assert _callers(C_STRING_VIEW) == C_STRING_VIEW_CALLERS


def test_no_unchecked_conversion_is_left():
    for path in _backend_modules():
        text = path.read_text()
        for name in GONE:
            assert name not in text, f"{path.name} names {name}"


def test_the_repair_intrinsic_has_one_stdlib_caller():
    callers = {path for path in STDLIB_SUSHI.rglob("*.sushi")
               if f"{REPAIR_INTRINSIC}(" in path.read_text()}
    assert callers == REPAIR_INTRINSIC_CALLERS


def test_the_valid_bytes_intrinsic_has_one_stdlib_caller():
    callers = {path for path in STDLIB_SUSHI.rglob("*.sushi")
               if f"{VALID_BYTES_INTRINSIC}(" in path.read_text()}
    assert callers == VALID_BYTES_INTRINSIC_CALLERS


def test_no_stdlib_source_reaches_the_repair_through_strstr():
    users = [path for path in STDLIB_SUSHI.rglob("*.sushi") if '"strstr"' in path.read_text()]
    assert users == []
