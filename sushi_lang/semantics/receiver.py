"""`Self` in a perk: the one substitution and the one predicate (PC1, PC2).

`ReceiverType` is the type kind of `Self`. A contract keeps it; every other reader puts
a type in its place through `substitute_receiver`, and asks for it through
`contains_receiver`. Both are one call over the type walk of `type_walk.py`, so `Self`
nested at any depth (`Maybe@(Self)`, `Self[]`, `(Self, Self)`, a function type, a
reference) is reached the way any other type is.

The collect pass reads the two for its two rules on a unit: `normalize_method` puts the
target type in the place of `Self` in each method of a perk implementation, in its
signature and its body, and `reject_misplaced_receivers` refuses each `Self` that is then
left outside a perk (CE4023). `tests/unit/test_receiver_substitution_is_one.py` is the gate.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, List, Optional, get_args

from sushi_lang.internals import errors as er
from sushi_lang.semantics.type_walk import map_named_types, walk_named_types
from sushi_lang.semantics.typesys import ReceiverType, Type

if TYPE_CHECKING:
    from sushi_lang.internals.report import Reporter
    from sushi_lang.semantics.ast import FuncDef, Program

# The written name of the kind. A declaration of this name is CE4023.
RECEIVER_NAME = "Self"

# Every kind of the `Type` union: a value of one of these is a type, and anything else
# that a node holds is a node, a record or a scalar.
_TYPE_KINDS = get_args(Type)


def contains_receiver(ty: Optional[Type]) -> bool:
    """Does `ty` name `Self`, at any depth?"""
    if ty is None:
        return False
    return any(isinstance(held, ReceiverType)
               for held in walk_named_types(ty, through_declarations=False))


def substitute_receiver(ty: Optional[Type], replacement: Type) -> Optional[Type]:
    """`ty` with `replacement` in the place of each `Self` it names.

    A type that names no `Self` comes back as the same object.
    """
    if ty is None:
        return None
    return map_named_types(
        ty, lambda held: replacement if isinstance(held, ReceiverType) else held)


def receiver_placeholder() -> Type:
    """`Self` as written: the type of the receiver of a default body in a perk (#1476).
    The check at the perk puts the opaque `Self` in its place."""
    return ReceiverType()


def receiver_before_dot(receiver: object) -> Optional[Type]:
    """The type that a receiver EXPRESSION names when it is the bare name `Self`
    (`Self.make()`, #1475), else None. The collect pass puts the target type in its place
    (`normalize_method`), as in every other type position, and refuses it outside a perk
    implementation (CE4023)."""
    from sushi_lang.semantics.ast import Name
    if isinstance(receiver, Name) and receiver.id == RECEIVER_NAME:
        return ReceiverType()
    return None


def written_name_of(ty: Optional[Type]) -> Optional[str]:
    """The type NAME that `Self` spells before a dot (#1475): the target (`Opt`), or the
    base of a generic target (`Opt` of `Opt@(T)`, of its instance in a copy). None for a
    type with no name (`T[]`)."""
    from sushi_lang.semantics.typesys import BuiltinType, UnknownType
    if isinstance(ty, UnknownType):
        return ty.name
    if isinstance(ty, BuiltinType):
        return ty.value
    return (getattr(ty, "base_name", None) or getattr(ty, "generic_base", None)
            or getattr(ty, "name", None))


def _reached(place: str, name: str) -> None:
    er.raise_internal_error(
        "CE0000", detail=f"the 'Self' of a perk contract reached {place}: '{name}'")


def reject_receiver_in_tables(tables) -> None:
    """The backstop of the two rules: no `Self` reached a program table (an internal
    error, beside CE0148).

    One scan at the end of the analysis: each struct and enum entry, the types it holds
    and its type arguments, and each method of a held perk implementation.
    """
    from sushi_lang.semantics.type_walk import DECLARATION_KINDS

    def other_declaration(top):
        return lambda ty: ty is not top and type(ty).__name__ in DECLARATION_KINDS

    for table in (tables.structs, tables.enums):
        for entry in map(table.by_name.get, table.order):
            if entry is None:
                continue
            for held in walk_named_types(entry, stop=other_declaration(entry),
                                         struct_type_args=True):
                if isinstance(held, ReceiverType):
                    _reached("a program table", entry.name)
    for found in tables.perk_impls.methods_of():
        method = found.method
        if any(contains_receiver(ty) for ty in (
                method.ret, method.err_type, *(p.ty for p in method.params))):
            _reached("a held perk implementation", f"{found.held.type_name}.{method.name}")


def reject_receiver_in_signature(place: str, name: str, types) -> None:
    """An internal error when one of `types`, the types of one declaration, names `Self`."""
    if any(contains_receiver(ty) for ty in types):
        _reached(place, name)


def _is_type(value: object) -> bool:
    return isinstance(value, _TYPE_KINDS)


def _rewritten(value: object, replace: Callable[[Type], Optional[Type]]) -> object:
    """One field VALUE of a node with each type it holds put through `replace`.

    A type is rebuilt. A list is rewritten in place and a tuple is rebuilt, item by
    item. A node is left alone: `walk_nodes` visits it. The two plain records that a
    body or a signature holds, a `Param` (a parameter, a lambda parameter) and a
    `DestructureTarget` (a `let` binder, nested ones included), are rewritten in place.
    """
    from sushi_lang.semantics.ast import DestructureTarget, Param

    if _is_type(value):
        return replace(value)  # type: ignore[arg-type]
    if isinstance(value, list):
        for index, item in enumerate(value):
            new = _rewritten(item, replace)
            if new is not item:
                value[index] = new
        return value
    if isinstance(value, tuple):
        items = tuple(_rewritten(item, replace) for item in value)
        moved = any(new is not old for new, old in zip(items, value, strict=True))
        return items if moved else value
    if isinstance(value, Param):
        value.ty = replace(value.ty) if value.ty is not None else None
        if value.written_ty is not None:
            value.written_ty = replace(value.written_ty)
    elif isinstance(value, DestructureTarget):
        value.ty = replace(value.ty) if value.ty is not None else None
        _rewritten(value.nested, replace)
    return value


def normalize_method(method: "FuncDef", target: Optional[Type]) -> None:
    """`Self` is the target type in one method of `extend T with P:`, in its signature
    and its body.

    One pass over the node walk (`ast_walk.walk_nodes`): each field of each node, with
    the alias fields left out, so a node that two fields name is rewritten one time.
    The written target type stays valid beside it (PC1). A target that is `Self` itself
    is left for `reject_misplaced_receivers`.
    """
    from sushi_lang.semantics.ast_walk import node_fields, walk_nodes

    if target is None or contains_receiver(target):
        return

    def replace(ty: Type) -> Optional[Type]:
        return substitute_receiver(ty, target)

    def visit(node) -> bool:
        for name, value in node_fields(node, aliases=False):
            new = _rewritten(value, replace)
            if new is not value:
                setattr(node, name, new)
        return True

    walk_nodes(method, visit)


def reject_misplaced_receivers(reporter: "Reporter", program: "Program",
                               filename: Optional[str] = None) -> int:
    """CE4023 for each `Self` outside a perk, and for `| Self` in a perk. Answers the count.

    Runs after `normalize_method`, so a perk implementation holds no `Self` but in its
    target. A contract may name `Self` in a parameter and in its return; its
    error channel may not (PC2).
    """
    from sushi_lang.semantics.ast import PerkDef
    from sushi_lang.semantics.ast_walk import is_written, signature_types, types_in_body

    # An implementation on `Self` itself has no target to fill in: its target is the one
    # fault, and its methods are not judged again. A declaration with a type parameter
    # named `Self` had its one CE4023 at that parameter (`reject_receiver_type_params`).
    self_targets = {id(impl) for impl in (*program.perk_impls, *program.generic_perk_impls)
                    if contains_receiver(impl.target_type)}
    self_targets |= {id(decl) for _, decl in _receiver_type_params(program)}
    found = 0
    for site in signature_types(program):
        if not contains_receiver(site.ty) or not is_written(site.decl):
            continue
        if id(site.decl) in self_targets and (site.position != "receiver"
                                              or _declares_receiver(site.decl)):
            continue
        if isinstance(site.decl, PerkDef):
            if site.position != "error":
                continue
            _refuse(reporter, site.span, filename, "the error channel of a perk method",
                    _CHANNEL_HELP)
        elif site.position == "receiver":
            _refuse(reporter, site.span, filename, f"the target of {_a(site.kind)}",
                    _PLACES_HELP)
        else:
            _refuse(reporter, site.span, filename, f"the {site.position} of {_a(site.kind)}",
                    _PLACES_HELP)
        found += 1
    for kind, owner in _bodies(program, self_targets):
        for ty, span in types_in_body(owner.body):
            if contains_receiver(ty):
                _refuse(reporter, span, filename, f"the body of {_a(kind)}", _PLACES_HELP)
                found += 1
    for place, ty, span in _extern_types(program):
        if contains_receiver(ty):
            _refuse(reporter, span, filename, place, _PLACES_HELP)
            found += 1
    return found


def _declared_params(decl) -> list:
    """The type parameters that one declaration writes: its `@(...)` list, the list of
    `extend@(...)` (the target arguments), and the list of each method of an
    implementation."""
    params = [*(getattr(decl, "type_params", None) or ()),
              *(param for param in getattr(decl, "target_params", ()) if param is not None)]
    for method in getattr(decl, "methods", None) or ():
        params.extend(getattr(method, "type_params", None) or ())
    return params


def _receiver_type_params(program: "Program"):
    """Each written type parameter named `Self`, with its declaration: (param, decl)."""
    from sushi_lang.semantics.ast_walk import is_written

    # A perk is not walked: it takes no type parameter at all, and CE4010 is that one
    # fault (`perk P@(Self):`).
    for decl in (*program.structs, *program.enums, *program.functions,
                 *program.extensions, *program.generic_extensions, *program.perk_impls,
                 *program.generic_perk_impls):
        if not is_written(decl):
            continue
        for param in _declared_params(decl):
            if param.name == RECEIVER_NAME:
                yield param, decl


def _declares_receiver(decl) -> bool:
    return any(param.name == RECEIVER_NAME for param in _declared_params(decl))


def reject_receiver_type_params(reporter: "Reporter", program: "Program",
                                filename: Optional[str] = None) -> int:
    """CE4023 for each type parameter named `Self`, at the parameter (David's ruling,
    2026-12-10). Answers the count. Each use of `Self` in that declaration is not judged
    again (`reject_misplaced_receivers`)."""
    found = 0
    for param, decl in _receiver_type_params(program):
        _refuse(reporter, param.loc or getattr(decl, "name_span", None) or decl.loc, filename,
                "the name of a type parameter", _TYPE_PARAM_HELP)
        found += 1
    return found


def _extern_types(program: "Program"):
    """Each type an `unsafe external` block writes: (place, type, span). The signature
    walk does not hold an extern, and an extern has no implementing type either."""
    for block in program.externals or ():
        for decl in block.decls:
            for param in decl.params:
                yield ("the parameter of an external function", param.ty,
                       param.type_span or decl.name_span or decl.loc)
            yield ("the return of an external function", decl.ret,
                   decl.ret_span or decl.name_span or decl.loc)
        for var in block.variables:
            yield ("the type of an external variable", var.ty, var.type_span or var.loc)


def reject_receiver_names(reporter: "Reporter", program: "Program",
                          filename: Optional[str] = None) -> List[object]:
    """CE4023 for each declaration named `Self`: a struct, an enum, an error, a perk.

    Answers the refused declarations; none of them enters a table.
    """
    from sushi_lang.semantics.ast_walk import is_written

    refused: List[object] = []
    for kind, nodes in (("struct", program.structs), ("enum", program.enums),
                        ("perk", program.perks)):
        for node in nodes:
            if getattr(node, "name", None) != RECEIVER_NAME or not is_written(node):
                continue
            word = "error" if getattr(node, "is_error", False) else kind
            _refuse(reporter, getattr(node, "name_span", None) or node.loc, filename,
                    f"the name of {_a(word)}", _NAME_HELP)
            refused.append(node)
    return refused


_PLACES_HELP = ("'Self' names the implementing type in a perk definition and in a perk "
                "implementation ('extend T with P:'); write the type name here")
_CHANNEL_HELP = ("the implementing type of a perk is not always an error type; write an "
                 "error type in the channel")
_NAME_HELP = "'Self' is a reserved type name; give the declaration another name"
_TYPE_PARAM_HELP = "'Self' is a reserved type name; rename the type parameter ('@(T)')"


def _refuse(reporter: "Reporter", span, filename: Optional[str], place: str,
            help_text: str) -> None:
    er.emit_with(reporter, er.ERR.CE4023, span, filename=filename,
                 place=place).help(help_text).emit()


def _a(word: str) -> str:
    return f"{'an' if word[0] in 'aeiou' else 'a'} {word}"


def _bodies(program: "Program", skipped: set):
    """Each written body of the unit, with its kind, but the methods of an implementation
    in `skipped` (by identity) and the default bodies of a perk, where `Self` is the
    implementing type (#1476)."""
    from sushi_lang.semantics.ast import PerkDef
    from sushi_lang.semantics.ast_walk import bodied_with_owner, is_written

    for kind, node, owner in bodied_with_owner(program):
        if isinstance(owner, PerkDef):
            continue
        if is_written(node) and id(owner) not in skipped and id(node) not in skipped:
            yield kind, node
