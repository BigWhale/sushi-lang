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

#: (module under `sushi_lang/`, qualified function name, attribute) -> the reason it may
#: read that attribute.
ALLOWED: dict[tuple[str, str, str], str] = {
    # The `Drop` set: the one sanctioned set accessor of each layer (#791). The gate
    # `test_drop_set_has_one_reader_per_layer.py` holds these two readers.
    ("semantics/drop_set.py", "drop_type_names", "by_perk"): "the Drop set accessor, semantic layer",
    ("backend/ownership.py", "drops_of", "by_perk"): "the Drop set accessor, back end",
    # Checks of ONE written block, which read the AST of that block.
    ("semantics/passes/types/perks.py", "validate_perk_implementation", "methods"):
        "checks one written block against its perk",
    ("semantics/passes/types/perks.py", "meets_an_extension", "methods"):
        "checks one written block against the extensions",
    ("semantics/passes/types/perks.py", "_extensions_beside", "methods"):
        "checks one written block against the extensions",
    ("semantics/passes/types/perks.py", "_reject_name_conflicts", "methods"):
        "checks one written block against the extensions",
    ("semantics/passes/collect/perks.py", "PerkCollector._reject_static_in_impl", "methods"):
        "checks one written block",
    ("semantics/passes/collect/perks.py", "PerkCollector._reject_type_params_in_impl", "methods"):
        "checks one written block",
    ("semantics/passes/collect/perks.py", "PerkCollector._reject_shared_name", "methods"):
        "compares one written block with the written blocks and templates beside it",
    ("semantics/passes/collect/perks.py", "PerkCollector._refuse_methods", "methods"):
        "records the methods of one refused written block",
    ("semantics/passes/collect/perks.py", "PerkCollector._add_template", "methods"):
        "files one written template",
    ("semantics/passes/collect/perks.py", "PerkCollector._collect_perk_impl", "methods"):
        "collects one written block",
    ("semantics/passes/types/signatures.py", "validate_perk_template_bodies", "methods"):
        "checks the bodies of one written template",
    ("semantics/passes/types/signatures.py", "validate_perk_implementation_method", "methods"):
        "checks the signatures of one written block",
    ("semantics/passes/types/templates.py", "check_perk_template", "methods"):
        "checks one written template against its header",
    ("semantics/passes/scope.py", "ScopeAnalyzer._check_perk_implementation", "methods"):
        "walks the bodies of one block of the unit",
    # Walks of the declaration lists of ONE unit (its AST), not of the table.
    ("semantics/decl_table.py", "_Builder.unit", "methods"): "reads the declaration lists of one unit",
    ("semantics/ast_walk.py", "bodied_with_owner", "methods"): "walks the declarations of one unit",
    ("semantics/ast_walk.py", "signature_types", "methods"): "walks the signatures of one block",
    ("semantics/unused.py", "_methods_of", "methods"): "reads the declarations of one unit",
    ("semantics/shir/lowering.py", "_written_template_members", "methods"):
        "reads the declaration lists of one unit",
    ("semantics/shir/lowering.py", "_perk_owners", "methods"):
        "reads the declaration lists of one unit; a refused template is in them and "
        "not in the table",
    ("semantics/generics/instantiate/functions.py", "FunctionCollector.collect_from_perk_impl", "methods"):
        "walks the bodies of one block of the unit",
    ("compiler/fingerprint.py", "_perk_impl_signatures", "methods"):
        "hashes the declarations of one unit, before the table exists",
    ("semantics/library_templates.py", "serialize_perk_impl", "methods"):
        "writes one block into the library manifest",
    ("semantics/library_templates.py", "serialize_generic_perk_impl", "methods"):
        "writes one template into the library manifest",
    ("semantics/generics/extensions.py", "monomorphize_perk_impl", "methods"):
        "cuts the copy of one template",
    ("semantics/semantic_analyzer.py", "SemanticAnalyzer._adopt_perk_copy", "methods"):
        "reads the one copy block that it places and lowers",
    ("semantics/shir/lowering.py", "lower_copy", "methods"):
        "reads the one copy block that it places and lowers",
}


