"""The `namespaces` pass: bind one unit's namespaces, and refuse a misplaced import.

`docs/design/unit-namespaces.md` section 3.2 fixes the position. A provider needs what
`collect` produces and nothing later, and `ffi-clash` is the first step
that asks whether a name is already taken -- so the pass stands between the two.

It answers six rules per unit: every import comes first (`CE3014`), an alias binds a
name nothing else in the unit binds (`CE3013`), a type parameter does not have the name
of an alias (`CE3026`), an `as` that reaches no name says so (`CW3004`), a `public use`
takes no `as` (`CE3016`), and a `public use` that hands on nothing says so (`CW3005`).

Every `use` statement is read here, aliased or not, because one statement contributes to
exactly one half of the same answer: `as` puts what the import brings behind a dot, and
its absence puts it into the unit's flat scope (section 6). One walk, one provider per
statement, and the two halves cannot disagree about what an import brought.

A provider carries what its unit RE-EXPORTS (section 8.1, Ruling 7). `_reach` is the ONE
walk of the `public use` chain: breadth first, each place once, so a chain composes and a
cycle terminates. `_provider_for` builds the providers from its answer, and the flat
scope and the CW3002 reach of the collect pass read its units (`units_reached`), so the
dot, the bare name and the warning agree.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING, Callable, Dict, Iterable, Optional, Tuple, cast,
)

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Reporter, Span
from sushi_lang.semantics.ast import Program, UseStatement
from sushi_lang.semantics.ast_walk import declarations, written_type_params
from sushi_lang.semantics.namespaces import (
    GENERIC_UNIT_TYPES,
    ExternalNamespace,
    GenericNamespace,
    NamespaceTable,
    Provider,
    UnitNamespace,
    UnitScope,
    homed_enums,
)
from sushi_lang.semantics.stdlib_registry import is_source_stdlib_module

if TYPE_CHECKING:
    # Type information only. Neither reaches this pass again, so no cycle is being
    # broken here: the guard keeps a pass the analyzer imports inside its own body from
    # pulling the table graph in at run time.
    from sushi_lang.semantics.tables import SymbolTables
    from sushi_lang.semantics.units import Unit

# The kinds a namespace holds that a qualified form cannot reach yet. They are members
# all the same, so an alias over a unit of nothing but types is not an empty namespace.
_MEMBER_ONLY_KINDS = frozenset({"struct", "enum", "perk"})

# What the declaration walk yields that lives INSIDE another declaration. A struct
# field, an enum variant, a perk method and an FFI declaration are each reached through
# the thing that holds them, so none of them contests an alias (CE3013).
_INNER_KINDS = frozenset({"field", "variant", "perk method", "external declaration",
                          "external variable"})


def build_namespaces(reporter: Reporter, unit: Unit, tables: SymbolTables, *,
                     units: Dict[str, Unit]) -> NamespaceTable:
    """Bind every namespace `unit` may write, and report what its imports get wrong."""
    # `Unit.ast` is optional, but the analyzer's loop skips a unit that has none, so
    # the pass never sees one. The cast says that and emits no code.
    program: Program = cast(Program, unit.ast)

    _reject_use_below_declaration(reporter, unit, program)

    table = NamespaceTable(library=unit.library_name)

    # The FFI namespaces THIS unit declares. An `unsafe external` block is declared in
    # one unit (section 3), so the namespace it binds is that unit's, exactly as a `use`
    # is (#503). The table was program-wide until the per-unit scope existed to say what
    # the reach should be instead.
    external_table = getattr(tables, "externals", None)
    for block in program.externals or ():
        table.bind(block.namespace,
                   ExternalNamespace(external_table, block.namespace, unit.name))

    declared = _names_declared_by(program)
    flat: list[Tuple[UseStatement, Provider]] = []
    aliased: list[Tuple[UseStatement, Provider]] = []

    for use_stmt in program.uses or ():
        provider = _provider_for(use_stmt, tables, units, unit)
        alias = use_stmt.alias
        if use_stmt.is_public and alias is not None:
            # A re-export is of names and not of a namespace (Ruling 7, rule 1). The
            # alias still binds below, so the one fault gets one diagnostic.
            er.emit(reporter, er.ERR.CE3016, use_stmt.alias_span or use_stmt.loc)
        elif use_stmt.is_public and not tuple(provider.public_members()):
            er.emit(reporter, er.ERR.CW3005,
                    use_stmt.public_span or use_stmt.loc, origin=provider.origin)
        if alias is None:
            flat.append((use_stmt, provider))
            continue
        if _reject_alias_collision(reporter, table, declared, use_stmt, alias):
            continue
        table.bind(alias, provider, use_stmt.alias_span or use_stmt.loc)
        aliased.append((use_stmt, provider))
        if not tuple(provider.members()):
            er.emit(reporter, er.ERR.CW3004,
                    use_stmt.alias_span or use_stmt.loc, alias=alias)

    table.scope = _scope_of(unit, flat, units, aliased)
    return table


def reject_type_params_named_as_aliases(reporter: Reporter, unit: Unit,
                                        table: NamespaceTable) -> int:
    """CE3026 for each type parameter with the name of a `use ... as` alias of its unit,
    at the parameter, with a note at the alias. Answers the count.

    David's ruling on #1494 (`docs/design/unit-namespaces.md` section 8): `T.x` in the body
    could name either, so no position chooses.
    """
    program: Program = cast(Program, unit.ast)
    found = 0
    for param, decl in written_type_params(program):
        bound_at = table.alias_at(param.name)
        if bound_at is None:
            continue
        span = param.loc or getattr(decl, "name_span", None) or decl.loc
        er.emit_with(reporter, er.ERR.CE3026, span, name=param.name) \
            .note_at("the alias is bound here", bound_at) \
            .help("rename the type parameter or the alias") \
            .emit()
        found += 1
    return found


class MethodInterfaceNamespace(UnitNamespace):
    """A stdlib import that brings no name, for example the directory import `<collections>`.

    It declares nothing, so its place in the scope decides no name. A method of a
    built-in type needs no import (`docs/design/extension-visibility.md` R1), so it does
    not decide a method either.
    """

    def __init__(self, module_path: str, homed: Optional[Dict[str, str]] = None) -> None:
        super().__init__(module_path, functions={}, constants={}, others=homed)


def _scope_of(unit: Unit, flat: Iterable[Tuple[UseStatement, Provider]],
              units: Dict[str, Unit],
              aliased: Iterable[Tuple[UseStatement, Provider]] = ()) -> UnitScope:
    """What this unit may write with no qualifier, from its FLAT imports alone.

    An import brings what it names AND what that re-exports (section 8.1): the units come
    from `units_reached`, the walk that CW3002 reads too, and the generics from
    `Provider.reaches`, so `use "shapes"` puts `geometry`'s unit into this scope when
    `shapes` says `public use "geometry"`.

    A LIBRARY import names the whole artifact: a `.slib` has no syntax for naming one
    of its units, so scoping the import to the matched unit would leave a multi-unit
    library's second unit unreachable with no escape. A library unit importing its own
    sibling wrote an ordinary `use`, and gets the sibling and nothing more.

    An ALIASED import puts no name here. The units it reaches are kept apart, because
    their public extensions are callable here (`docs/design/extension-visibility.md` R6)
    and their names are not.
    """
    scoped_units: list[str] = []
    generics: list[str] = []
    for use_stmt, provider in flat:
        for reached in provider.reaches():
            if reached.namespace_kind == "generic":
                generics.extend(reached.members())
        scoped_units.extend(units_reached(use_stmt, unit, units))
    aliased_units: list[str] = []
    for use_stmt, _ in aliased:
        aliased_units.extend(units_reached(use_stmt, unit, units))
    return UnitScope(unit=unit.name, units=tuple(dict.fromkeys(scoped_units)),
                     generics=tuple(dict.fromkeys(generics)), everything=False,
                     aliased_units=tuple(dict.fromkeys(aliased_units)))


@dataclass(frozen=True)
class _Reached:
    """One place that an import reaches: a unit, or the built-in generic of a stdlib import.

    `shape` says how the place was found, and so which provider holds its names:
    "unit" (a unit of the program, or a source library unit), "missing library" (a
    library `use` that names no one unit), "stdlib" (a source stdlib module),
    "interface" (a stdlib import that brings methods and no name) and "generic".
    """

    kind: str
    origin: str
    shape: str


def _reach(use_stmt: UseStatement, host: Optional[Unit],
           units: Dict[str, Unit]) -> list[_Reached]:
    """Every place one import of `host` reaches, in order: the ONE walk of `public use`.

    The import names a place; a unit then hands on what its own `public use` statements
    name (section 8.1, Ruling 7), and a source stdlib module hands on its built-in generic
    after them. The walk is breadth first and takes each place once, so a cycle of
    `public use` stops. It reads the `use` statements of the units alone, and no table.

    Three readers take this answer and no other walk: `units_reached` (the units of the
    flat scope, and the stdlib reach of CW3002 in the collect pass), and `_provider_for`
    (the providers that a dot and a bare name look a name up in).
    """
    found: list[_Reached] = []
    seen: set[Tuple[str, str]] = set()
    queue: deque = deque([(use_stmt, host)])
    while queue:
        item, writer = queue.popleft()
        place = item if isinstance(item, _Reached) else _place_named(item, writer, units)
        if (place.kind, place.origin) in seen:
            continue
        seen.add((place.kind, place.origin))
        found.append(place)
        if place.shape not in ("unit", "stdlib"):
            continue
        reached = units.get(place.origin)
        program = getattr(reached, "ast", None)
        if program is not None:
            queue.extend((use, reached) for use in program.uses or ()
                         if use.is_public and use.alias is None)
        generic = GENERIC_UNIT_TYPES.get(place.origin)
        if place.shape == "stdlib" and generic is not None:
            queue.append((_Reached("generic", place.origin, "generic"), None))
    return found


def _place_named(use_stmt: UseStatement, host: Optional[Unit],
                 units: Dict[str, Unit]) -> _Reached:
    """The place one `use` names (section 3.1)."""
    path = use_stmt.path
    if use_stmt.is_library:
        matched = _library_unit(path, units, use_stmt.library_name)
        if matched is None:
            return _Reached("unit", path, "missing library")
        return _Reached("unit", matched, "unit")
    if use_stmt.is_stdlib:
        if is_source_stdlib_module(path):
            return _Reached("unit", path, "stdlib")
        if path in GENERIC_UNIT_TYPES:
            return _Reached("generic", path, "generic")
        return _Reached("unit", path, "interface")
    return _Reached("unit", _imported_unit(path, host, units), "unit")


def units_reached(use_stmt: UseStatement, host: Optional[Unit],
                  units: Dict[str, Unit]) -> list[str]:
    """Every compilation unit one import of `host` reaches: the unit, and its `public use` chain.

    The units of `_reach`, in its order. The flat scope reads this, and so does the
    collect pass, through `flat_stdlib_reach`, to decide whether an own declaration
    shadows a stdlib export (CW3002). A `public use` of a user unit, of a library unit and
    of a stdlib module all count. A built-in generic is no unit and is not in the answer.

    A LIBRARY import names the whole artifact, so it reaches every unit of the library.
    """
    found = [place.origin for place in _reach(use_stmt, host, units) if place.kind == "unit"]
    if use_stmt.is_library and found:
        found.extend(_library_units(found[0], units))
    return found


def _library_units(unit_name: str, units: Dict[str, Unit]) -> Iterable[str]:
    """Every unit of the source library `unit_name` belongs to, if it is one."""
    if not unit_name.startswith("lib/"):
        return ()
    library = "/".join(unit_name.split("/")[:2])
    return tuple(name for name in units if name.startswith(f"{library}/"))


def _reject_use_below_declaration(reporter: Reporter, unit: Unit,
                                  program: Program) -> None:
    """CE3014: every import stands above the first declaration (section 2.1).

    The span comes from the AST BUILDER, which is the only place source order survives.
    """
    # A unit the consumer did not write is skipped for the reason the `docs` pass skips
    # one: only the author can move the line, and only the author's own build is where
    # the rule can be acted on.
    if unit.provenance is not None:
        return
    first = program.first_declaration_span
    if first is None:
        return
    for use_stmt in program.uses or ():
        if use_stmt.loc is not None and use_stmt.loc.line > first.line:
            er.emit_with(reporter, er.ERR.CE3014, use_stmt.loc) \
                .note_at("this declaration comes first", first).emit()


def _names_declared_by(program: Program) -> Dict[str, Optional[Span]]:
    """The names this unit declares itself, each with the span that declares it.

    The walk is `ast_walk.declarations`, the one home for "what does this unit
    declare". A second list here read the concrete groups alone and lost every generic
    one the collect pass had re-filed (#631).

    The span is OPTIONAL: a declaration the source did not write has none to give. No
    source reaches that today, because this pass runs before `instantiate` and a
    library-injected declaration keeps its own span, but the type says what the map
    holds and the caller answers for it (#714).
    """
    names: Dict[str, Optional[Span]] = {}
    for kind, node in declarations(program):
        if kind in _INNER_KINDS:
            continue
        name = getattr(node, "name", None)
        if isinstance(name, str) and name not in names:
            names[name] = getattr(node, "name_span", None) or getattr(node, "loc", None)
    for block in program.externals or ():
        names.setdefault(block.namespace, block.loc)
    return names


def _reject_alias_collision(reporter: Reporter, table: NamespaceTable,
                            declared: Dict[str, Optional[Span]],
                            use_stmt: UseStatement, alias: str) -> bool:
    """CE3013: one name holds one namespace. True when the alias was refused.

    Each arm that names a second location points at it or says it in prose. A `note`
    with no span renders as a relational diagnostic with one location, which the
    diagnostic ladder refuses (#714).
    """
    span = use_stmt.alias_span or use_stmt.loc
    if alias == "_":
        er.emit_with(reporter, er.ERR.CE3013, span, alias=alias) \
            .help("`_` is the discard name; it cannot name a namespace") \
            .emit()
        return True
    if table.is_namespace(alias):
        diagnostic = er.emit_with(reporter, er.ERR.CE3013, span, alias=alias)
        bound_at = table.bound_at(alias)
        if bound_at is not None:
            diagnostic = diagnostic.note_at("first bound here", bound_at)
        else:
            diagnostic = diagnostic.help(
                "an `unsafe external` block already binds this namespace")
        diagnostic.emit()
        return True
    if alias in declared:
        diagnostic = er.emit_with(reporter, er.ERR.CE3013, span, alias=alias)
        declared_at = declared[alias]
        if declared_at is not None:
            diagnostic = diagnostic.note_at(
                "this unit declares the name here", declared_at)
        else:
            diagnostic = diagnostic.help("this unit already declares the name")
        diagnostic.emit()
        return True
    return False


def _provider_for(use_stmt: UseStatement, tables: SymbolTables, units: Dict[str, Unit],
                  host: Optional[Unit] = None) -> Provider:
    """What one `use` brings. A provider, never a written path (section 3.1).

    The provider of the place that the import names, with the providers of every other
    place that `_reach` finds as its re-exports, in the order of the walk. Each of those
    holds its own names only, so `Provider.reaches` reads the walk and walks nothing.
    """
    places = _reach(use_stmt, host, units)
    provider = _provider_of(places[0], tables)
    if len(places) > 1:
        provider.reexports = tuple(_provider_of(place, tables) for place in places[1:])
    return provider


def _provider_of(place: _Reached, tables: SymbolTables) -> Provider:
    """The provider that holds the OWN names of one place, with no re-export."""
    if place.shape == "generic":
        return GenericNamespace(place.origin, {GENERIC_UNIT_TYPES[place.origin]})
    if place.shape == "missing library":
        return UnitNamespace(place.origin, functions={}, constants={})
    if place.shape == "unit":
        return _unit_provider(place.origin, tables)
    # The predefined enums a stdlib module is the HOME of ride along with every shape
    # (#574): `<io/fs>` brings `FileMode`, `<io/error>` brings `IoError`.
    homed = homed_enums(place.origin, getattr(tables, "enums", None))
    if place.shape == "stdlib":
        return _unit_provider(place.origin, tables, homed)
    # A method interface: the import enables methods on a type and brings no name.
    # CW3004 is what says so, at the `use` rather than at every call after it.
    return MethodInterfaceNamespace(place.origin, homed)


def _imported_unit(path: str, host: Optional[Unit], units: Dict[str, Unit]) -> str:
    """Which UNIT a `use "path"` names, from the unit that wrote it.

    A path is main-relative and is the unit name for every unit the consumer wrote.
    A source library's units were RENAMED when they were injected (`lib/<name>/<unit>`)
    and their `use` statements were not, so a library unit importing its sibling means
    the sibling under its own library's prefix.
    """
    if not getattr(host, "from_library", False):
        return path
    name = getattr(host, "name", "") or ""
    if not name.startswith("lib/"):
        return path
    candidate = f'{"/".join(name.split("/")[:2])}/{path}'
    return candidate if candidate in units else path


def _unit_provider(unit_name: str, tables: SymbolTables,
                   homed: Optional[Dict[str, str]] = None) -> UnitNamespace:
    """A compilation unit's own declarations, from the collect pass's tables.

    `homed` is the predefined enums a STDLIB unit is the home of (#574): no unit
    declares `FileMode`, so the visibility table has no record to read it from. What the
    unit re-exports is not here: `_provider_for` adds it, from the one walk.
    """
    declared = [
        (kind, name, origin.is_public)
        for (kind, name), origin in getattr(tables.visibility, "by_key", {}).items()
        if origin.unit_name == unit_name and kind in _MEMBER_ONLY_KINDS
    ]
    others = {name: kind for kind, name, _ in declared}
    others.update(homed or {})
    return UnitNamespace(
        unit_name,
        functions=dict(tables.funcs.by_unit.get(unit_name, {})),
        constants=dict(tables.constants.by_unit.get(unit_name, {})),
        generics=dict(tables.generic_funcs.by_unit.get(unit_name, {})),
        others=others,
        hidden={name for _, name, is_public in declared if not is_public},
    )


def _library_unit(path: str, units: Dict[str, Unit],
                  library_name: Optional[str]) -> Optional[str]:
    """The source-library unit a library `use` names, or None when it names no one unit."""
    wanted = path.rsplit("/", 1)[-1]

    source_units = [name for name, unit in units.items()
                    if getattr(unit, "from_library", False)]
    if library_name is not None:
        own = [name for name in source_units
               if name.startswith(f"lib/{library_name}/")]
        matched = _one_of(own, lambda name: name.rsplit("/", 1)[-1] == wanted)
        if matched is None and len(own) == 1:
            matched = own[0]
        return matched
    return _one_of(source_units, lambda name: name.rsplit("/", 1)[-1] == wanted)


def _one_of(items: Iterable[str], predicate: Callable[[str], bool]) -> Optional[str]:
    """The single item the predicate accepts, or None when it is not exactly one."""
    matches: Tuple[str, ...] = tuple(name for name in items if predicate(name))
    return matches[0] if len(matches) == 1 else None
