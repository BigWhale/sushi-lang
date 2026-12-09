"""The perk implementation table is the one reader of a held implementation (#1472).

`PerkImplementationTable.held()` gives each held implementation and
`PerkImplementationTable.methods_of()` gives their methods; `GenericPerkImplTable.held()`
and `GenericPerkImplTable.template_methods()` are the same pair for the generic-target
templates. A later dimension of a perk method (a `static` marker, a default body) goes
into these functions only, so no other module may walk the table or the methods of a held
implementation itself.

The scan parses each module under `sushi_lang/` and finds:

- a read of `.implementations` (the dict of the table);
- a read of `.by_perk`, of `.by_type` on a perk implementation table, or of `.by_base` on
  the generic-target templates;
- a read of `.methods` on an implementation: `impl.methods`, `perk_impl.methods`,
  `template.impl.methods`.

The table classes are exempt. A function that reads the AST of ONE written block, or the
declaration lists of a unit, is in `ALLOWED` with its reason.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
TABLE_FILE = "semantics/passes/collect/perks.py"
TABLE_CLASSES = ("PerkImplementationTable", "GenericPerkImplTable")
PERK_TABLE_NAMES = frozenset({"perk_impls", "perk_impl_table"})
TEMPLATE_TABLE_NAMES = frozenset({"generic_perk_impls"})

#: (module under `sushi_lang/`, qualified function name) -> the reason it may read.
ALLOWED: dict[tuple[str, str], str] = {
    # The `Drop` set: the one sanctioned set accessor of each layer (#791). The gate
    # `test_drop_set_has_one_reader_per_layer.py` holds these two readers.
    ("semantics/drop_set.py", "drop_type_names"): "the Drop set accessor, semantic layer",
    ("backend/ownership.py", "drops_of"): "the Drop set accessor, back end",
    # Checks of ONE written block, which read the AST of that block.
    ("semantics/passes/types/perks.py", "validate_perk_implementation"):
        "checks one written block against its perk",
    ("semantics/passes/types/perks.py", "meets_an_extension"):
        "checks one written block against the extensions",
    ("semantics/passes/types/perks.py", "_extensions_beside"):
        "checks one written block against the extensions",
    ("semantics/passes/types/perks.py", "_reject_name_conflicts"):
        "checks one written block against the extensions",
    ("semantics/passes/collect/perks.py", "PerkCollector._reject_static_in_impl"):
        "checks one written block",
    ("semantics/passes/collect/perks.py", "PerkCollector._reject_type_params_in_impl"):
        "checks one written block",
    ("semantics/passes/collect/perks.py", "PerkCollector._reject_shared_name"):
        "compares one written block with the written blocks and templates beside it",
    ("semantics/passes/collect/perks.py", "PerkCollector._refuse_methods"):
        "records the methods of one refused written block",
    ("semantics/passes/collect/perks.py", "PerkCollector._add_template"):
        "files one written template",
    ("semantics/passes/collect/perks.py", "PerkCollector._collect_perk_impl"):
        "collects one written block",
    ("semantics/passes/types/signatures.py", "validate_perk_template_bodies"):
        "checks the bodies of one written template",
    ("semantics/passes/types/signatures.py", "validate_perk_implementation_method"):
        "checks the signatures of one written block",
    ("semantics/passes/types/templates.py", "check_perk_template"):
        "checks one written template against its header",
    ("semantics/passes/scope.py", "ScopeAnalyzer._check_perk_implementation"):
        "walks the bodies of one block of the unit",
    # Walks of the declaration lists of ONE unit (its AST), not of the table.
    ("semantics/decl_table.py", "_Builder.unit"): "reads the declaration lists of one unit",
    ("semantics/ast_walk.py", "bodied_with_owner"): "walks the declarations of one unit",
    ("semantics/ast_walk.py", "signature_types"): "walks the signatures of one block",
    ("semantics/unused.py", "_methods_of"): "reads the declarations of one unit",
    ("semantics/shir/lowering.py", "_written_template_members"):
        "reads the declaration lists of one unit",
    ("semantics/shir/lowering.py", "_perk_owners"):
        "reads the declaration lists of one unit; a refused template is in them and "
        "not in the table",
    ("semantics/generics/instantiate/functions.py", "FunctionCollector.collect_from_perk_impl"):
        "walks the bodies of one block of the unit",
    ("compiler/fingerprint.py", "_perk_impl_signatures"):
        "hashes the declarations of one unit, before the table exists",
    ("semantics/library_templates.py", "serialize_perk_impl"):
        "writes one block into the library manifest",
    ("semantics/library_templates.py", "serialize_generic_perk_impl"):
        "writes one template into the library manifest",
    ("semantics/generics/extensions.py", "monomorphize_perk_impl"):
        "cuts the copy of one template",
}


def _base_name(node: ast.expr) -> str | None:
    """The last name of an expression: `perk_impls` for `self.tables.perk_impls`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _names_an_impl(node: ast.expr) -> bool:
    """`impl`, `perk_impl`, or anything `.impl`."""
    if isinstance(node, ast.Attribute):
        return node.attr == "impl"
    return isinstance(node, ast.Name) and (node.id == "impl" or node.id.endswith("_impl"))


def is_a_read(node: ast.Attribute) -> bool:
    if node.attr == "implementations" or node.attr == "by_perk":
        return True
    if node.attr == "by_type":
        return _base_name(node.value) in PERK_TABLE_NAMES
    if node.attr == "by_base":
        return _base_name(node.value) in TEMPLATE_TABLE_NAMES
    if node.attr == "methods":
        return _names_an_impl(node.value)
    return False


class _Scan(ast.NodeVisitor):
    def __init__(self, module: str, exempt: tuple[str, ...]) -> None:
        self.module = module
        self.exempt = exempt
        self.scope: list[str] = []
        self.classes: list[str] = []
        self.found: list[tuple[str, str, int, str]] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (is_a_read(node) and not any(name in self.exempt for name in self.classes)):
            self.found.append((self.module, self._function(), node.lineno, node.attr))
        self.generic_visit(node)

    def _function(self) -> str:
        """The qualified name of the outermost function, with its class."""
        names = []
        for name in self.scope:
            names.append(name)
            if name not in self.classes:
                break
        return ".".join(names)


def scan(path: Path, exempt: tuple[str, ...]) -> list[tuple[str, str, int, str]]:
    module = path.relative_to(ROOT).as_posix()
    visitor = _Scan(module, exempt if module == TABLE_FILE else ())
    visitor.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return visitor.found


def _all_reads() -> list[tuple[str, str, int, str]]:
    found = []
    for path in sorted(ROOT.rglob("*.py")):
        found.extend(scan(path, TABLE_CLASSES))
    return found


def test_the_scan_sees_the_table_classes():
    """The control: with no exemption, the scan finds the reads inside the table classes."""
    found = scan(ROOT / TABLE_FILE, ())
    functions = {function for _module, function, _line, _attr in found}
    assert any(f.startswith("PerkImplementationTable.") for f in functions), found
    assert any(f.startswith("GenericPerkImplTable.") for f in functions), found


def test_no_other_reader_of_a_held_implementation():
    offenders = [f"{module}:{line} {function} reads .{attr}"
                 for module, function, line, attr in _all_reads()
                 if (module, function) not in ALLOWED]
    assert not offenders, "\n".join(offenders)


def test_each_allowed_entry_still_reads():
    """An entry that reads nothing any more is taken out of `ALLOWED`."""
    reading = {(module, function) for module, function, _line, _attr in _all_reads()}
    stale = sorted(set(ALLOWED) - reading)
    assert not stale, stale
