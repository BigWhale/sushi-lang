"""The flags field of the string value has one home: `backend/string_layout.py`.

The string is `{i8* data, i64 size, i8 flags}`. The field holds two bits, `OWNED_BIT` and
`ASCII_BIT`. A raw test such as `flags != 0` reads the ASCII bit as the owned bit, and a raw
write of `1` clears the ASCII bit. `owned_of`, `ascii_of`, `with_flags`, `string_value` and
`string_constant` are the entries. Outside the seam, this gate refuses:

- an `extract_value` / `insert_value` of field 2 whose aggregate is named as a string
  (`s`, `fat`, `str1`, `str_...`, `...string...`, `text...`), or whose result or `name=`
  names a flag (`owned`, `ascii`, `flag`);
- a GEP to field 2 of an address named as a string;
- a use of `FLAGS_FIELD`.

The scan reads names, so it cannot see a site that names nothing; `KNOWN_OTHER` lists the
sites that read field 2 of a struct that is NOT a string.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "sushi_lang"
SEAM_MODULE = "backend/string_layout.py"

_STRING_NAME = re.compile(
    r"^(s|fat|str\d*|str_\w*|\w*_str|\w*string\w*|text\w*|\w*_text)$", re.I)
_FLAG_NAME = re.compile(r"owned|ascii|flag", re.I)

# (path under sushi_lang/, the `name=` or the target) of a field-2 access of a struct
# that is not a string.
KNOWN_OTHER = {
    ("backend/destructors.py", "closure_drop"),
}


def _root_name(node: ast.AST) -> str:
    """The last name of an expression: `func.args[0]` gives `args`, `self.lhs` gives `lhs`."""
    while True:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        if isinstance(node, ast.Subscript):
            node = node.value
            continue
        return ""


def _is_field_two(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and node.value == 2:
        return True
    return isinstance(node, ast.Name) and node.id == "FLAGS_FIELD"


def _gep_index_is_two(node: ast.AST) -> bool:
    """`ir.Constant(i32, 2)`, `two`, `TWO_I32` or `2`."""
    if _is_field_two(node):
        return True
    if isinstance(node, ast.Name):
        return node.id.lower() in {"two", "two_i32"}
    return (isinstance(node, ast.Call) and len(node.args) == 2 and _is_field_two(node.args[1])
            and isinstance(node.func, ast.Attribute) and node.func.attr == "Constant")


def _keyword(call: ast.Call, name: str) -> str:
    for keyword in call.keywords:
        if keyword.arg == name and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value)
    return ""


def raw_flag_sites(source: str) -> list[tuple[int, str]]:
    """`(line, label)` of each raw access to the flags field."""
    targets: dict[int, str] = {}
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            targets[node.value.lineno] = node.targets[0].id
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "FLAGS_FIELD":
            found.append((node.lineno, "FLAGS_FIELD"))
            continue
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        attr = node.func.attr
        label = _keyword(node, "name") or targets.get(node.lineno, "")
        index = {"extract_value": 1, "insert_value": 2}.get(attr)
        if index is not None and len(node.args) > index and _is_field_two(node.args[index]):
            if _STRING_NAME.match(_root_name(node.args[0])) or _FLAG_NAME.search(label):
                found.append((node.lineno, label or ast.unparse(node.args[0])))
        elif attr == "gep" and len(node.args) >= 2 and isinstance(node.args[1], ast.List) \
                and len(node.args[1].elts) == 2 and _gep_index_is_two(node.args[1].elts[1]):
            if _STRING_NAME.match(_root_name(node.args[0])):
                found.append((node.lineno, label or ast.unparse(node.args[0])))
    return sorted(set(found))


def test_no_raw_string_flag_access_outside_the_seam():
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        if rel == SEAM_MODULE:
            continue
        for line, label in raw_flag_sites(path.read_text(encoding="utf-8")):
            if (rel, label) not in KNOWN_OTHER:
                found.append(f"{rel}:{line}: {label}")
    assert not found, (
        "read and write the string flags through backend/string_layout.py (owned_of, "
        "ascii_of, with_flags, string_value, string_constant):\n" + "\n".join(found))


def test_the_known_other_sites_exist():
    for rel, label in KNOWN_OTHER:
        labels = {site[1] for site in raw_flag_sites((PACKAGE / rel).read_text())}
        assert label in labels, f"{rel}: {label} is no longer a field-2 site; remove the row"


def test_the_gate_sees_a_raw_site():
    source = '''
def emit(builder, func, text, fat, closure):
    owned = builder.extract_value(func.args[0], 2, name="owned")
    flag = builder.extract_value(fat, 2)
    builder.insert_value(fat, one, 2)
    builder.gep(text_ptr, [zero, ir.Constant(i32, 2)])
    builder.extract_value(value, FLAGS_FIELD)
    drop = builder.extract_value(closure, 2, name="closure_drop")
    data = builder.extract_value(fat, 0)
'''
    assert [line for line, _ in raw_flag_sites(source)] == [3, 4, 5, 6, 7]
