"""The gate of the SLIR stage: which bodies lower and are checked (docs/design/ir.md 7.9).

The SLIR stage runs after the body passes of every unit and of every copy, so the gate reads
the errors of the whole program, and its answer does not depend on the order of the units or
of the bodies. A body lowers when all three are true:

1. No whole-program stage before the per-unit loop reported an error (`LoweringGate.stops`),
   except the `docs` pass, which only reads. Those stages write the tables that every body
   reads, so after such an error no body is sound to lower.
2. No error of the body passes is in the source of the declaration of the body. A copy of a
   template has the spans of its template, so an error of the template stops each copy.
3. No declaration that the body depends on (`depends_on`) has an error outside its bodies:
   in a signature, a constant, a perk implementation, an extern. A constant or a `var` whose
   initializer names such a declaration has failed too, to a fixed point (`_closed`).

A fault of a body that is reported at the name of its declaration
(`BODY_FAULTS_AT_THE_HEADER`) is a fault of the body, not of the declaration: rule 2 stops
the body and its copies, and rule 3 does not stop the callers.

An error with a code of the checks on SLIR (`SLIR_CHECK_CODES`) is no error for the gate.
An error of the body passes with no location, or at a location outside every declaration,
stops every body, as rule 1 does.
"""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable, Iterator, Optional, Sequence

from sushi_lang.semantics.ast import Name, Node
from sushi_lang.semantics.ast_walk import node_fields, walk_nodes
from sushi_lang.semantics.shir.ids import DeclId
from sushi_lang.semantics.shir.walk import walk
from sushi_lang.semantics.slir.borrowck import SLIR_CHECK_CODES
from sushi_lang.semantics.type_walk import walk_named_types

if TYPE_CHECKING:
    from sushi_lang.internals.report import Diagnostic, Span
    from sushi_lang.semantics.ast import Program
    from sushi_lang.semantics.shir.body import ShirBody
    from sushi_lang.semantics.shir.decls import DeclNames
    from sushi_lang.semantics.shir.typeck import TypeckResults

#: The family of the codes of the `docs` pass: an error of a doc block changes no table.
_DOCS_FAMILY = "CE7"

#: The codes of the body passes that judge the content of a body and are reported at the
#: name of its declaration: a path that reaches the end of a body that answers a value
#: (CE0107) or of a `!` body (CE0159). Such an error is a fault of the body only.
BODY_FAULTS_AT_THE_HEADER = frozenset({"CE0107", "CE0159"})

_WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")

Site = tuple[str, int, int]


def _words(text: object) -> set[str]:
    return set(_WORD.findall(str(text)))


def _inside(span: Optional[Span], line: int, col: int) -> bool:
    if span is None:
        return False
    return (span.line, span.col) <= (line, col) <= (span.end_line, span.end_col)


def depends_on(body: ShirBody, typeck: TypeckResults, decls: DeclNames) -> frozenset[str]:
    """The names of the declarations that `body` depends on, as words: each declaration
    that a node of the body names (a function, a constant, a `var`, a type), each callee
    that typecheck resolved, and each type that the body holds, with the types that a type
    holds. A name with two words gives both, so the set is an over-approximation: a body
    that depends on a declaration with an error never lowers."""
    names: set[str] = set()
    for _path, value in walk(body.block, "block"):
        if dataclasses.is_dataclass(value):
            for each in dataclasses.fields(value):
                part = getattr(value, each.name)
                if isinstance(part, DeclId):
                    names |= _words(decls.name_of(part))
    for call in typeck.all_calls():
        decl = getattr(call.callee, "decl", None)
        if isinstance(decl, DeclId):
            names |= _words(decls.name_of(decl))
    seen: set[int] = set()
    for ty in typeck.all_types():
        if id(ty) in seen:
            continue
        seen.add(id(ty))
        for held in walk_named_types(ty):
            name = getattr(held, "name", None)
            if isinstance(name, str):
                names |= _words(name)
    return frozenset(names)


def _declarations(program: Program) -> Iterator[object]:
    """Each declaration of a unit at the top level."""
    for group in (program.constants, program.structs, program.enums, program.perks,
                  program.functions, program.extensions, program.generic_extensions,
                  program.perk_impls, program.generic_perk_impls, program.externals):
        yield from group or ()