def _base_name(node: ast.expr) -> str | None:
    """The last name of an expression: `perk_impls` for `self.tables.perk_impls`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _names_an_impl(node: ast.expr) -> bool:
    """`impl`, `perk_impl`, `copy`, `perk_copy`, or anything `.impl`."""
    if isinstance(node, ast.Attribute):
        return node.attr == "impl"
    return isinstance(node, ast.Name) and (
        node.id in ("impl", "copy") or node.id.endswith(("_impl", "_copy")))


class _Locals:
    """The names one function binds to a table, or to the answer of `.get()` on one. A
    nested function sees the names of the function around it."""

    def __init__(self, function: ast.AST, outer: "_Locals | None" = None) -> None:
        assigns = [(node.targets[0].id, node.value) for node in ast.walk(function)
                   if isinstance(node, ast.Assign) and len(node.targets) == 1
                   and isinstance(node.targets[0], ast.Name)]
        self.perk_tables = {name for name, value in assigns
                            if _base_name(value) in PERK_TABLE_NAMES}
        self.template_tables = {name for name, value in assigns
                                if _base_name(value) in TEMPLATE_TABLE_NAMES}
        self.held: set[str] = set()
        if outer is not None:
            self.perk_tables |= outer.perk_tables
            self.template_tables |= outer.template_tables
            self.held |= outer.held
        self.held |= {name for name, value in assigns if self.is_a_get(value)}

    def is_a_perk_table(self, node: ast.expr) -> bool:
        return _base_name(node) in PERK_TABLE_NAMES or (
            isinstance(node, ast.Name) and node.id in self.perk_tables)

    def is_a_template_table(self, node: ast.expr) -> bool:
        return _base_name(node) in TEMPLATE_TABLE_NAMES or (
            isinstance(node, ast.Name) and node.id in self.template_tables)

    def is_a_get(self, node: ast.expr) -> bool:
        """`perk_impls.get(...)`: it answers a held implementation."""
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get" and self.is_a_perk_table(node.func.value))

    def is_a_read(self, node: ast.Attribute) -> bool:
        if node.attr in ("implementations", "by_perk"):
            return True
        if node.attr == "by_type":
            return self.is_a_perk_table(node.value)
        if node.attr == "by_base":
            return self.is_a_template_table(node.value)
        if node.attr == "methods":
            return (_names_an_impl(node.value) or self.is_a_get(node.value)
                    or (isinstance(node.value, ast.Name) and node.value.id in self.held))
        return False


_MODULE_LOCALS = _Locals(ast.Module(body=[], type_ignores=[]))


class _Scan(ast.NodeVisitor):
    def __init__(self, module: str, exempt: tuple[str, ...]) -> None:
        self.module = module
        self.exempt = exempt
        self.scope: list[str] = []
        self.classes: list[str] = []
        self.locals: list[_Locals] = [_MODULE_LOCALS]
        self.found: list[tuple[str, str, int, str]] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self.locals.append(_Locals(node, self.locals[-1]))
        self.generic_visit(node)
        self.locals.pop()
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (self.locals[-1].is_a_read(node)
                and not any(name in self.exempt for name in self.classes)):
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


def scan_source(source: str, module: str,
                exempt: tuple[str, ...] = ()) -> list[tuple[str, str, int, str]]:
    visitor = _Scan(module, exempt if module == TABLE_FILE else ())
    visitor.visit(ast.parse(source, filename=module))
    return visitor.found


def scan(path: Path, exempt: tuple[str, ...]) -> list[tuple[str, str, int, str]]:
    module = path.relative_to(ROOT).as_posix()
    return scan_source(path.read_text(encoding="utf-8"), module, exempt)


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


#: The controls of the patterns: each source must give one read of the attribute.
CONTROLS = {
    "a .get() call": ("def f(tables):\n"
                      "    return tables.perk_impls.get(t, p).methods\n", "methods"),
    "a local set from .get()": ("def f(tables):\n"
                                "    found = tables.perk_impls.get(t, p)\n"
                                "    return found.methods\n", "methods"),
    "an alias of the table, by_type": ("def f(v):\n"
                                       "    perks = v.perk_impl_table\n"
                                       "    return perks.by_type\n", "by_type"),
    "an alias of the table, implementations": ("def f(v):\n"
                                               "    perks = v.perk_impl_table\n"
                                               "    return perks.implementations\n",
                                               "implementations"),
    "an alias of the templates, by_base": ("def f(v):\n"
                                           "    templates = v.tables.generic_perk_impls\n"
                                           "    return templates.by_base\n", "by_base"),
    "a copy": ("def f(copy):\n"
               "    return copy.methods\n", "methods"),
}


def test_the_scan_sees_each_pattern():
    """The control of each pattern: the scan flags the read in a small source."""
    missed = [name for name, (source, attr) in CONTROLS.items()
              if [read[3] for read in scan_source(source, "control.py")] != [attr]]
    assert not missed, missed


def test_no_other_reader_of_a_held_implementation():
    offenders = [f"{module}:{line} {function} reads .{attr}"
                 for module, function, line, attr in _all_reads()
                 if (module, function, attr) not in ALLOWED]
    assert not offenders, "\n".join(offenders)


def test_each_allowed_entry_still_reads():
    """An entry that reads nothing any more is taken out of `ALLOWED`."""
    reading = {(module, function, attr) for module, function, _line, attr in _all_reads()}
    stale = sorted(set(ALLOWED) - reading)
    assert not stale, stale
