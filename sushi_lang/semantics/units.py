"""Unit management system for multi-file compilation."""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Optional
from enum import Enum

from sushi_lang.semantics.ast import Program, FuncDef, ConstDef
from sushi_lang.internals.report import Reporter
from sushi_lang.internals import errors as er
from sushi_lang.semantics.error_reporter import PassErrorReporter
from sushi_lang.semantics.stdlib_registry import SOURCE_STDLIB_MODULES


class SymbolType(Enum):
    """Types of symbols that can be exported from units."""
    FUNCTION = "function"
    CONSTANT = "constant"


@dataclass
class Symbol:
    """Represents a symbol (function or constant) exported from a unit."""
    name: str
    symbol_type: SymbolType
    unit_name: str              # Which unit this symbol comes from
    definition: FuncDef | ConstDef  # Reference to the actual AST node


@dataclass
class Unit:
    """Represents a single .sushi compilation unit (file)."""
    name: str                       # Unit name like "math/integer"
    file_path: Path                 # Absolute path to the .sushi file
    ast: Optional[Program]          # Parsed AST (None until loaded)
    dependencies: List[str]         # Other unit names this depends on (from use statements)
    # Symbols exported by this unit. ONE reader: `compiler/fingerprint.py`, which
    # folds them into the cache digest. It is not a visibility rule -- every
    # question of who may name what is `semantics/visibility.py`'s.
    public_symbols: Dict[str, Symbol]
    # Set on every unit whose code the CONSUMER did not write -- a source library's
    # unit, and a bundled Sushi-source stdlib module. Every diagnostic raised against
    # the unit carries it as a note, so a consumer is never shown a bare error about
    # code they did not write, and the `docs` pass skips the unit entirely.
    provenance: Optional[str] = None
    # True only for a unit that came out of a `.slib`. A bundled stdlib module carries a
    # provenance as well, so provenance alone cannot answer "is this a library": the two
    # are different questions, and `generics/synthesis.py` needs this one.
    from_library: bool = False
    # The unit the compiler was pointed at. A synthesized instance goes here, which used
    # to be spelled "the first unit of the compilation order" and was only the same thing
    # while that order put a dependent before its dependency.
    is_entry: bool = False
    # The file's text, for a per-unit Reporter's caret line. Filled at construction where
    # the caller already holds it, read once on first ask otherwise: four per-unit pass
    # loops each want a Reporter, and each used to re-read the file (#599).
    source: Optional[str] = None
    # The digest of the `.slib` file of a source library unit, which its object key holds.
    library_digest: Optional[str] = None
    # True for a bundled stdlib module whose AST came from the per-user AST cache
    # (`compiler/ast_cache.py`), with no parse.
    from_ast_cache: bool = False
    # True for a bundled stdlib module that the build loads only for the methods that it
    # declares on the built-in types (R1). It leaves the build after the analysis when no
    # call of a kept unit reaches it (`pipeline.drop_unreached_method_units`).
    for_methods: bool = False

    def __post_init__(self):
        """Initialize computed fields after dataclass creation."""
        if self.ast is None:
            self.dependencies = []
            self.public_symbols = {}
        else:
            self._extract_dependencies()
            self._extract_public_symbols()

    def _extract_dependencies(self) -> None:
        """Extract dependency unit names from use statements in the AST."""
        if self.ast is None:
            self.dependencies = []
            return

        # Only include source file dependencies (not stdlib or library imports)
        # Stdlib imports are handled by stdlib_linker
        # A library unit comes from its .slib, not from a source file of the build
        self.dependencies = [
            use_stmt.path for use_stmt in self.ast.uses
            if not use_stmt.is_stdlib and not use_stmt.is_library
        ]

    def _extract_public_symbols(self) -> None:
        """Extract public symbols (functions and constants) from the AST.

        A constant used to enter unconditionally, because every constant was public.
        Now that one carries a marker, an unmarked constant is this unit's own and
        leaves nothing behind here: it is not an export, it does not invalidate a
        consumer's cache, and a name clash with another unit's private is an ordinary
        duplicate (CE0105) rather than an export nobody can name.
        """
        if self.ast is None:
            self.public_symbols = {}
            return

        symbols = {}

        for func in self.ast.functions:
            if func.is_public:
                symbol = Symbol(
                    name=func.name,
                    symbol_type=SymbolType.FUNCTION,
                    unit_name=self.name,
                    definition=func
                )
                symbols[func.name] = symbol

        for const in self.ast.constants:
            if const.is_public:
                symbol = Symbol(
                    name=const.name,
                    symbol_type=SymbolType.CONSTANT,
                    unit_name=self.name,
                    definition=const
                )
                symbols[const.name] = symbol

        self.public_symbols = symbols

    @property
    def is_bundled_stdlib(self) -> bool:
        """A bundled stdlib module written in Sushi: it has a provenance, it is not from
        a library, and it is named in `SOURCE_STDLIB_MODULES`. The name alone does not
        answer this, because a user unit can take a stdlib module name, and that unit
        has no provenance. A provenance alone does not answer it either, because a
        source library's unit carries one too."""
        return (self.provenance is not None and not self.from_library
                and self.name in SOURCE_STDLIB_MODULES)

    @property
    def may_use_stdlib_internals(self) -> bool:
        """May this unit use what only the stdlib may use: the `dont_panic` marker with
        no flag, the stdlib-only intrinsics and the `opaque` struct marker? A bundled
        stdlib unit may, and no flag gives this to another unit."""
        return self.is_bundled_stdlib

    @property
    def is_authors_unit(self) -> bool:
        """The unit of the program's own author: a unit with no provenance, or a bundled
        stdlib module. A consumed library unit is another author's."""
        return self.provenance is None or self.is_bundled_stdlib

    @property
    def library_name(self) -> Optional[str]:
        """The source library this unit was injected from, or None for any other unit."""
        parts = self.name.split("/")
        if self.from_library and parts[0] == "lib" and len(parts) > 2:
            return parts[1]
        return None

    def read_source(self) -> str:
        """The file's text. Read from disk once; empty when it cannot be read."""
        if self.source is None:
            try:
                self.source = self.file_path.read_text(encoding="utf-8")
            except Exception:
                self.source = ""  # a diagnostic still renders, without its caret line
        return self.source

    def load_ast(self, ast: Program) -> None:
        """Load the parsed AST and update computed fields."""
        self.ast = ast
        self._extract_dependencies()
        self._extract_public_symbols()


