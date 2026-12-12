"""The fence over every PUBLIC signature: one walk, one predicate per rule.

A public declaration is a promise, and a signature is where it is kept. Two rules police
it, and both ask the same two questions -- is this declaration public, and does this type
belong here -- so they share the walk and differ only in the predicate.

The leak rule (CE3009, CE3010) is the second, and it brings its own pair of sets: it
includes exactly the two positions the `ptr` rule excludes, because a public struct's
field and a public enum's payload are part of what the declaration promises.

CE5008 was the first, and it read `ret` and `params` of a `public fn` and nothing else. It
therefore missed a `public fn`'s error arm, every public GENERIC (the typecheck runner
skips one), every extension and every perk method -- four holes, each of which compiled
clean. The fence runs over `signature_types()` now, so a position cannot be missing from
one rule and present in another.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from sushi_lang.internals import errors as er
from sushi_lang.semantics.ast import ExtendWithDef
from sushi_lang.semantics.ast_walk import (
    ConstraintSite, TypeSite, is_written, signature_constraints, signature_types)
from sushi_lang.semantics.type_predicates import contains_foreign_ptr
from sushi_lang.semantics.visibility import (
    CARRIES_MARKER, CONVERSION, EXTENSION_METHOD, FOLLOWS_TARGET_TYPE, kind_word)
from .visibility import name_is_contested

if TYPE_CHECKING:
    from sushi_lang.semantics.ast import Program
    from . import TypeValidator


# The `ptr` rule polices what crosses a CALL boundary, so it reads two facts. A struct
# field and an enum payload are exempt on purpose: the wrapper-struct pattern is the
# sanctioned way to carry a foreign handle across a unit, and CE5008's own text says so.
# The RECEIVER is exempt for the same reason -- an extension on a struct that already
# carries a `ptr` field exposes nothing the struct did not, and refusing it would make a
# wrapper struct unextendable. A rule with a different answer brings its own sets rather
# than widening these.
_PTR_RULE_KINDS = frozenset({"function", EXTENSION_METHOD, CONVERSION, "perk method"})
_PTR_RULE_POSITIONS = frozenset({"return", "error", "parameter"})


# The leak rule polices what a public declaration HANDS OUT, so it reads a wider set than
# the `ptr` rule and includes exactly the two positions that one excludes: a public
# struct's field and a public enum's variant payload are part of the promise (decision 2
# of `docs/design/visibility.md`).
#
# A conversion is not here: it has no leak check (docs/design/error-conversion.md section
# 3.8), because a private target makes it usable in its own unit only.
_LEAK_RULE_KINDS = frozenset({
    "constant", "variable", "struct", "enum", "function", EXTENSION_METHOD,
    "perk method", "perk implementation",
})
_LEAK_RULE_POSITIONS = frozenset({
    "type", "return", "error", "parameter", "field", "variant",
})


def _leak_position(site: TypeSite) -> bool:
    """Is this position part of what the declaration promises?

    The RECEIVER depends on the kind. A kind that follows its target type reads the
    target's marker, so the target IS the gate, and asking whether it is private after
    asking whether it is public would answer itself. A kind that carries its own marker
    promises its target as much as its return (`docs/design/extension-visibility.md`,
    section 5): a public extension on a private type hands out a type that another unit
    cannot name.
    """
    if site.position == "receiver":
        return site.kind in CARRIES_MARKER
    return site.position in _LEAK_RULE_POSITIONS


# What a diagnostic calls each declaration. `declarations()` words the AST walk; a user
# reading an error wants the thing they wrote, so an extension is a method here.
_KIND_WORD = {
    "variable": "unit variable",
}

# A position that belongs to an inner node needs the inner word, because that is what the
# name beside it belongs to: `_declared_name` returns the FIELD's name, so "struct" alone
# would read "public struct 'at'".
_POSITION_WORD = {
    "field": "struct field",
    "variant": "enum variant",
}


def _kind_word(site: TypeSite | ConstraintSite) -> str:
    """The word a diagnostic uses for the declaration that owns this site."""
    return _KIND_WORD.get(site.kind, kind_word(site.kind, site.decl))


def _leak_word(site: TypeSite) -> str:
    """The word the leak diagnostic uses for this position."""
    return _POSITION_WORD.get(site.position, _kind_word(site))


def _declared_name(site: TypeSite | ConstraintSite) -> str:
    """The name a diagnostic uses: the inner declaration's, not its parent's.

    A perk implementation has no name of its own, and the perk it implements names it.
    """
    candidates = (site.at, site.decl) if isinstance(site, TypeSite) else (site.decl,)
    for candidate in candidates:
        name = getattr(candidate, "name", None)
        if isinstance(name, str):
            return name
        perk = getattr(candidate, "perk_name", None)
        if isinstance(perk, str):
            return perk
    return "<anonymous>"


def _declared_public(validator: 'TypeValidator',
                     site: TypeSite | ConstraintSite) -> Optional[bool]:
    """Whether the declaration owning this position is part of the unit's API.

    Three answers, one per group of `semantics/visibility.py`. A declaration that carries
    its own marker reads it, an extension method included. A conversion and a perk
    implementation read their TARGET type's, which is Ruling 2. A perk's own method reads
    the perk's.

    None is a fourth answer, and it belongs to the target alone: nothing in this program's
    source declares the type, so there is no marker to inherit. The two rules read that
    differently, which is why it is not folded into a bool here.
    """
    if site.kind in FOLLOWS_TARGET_TYPE or isinstance(site.decl, ExtendWithDef):
        return _type_visibility(validator, getattr(site.decl, "target_type", None))
    return bool(getattr(site.decl, "is_public", True))


def _type_visibility(validator: 'TypeValidator', ty: Optional[Any]) -> Optional[bool]:
    """A named type's marker, or None when nothing declared it.

    A builtin, a monomorphized instance and a lifted environment all answer None: they are
    nameable everywhere, and none of them carries a source marker.

    A WRITTEN generic target answers from its BASE name: `extend Box@(T) with P` promises
    what `Box` promises, and `Box` is the name that carries the marker. The monomorphized
    copy of the same declaration keeps answering None, so one written target reads one
    marker and the fence reports it one time.
    """
    name = getattr(ty, "name", None)
    if not isinstance(name, str):
        name = getattr(ty, "base_name", None)
    if not isinstance(name, str):
        return None
    table = validator.visibility
    for kind in ("struct", "enum"):
        origin = table.origin(kind, name)
        if origin is not None:
            return origin.is_public
    return None


def _private_origin(validator: 'TypeValidator', kind: str,
                    name: str) -> Optional[Any]:
    """The record for `name`, when it says the name may not leave its unit."""
    origin = validator.visibility.origin(kind, name)
    if origin is None or origin.is_public:
        return None
    # A name this unit declared and LOST reads somebody else's record. Reporting a leak
    # against a declaration this unit never wrote is the D2 cascade.
    if name_is_contested(validator, kind, name):
        return None
    return origin


def _leaked_type(validator: 'TypeValidator', site: TypeSite) -> Optional[Any]:
    """The private struct or enum this type hands out, or None.

    A type parameter of the declaration names the parameter, never a struct or an enum
    of a unit (#1510).
    """
    found: list[Any] = []
    params = site.type_param_names

    def is_private(name: str) -> bool:
        if name in params:
            return False
        for kind in ("struct", "enum"):
            origin = _private_origin(validator, kind, name)
            if origin is not None:
                found.append(origin)
                return True
        return False

    from sushi_lang.semantics.type_predicates import first_private_name
    if first_private_name(site.ty, is_private) is None:
        return None
    return found[0]


def _note_declaration(diagnostic, origin) -> None:
    """Point at the declaration that refused, when it can say where it lives."""
    if origin.name_span is not None and origin.filename is not None:
        diagnostic.note_at("declared here, without `public`",
                           origin.name_span, origin.filename).emit()
        return
    diagnostic.emit()


def check_public_signatures(validator: 'TypeValidator', program: 'Program') -> None:
    """Run every public-signature rule over one unit.

    Not over a LIBRARY unit. Its signatures were fenced when the library was built, and at
    the consumer its templates carry whatever the consumer's call substituted -- a private
    type of the consumer's included -- so anything raised here would name code the
    consumer did not write.
    """
    if validator.in_library_unit:
        return

    structs = validator.struct_table.by_name
    enums = validator.enum_table.by_name

    for site in signature_types(program):
        if site.ty is None:
            continue
        public = _declared_public(validator, site)
        # The `ptr` rule fences a target with no declaration: `extend i32 handle() ptr`
        # hands a foreign pointer across every unit boundary there is.
        if (public is not False and site.kind in _PTR_RULE_KINDS
                and site.position in _PTR_RULE_POSITIONS
                and contains_foreign_ptr(site.ty, structs, enums)):
            er.emit(validator.reporter, er.ERR.CE5008, site.span,
                    kind=_kind_word(site),
                    name=_declared_name(site))
        # The leak rule does not. It measures a PROMISE, and an extension on a builtin
        # inherits no marker to promise with, so a single-unit file never notices the flip
        # -- which is what `docs/design/visibility.md` section 6 undertakes. The residue is
        # covered where it matters: a consumer that receives such a value cannot write the
        # type down, because the type funnel refuses the name.
        #
        # And it reads the WRITTEN declarations alone. A monomorphized instance promises
        # nothing: no unit can name it, its type arguments came from the call site, and
        # the template it was cut from is fenced where it is written -- at the producer
        # for a library template, and in this walk for a generic of this program. Read as
        # a written declaration, `first_of__Point` refused the caller's own private type
        # (#702). The `ptr` rule keeps reading both, because the template's own signature
        # says `T`: the instance is the one position where a quarantined pointer crossing
        # a public boundary can be seen.
        if (public is True and is_written(site.decl)
                and site.kind in _LEAK_RULE_KINDS and _leak_position(site)):
            origin = _leaked_type(validator, site)
            if origin is not None:
                _note_declaration(er.emit_with(
                    validator.reporter, er.ERR.CE3009, site.span,
                    kind=_leak_word(site),
                    name=_declared_name(site), type=origin.name), origin)

    for constraint in signature_constraints(program):
        if _declared_public(validator, constraint) is not True:
            continue
        # A perk this unit cannot NAME is the use-site rule's (CE4011), and the collect
        # pass has answered it. The leak rule is the perk's own unit's (#692).
        if not validator.visibility.is_visible_from(
                "perk", constraint.perk_name, validator.current_unit_name):
            continue
        origin = _private_origin(validator, "perk", constraint.perk_name)
        if origin is not None:
            _note_declaration(er.emit_with(
                validator.reporter, er.ERR.CE3010, constraint.span,
                kind=_kind_word(constraint),
                name=_declared_name(constraint),
                relation=constraint.leak_relation,
                perk=constraint.perk_name), origin)
