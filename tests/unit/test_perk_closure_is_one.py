"""The superperk closure has one seam: `PerkTable.superperks_of` and `PerkTable.closure`.

`perk Loud: Named:` stores its direct superperks in `PerkDef.parents` (PC15 of
`docs/design/perk-contracts.md`). The relation is transitive, a cycle is cut (CE4021) and a
refused edge is cut (CE4024), so a walk of the edges that is not the table's can loop or
can read an edge the table refused. Thus no module walks the edges itself: it asks
`superperks_of`, `closure` or `direct_superperks`.

The scan parses each module under `sushi_lang/` and finds each read of `.parents`. The
class `PerkTable` is exempt. A function that reads the edges of ONE written perk as data
(to write it, to hash it, or to give each written name to the constraint walk) is in
`ALLOWED` with its reason. The parent maps of the instantiation walk
(`Monomorphizer.parents`, `InstantiationCollector.parents`) are a different field with the
same name; a read on `self`, `monomorphizer` or `instantiations` is that map.

A second check: only `PerkTable` defines `superperks_of` and `closure`.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
TABLE_FILE = "semantics/passes/collect/perks.py"
TABLE_CLASS = "PerkTable"
SEAM_FUNCTIONS = frozenset({"superperks_of", "closure"})
INSTANCE_PARENT_MAPS = frozenset({"self", "monomorphizer", "instantiations"})

#: (module under `sushi_lang/`, qualified function name) -> why it may read `.parents`.
ALLOWED: dict[tuple[str, str], str] = {
    ("semantics/ast_walk.py", "signature_constraints"):
        "gives each written superperk name to the one constraint walk (CE4003, CE4011, "
        "CE3010, the qualifier, --warn-unused)",
    ("compiler/fingerprint.py", "_perk_signature"):
        "hashes the written superperks of one perk",
    ("semantics/library_templates.py", "serialize_perk"):
        "writes the superperks of one perk into the library manifest",
}


def _base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


class _Scan(ast.NodeVisitor):
    def __init__(self, module: str, exempt: bool) -> None:
        self.module = module
        self.exempt = exempt
        self.scope: list[str] = []
        self.classes: list[str] = []
        self.reads: list[tuple[str, str, int]] = []
        self.seams: list[tuple[str, str, int]] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if node.name in SEAM_FUNCTIONS and self.classes[-1:] != [TABLE_CLASS]:
            self.seams.append((self.module, ".".join([*self.scope, node.name]), node.lineno))
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (node.attr == "parents"
                and _base_name(node.value) not in INSTANCE_PARENT_MAPS
                and not (self.exempt and TABLE_CLASS in self.classes)):
            self.reads.append((self.module, self._function(), node.lineno))
        self.generic_visit(node)

    def _function(self) -> str:
        names = []
        for name in self.scope:
            names.append(name)
            if name not in self.classes:
                break
        return ".".join(names)


def scan_source(source: str, module: str, exempt: bool = False) -> _Scan:
    visitor = _Scan(module, exempt and module == TABLE_FILE)
    visitor.visit(ast.parse(source, filename=module))
    return visitor


def _all() -> list[_Scan]:
    return [scan_source(path.read_text(encoding="utf-8"),
                        path.relative_to(ROOT).as_posix(), exempt=True)
            for path in sorted(ROOT.rglob("*.py"))]


def test_the_scan_sees_the_table_class():
    """The control: with no exemption, the scan finds the edge reads of `PerkTable`."""
    found = scan_source((ROOT / TABLE_FILE).read_text(encoding="utf-8"), TABLE_FILE).reads
    assert any(function.startswith(f"{TABLE_CLASS}.") for _m, function, _l in found), found


def test_the_scan_sees_each_pattern():
    """The controls: a perk read is flagged, an instantiation parent map is not."""
    flagged = scan_source("def f(perk):\n    return perk.parents\n", "control.py").reads
    assert [function for _m, function, _l in flagged] == ["f"]
    quiet = scan_source("def f(self, monomorphizer):\n"
                        "    return self.parents, monomorphizer.parents\n",
                        "control.py").reads
    assert quiet == []
    seam = scan_source("def closure(names):\n    return names\n", "control.py").seams
    assert [function for _m, function, _l in seam] == ["closure"]


def test_no_other_walk_of_the_superperk_edges():
    offenders = [f"{module}:{line} {function} reads .parents"
                 for scan in _all() for module, function, line in scan.reads
                 if (module, function) not in ALLOWED]
    assert not offenders, "\n".join(offenders)


def test_only_the_perk_table_defines_the_closure():
    offenders = [f"{module}:{line} defines {function}"
                 for scan in _all() for module, function, line in scan.seams]
    assert not offenders, "\n".join(offenders)


def test_each_allowed_entry_still_reads():
    """An entry that reads nothing any more is taken out of `ALLOWED`."""
    reading = {(module, function) for scan in _all() for module, function, _l in scan.reads}
    stale = sorted(set(ALLOWED) - reading)
    assert not stale, stale