class UnitManager:
    """Manages compilation units, dependency resolution, and compilation ordering."""

    def __init__(self, root_path: Path = None, reporter: Reporter = None):
        """Initialize the unit manager."""
        self.root_path = root_path or Path.cwd()
        self.units: Dict[str, Unit] = {}
        self.reporter = reporter
        self.err = PassErrorReporter(reporter) if reporter else None

    def resolve_unit_path(self, unit_name: str) -> Path:
        """Resolve a unit name to its file path."""
        relative_path = Path(unit_name + ".sushi")
        return self.root_path / relative_path

    def load_unit(self, unit_name: str, ast: Program,
                  source: Optional[str] = None) -> Optional[Unit]:
        """Load a unit with its parsed AST. `source` is the text the loader already read."""
        file_path = self.resolve_unit_path(unit_name)

        if not file_path.exists():
            if self.reporter:
                self.err.emit(er.ERR.CE3002, None, name=unit_name, path=file_path)
            return None

        unit = Unit(
            name=unit_name,
            file_path=file_path,
            ast=ast,
            dependencies=[],
            public_symbols={},
            source=source,
        )

        unit.load_ast(ast)

        self.units[unit_name] = unit
        return unit

    def build_dependency_graph(self) -> Dict[str, List[str]]:
        """Every unit's dependencies, as the compilation order reads them.

        `Unit.dependencies` holds user-unit imports alone. A SOURCE library's units and a
        bundled Sushi-source stdlib module are injected as ordinary compilation units,
        and a unit that imports one depends on it exactly as it depends on a unit next
        door -- the import simply does not spell a user path. That edge is added here
        rather than stored, because injection happens after the units are loaded.

        It used to be a hand-patch in the collect loop instead: library units pulled to
        the front, because the order could not say why they belonged there.
        """
        graph = {unit.name: list(unit.dependencies) for unit in self.units.values()}
        for unit in self.units.values():
            if unit.ast is None:
                continue
            for use_stmt in unit.ast.uses:
                if not (use_stmt.is_stdlib or use_stmt.is_library):
                    continue
                # A library is its stamped name, whatever path found it (#1120).
                path = (f"lib/{use_stmt.library_name}"
                        if use_stmt.is_library and use_stmt.library_name
                        else use_stmt.path)
                prefix = path + "/"
                for name in self.units:
                    if name == unit.name or name in graph[unit.name]:
                        continue
                    if name == path or name.startswith(prefix):
                        graph[unit.name].append(name)
        return graph

    def topological_sort(self) -> Optional[List[str]]:
        """Compilation order: every unit after the units it depends on.

        The in-degree counted here is "how many units depend on me", and the queue starts
        at the units nothing depends on, so the walk itself yields DEPENDENTS first. The
        result is reversed once at the end.

        The direction is a ruling, not a taste (`docs/design/unit-namespaces.md` section
        13.2): a unit's scope is built from what its own imports declare, so a dependency
        has to be collected before the unit that names it. Two hand-patches retired with
        the reversal -- library units pulled to the front of the collect loop, and a
        pre-sweep that collected every perk definition ahead of every implementation.
        """
        dependency_graph = self.build_dependency_graph()

        in_degree = {unit: 0 for unit in dependency_graph}
        for _unit, deps in dependency_graph.items():
            for dep in deps:
                if dep in in_degree:
                    in_degree[dep] += 1

        queue = [unit for unit, degree in in_degree.items() if degree == 0]
        result = []

        while queue:
            current = queue.pop(0)
            result.append(current)

            for dep in dependency_graph[current]:
                if dep in in_degree:
                    in_degree[dep] -= 1
                    if in_degree[dep] == 0:
                        queue.append(dep)

        result.reverse()

        if len(result) != len(dependency_graph):
            cycle = self._find_cycle(dependency_graph)
            if self.reporter:
                cycle_str = " -> ".join(cycle + [cycle[0]])
                self.err.emit(er.ERR.CE3001, None, cycle=cycle_str)
            return None

        return result

    def _find_cycle(self, graph: Dict[str, List[str]]) -> List[str]:
        """Find and return a cycle in the dependency graph using DFS."""
        visited = set()
        rec_stack = set()

        def dfs(node: str, path: List[str]) -> Optional[List[str]]:
            visited.add(node)
            rec_stack.add(node)
            path.append(node)

            for neighbor in graph.get(node, []):
                if neighbor not in visited:
                    result = dfs(neighbor, path.copy())
                    if result:
                        return result
                elif neighbor in rec_stack:
                    cycle_start = path.index(neighbor)
                    return path[cycle_start:]

            rec_stack.remove(node)
            return None

        for node in graph:
            if node not in visited:
                result = dfs(node, [])
                if result:
                    return result

        return []  # No cycle found

    def get_compilation_order(self) -> Optional[List[Unit]]:
        """Get units in compilation order, with dependencies compiled first."""
        sorted_names = self.topological_sort()
        if sorted_names is None:
            return None
        return [self.units[name] for name in sorted_names]


__all__ = [
    "Unit", "UnitManager", "Symbol", "SymbolType",
]