def _bodies(decl: object) -> Iterator[object]:
    """The body blocks of a declaration: of a function, of an extension method, of each
    method of a perk implementation and of each default method of a perk."""
    body = getattr(decl, "body", None)
    if body is not None:
        yield body
    for method in getattr(decl, "methods", None) or ():
        if getattr(method, "body", None) is not None:
            yield method.body


def _names(decl: object) -> set[str]:
    """The words of the names that a declaration gives: its name, its perk and its target
    type, the names of its methods, and the names of the declarations of an extern block."""
    words: set[str] = set()
    for slot in ("name", "perk_name", "target_type"):
        value = getattr(decl, slot, None)
        if value is not None:
            words |= _words(value)
    for part in (*(getattr(decl, "methods", None) or ()), *(getattr(decl, "decls", None) or ()),
                 *(getattr(decl, "variables", None) or ())):
        words |= _words(part.name)
    return words


def _initializer_names(value: object) -> set[str]:
    """The words of each name in the initializer of a constant or a `var`: a name, a
    member, a method and an enum. The text of a literal is not a name."""
    words: set[str] = set()

    def visit(node: Node) -> bool:
        if isinstance(node, Name):
            words.update(_words(node.id))
        elif not type(node).__name__.endswith("Lit"):
            for _field, part in node_fields(node):
                if isinstance(part, str):
                    words.update(_words(part))
        return True

    walk_nodes(value, visit)
    return words


def _closed(failed: set[str], programs: Iterable[Program]) -> frozenset[str]:
    """`failed`, with the name of each constant and `var` whose initializer names a failed
    declaration, until no name is added. A body that reads `A` of `const A = B` depends on
    `B` through `A`."""
    constants = [(decl.name, _initializer_names(decl.value))
                 for program in programs for decl in program.constants or ()]
    grown = True
    while grown:
        grown = False
        for name, names in constants:
            if name not in failed and names & failed:
                failed |= _words(name)
                grown = True
    return frozenset(failed)


@dataclass(frozen=True, slots=True)
class LoweringGate:
    """Which bodies lower: the answer of the three rules of the module."""
    stops: bool
    #: Each error of the body passes, as its file, its line and its column.
    sites: tuple[Site, ...]
    #: The words of the names of each declaration with an error outside its bodies.
    failed: frozenset[str]

    @classmethod
    def of(cls, before: Sequence[Diagnostic], during: Sequence[Diagnostic],
           units: Iterable[tuple[str, Program]]) -> LoweringGate:
        """The gate of a program. `before` holds the diagnostics of the whole-program
        stages, `during` the diagnostics of the body passes, and `units` the file and the
        AST of each unit."""
        stops = any(d.kind == "error" and not d.code.startswith(_DOCS_FAMILY)
                    for d in before)
        programs = dict(units)
        declarations = {filename: list(_declarations(program))
                        for filename, program in programs.items()}
        sites: list[Site] = []
        failed: set[str] = set()
        for d in during:
            if d.kind != "error" or d.code in SLIR_CHECK_CODES:
                continue
            if d.span is None or d.filename is None:
                stops = True
                continue
            line, col = d.span.line, d.span.col
            sites.append((d.filename, line, col))
            owners = [decl for decl in declarations.get(d.filename, ())
                      if _inside(getattr(decl, "loc", None), line, col)]
            if not owners:
                stops = True
            if d.code in BODY_FAULTS_AT_THE_HEADER:
                continue
            for decl in owners:
                if not any(_inside(getattr(body, "loc", None), line, col)
                           for body in _bodies(decl)):
                    failed |= _names(decl)
        return cls(stops, tuple(sites), _closed(failed, programs.values()))

    def lowers(self, decl: object, body: ShirBody, typeck: TypeckResults, decls: DeclNames,
               filename: Optional[str]) -> bool:
        """Whether the body of `decl` lowers and is checked on SLIR."""
        if self.stops:
            return False
        loc = getattr(decl, "loc", None)
        if loc is None or filename is None:
            if self.sites:
                return False
        elif any(site == filename and _inside(loc, line, col)
                 for site, line, col in self.sites):
            return False
        return not (self.failed and depends_on(body, typeck, decls) & self.failed)
