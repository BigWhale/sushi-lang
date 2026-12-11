"""One walk over a unit's declarations, shared by everything that needs the list.

`declarations()` is the single answer to "what does this unit declare, and what word does
a diagnostic call each kind by". The `docs` pass reads it to check blocks, and
`tests/docs_sweep.py` reads it to number its generated examples. Two walks would drift, and a kind missing from the walk
would be silently missing from every consumer.

A monomorphized instance goes home to the unit that declared its template, so a list
here can hold a copy of a declaration the source wrote once. `is_written()` is the one
predicate that tells the two apart, and `declarations()` and `bodied()` answer with the
written ones alone (#657).

A GENERIC target keeps a list of its own: the `collect` pass re-files
`extend Box@(T)` and `extend Box@(T) with P` out of the concrete list, because every
later walk over that one assumes a concrete `self`. Each walk here therefore reads BOTH
lists, or a generic declaration is silently missing from every consumer (#631).

The ORDER is part of the contract, not an implementation detail --
`tests/docs_sweep.py` numbers its `doc_example_<n>` helpers from it, so a rearrangement
renames every one of them.

`walk_nodes()` at the bottom is the other shared walk: the STRUCTURAL one, over the
nodes themselves rather than over what a unit declares. It replaced seven hand-rolled
`dataclasses.fields` recursions that disagreed with each other about which field kinds
hold a node (#688).
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import (TYPE_CHECKING, Callable, FrozenSet, Iterable, Iterator, List, Optional,
                    Tuple, Union, cast)

from sushi_lang.semantics.ast import (
    Block, Break, Continue, If, Match, Node, PerkDef, PerkMethodSignature, Return, VarDef)

if TYPE_CHECKING:
    from sushi_lang.internals.report import Span
    from sushi_lang.semantics.ast import (
        BoundedTypeParam, ConstDef, EnumDef, EnumVariant, ExtendDef, ExtendWithDef,
        FuncDef, Program, StructDef, StructField)
    from sushi_lang.semantics.typesys import Type

    # What each walk here holds, one arm per branch that reaches the site. A wider
    # union than the walks produce would hide a field name that is wrong, which is
    # what `Any` did (#640).

    # A callable's return, error arm and parameters. A perk's contract signature is
    # the one arm that is not a `Node`; all three declare the same four fields.
    CallableDecl = Union["FuncDef", "ExtendDef", "PerkMethodSignature"]

    # The declaration a callable's signature belongs to. It is the callable itself for
    # a function and an extension, and the perk or the implementation for a method.
    CallableOwner = Union["PerkDef", "ExtendWithDef", "FuncDef", "ExtendDef"]

    # What `signature_types()` reads a position off. The TOP-LEVEL declaration only,
    # because that is where visibility comes from. `VarDef` is a `ConstDef`.
    SignatureDecl = Union["ConstDef", "StructDef", "EnumDef", "CallableOwner"]

    # The inner node a position belongs to, when it belongs to one.
    InnerDecl = Union["StructField", "EnumVariant", "CallableDecl"]

    # What `signature_constraints()` reads. These kinds declare the type parameters a
    # constraint rides on; no other declaration has one to read. A perk implementation
    # has one in its target alone (`extend Box@(T: Eq) with Show`, #1070).
    ConstraintDecl = Union["FuncDef", "StructDef", "EnumDef", "ExtendDef", "ExtendWithDef",
                           "PerkDef"]
    TypeParamDecl = Union["FuncDef", "StructDef", "EnumDef", "ExtendDef"]
    TargetDecl = Union["ExtendDef", "ExtendWithDef"]

    # A declaration with a body, which is what `bodied()` answers with. A perk method
    # is one when it carries a default body (#1476).
    BodiedDecl = Union["FuncDef", "ExtendDef", "PerkMethodSignature"]
    # The declaration that owns a method with a body: its perk implementation, or the
    # perk of a default body.
    BodyOwner = Union["ExtendWithDef", "PerkDef"]

    # One type a body names, and where to point at it. A blank slot yields
    # `(None, span)`; the caller filters.
    TypeMention = Tuple[Optional["Type"], Optional["Span"]]

# A declaration, and the word a diagnostic calls its kind by.
Declaration = Tuple[str, object]


@dataclass(frozen=True)
class TypeSite:
    """One place a declaration's SIGNATURE names a type, and where to point at it.

    `decl` is the TOP-LEVEL declaration, never the field or the method inside it, because
    that is what visibility comes from: a field is as visible as its struct and a perk
    method as its perk or its target type. `kind` is the `declarations()` word for what
    declares the position, `position` is the slot within it, and `span` locates the slot.
    """

    kind: str
    position: str
    decl: SignatureDecl
    ty: Optional[Type]
    span: Optional[Span]
    # The inner node, when the position belongs to one: the method, the field, the
    # variant. A diagnostic names THIS, while visibility comes from `decl`.
    at: Optional[InnerDecl] = None

    @property
    def type_param_names(self) -> FrozenSet[str]:
        """The type parameters in scope at this position: those of the declaration (its
        `@(...)` and its target arguments) and those of the method that holds it. Not those
        of a sibling method (`methods=False`): today CE4010 refuses a method type parameter
        in an implementation, so no program shows it, and
        `tests/unit/test_type_site_scope_is_one_method.py` pins it."""
        return frozenset(param.name for owner in (self.decl, self.at)
                         for param in declared_type_params(owner, methods=False))


def is_written(decl: object) -> bool:
    """Whether the SOURCE wrote this declaration, or the compiler cut it.

    A monomorphized instance goes home to the unit that declared its template: a
    generic function's copy joins `functions`, a generic-target perk implementation's
    copy joins `perk_impls`. So a walk over a unit's declarations meets one written
    declaration once for each instantiation, and a rule that reports a source line
    reports it that many times (#657).

    The predicate lives here because this is the one walk. `declarations()` and
    `bodied()` answer with the written declarations alone; `signature_types()` yields
    both on purpose -- see its own note.
    """
    return not getattr(decl, "is_synthesized", False)


def is_template_copy(body: object) -> bool:
    """Whether the compiler cut this body from a template that a walk of THIS build read.

    The rules that need no type run once, on the template as written (#1070), so a copy
    of such a template does not run them again: one fault, one diagnostic. A copy of a
    generic function and a method of a copied perk implementation carry `instance_of`; a
    copy of an extension carries the unit it went home to.
    """
    from sushi_lang.semantics.ast import ExtendDef
    if isinstance(body, ExtendDef):
        return body.home_unit is not None
    return getattr(body, "instance_of", None) is not None


def bodied_with_owner(program: 'Program') -> Iterator[Tuple[str, BodiedDecl,
                                                            Optional[BodyOwner]]]:
    """Every declaration with a body, with the word a diagnostic calls it by, and the
    perk implementation that owns it (None for a declaration that no implementation owns).
    A perk method with a default body (#1476) is one too, and its owner is its perk.

    A body is what lets a declaration hold two blocks, one above it and one first
    inside it, and it is why these come last in both walks. The owner is for a reader
    that names a method by its target type.
    """
    for func in program.functions:
        if is_written(func):
            yield "function", func, None
    for extension in [*program.extensions, *program.generic_extensions]:
        yield extension_kind(extension), extension, None
    for impl in [*program.perk_impls, *program.generic_perk_impls]:
        if not is_written(impl):
            continue
        for method in impl.methods:
            yield "perk method", method, impl
    for perk in program.perks:
        for default in perk.methods:
            if default.body is not None:
                yield "perk method", default, perk


def extension_kind(extension: 'ExtendDef') -> str:
    """The kind word of one `extend` block: an extension method, or a conversion.

    The two are written with one keyword and follow two visibility rules
    (`semantics/visibility.py`): a method carries its own marker, and a conversion
    travels with its target.
    """
    from sushi_lang.semantics.visibility import CONVERSION, EXTENSION_METHOD
    return CONVERSION if extension.is_conversion else EXTENSION_METHOD


def bodied(program: 'Program') -> List[BodiedDecl]:
    """Every declaration with a body, in the one order both walks use."""
    return [node for _kind, node, _owner in bodied_with_owner(program)]


def declarations(program: 'Program') -> Iterator[Declaration]:
    """Every declaration of one unit, block or none, with the word for its kind.

    The unit block is not here: it documents no declaration, and `Program` is not one.
    Nor is a body-first block, which the builders lift onto the declaration around it.
    """
    for const in program.constants:
        yield ("variable" if isinstance(const, VarDef) else "constant"), const
    for struct in program.structs:
        yield "struct", struct
        for field in struct.fields:
            yield "field", field
    for enum in program.enums:
        yield "enum", enum
        for variant in enum.variants:
            yield "variant", variant
    for perk in program.perks:
        yield "perk", perk
        for method in perk.methods:
            yield "perk method", method
    for impl in [*program.perk_impls, *program.generic_perk_impls]:
        if is_written(impl):
            yield "perk implementation", impl
    for block in program.externals:
        yield "external block", block
        for decl in block.decls:
            yield "external declaration", decl
        for var in block.variables:
            yield "external variable", var
    # A perk method with a default body was yielded with its perk, above.
    for kind, node, owner in bodied_with_owner(program):
        if not isinstance(owner, PerkDef):
            yield kind, node


# The kind of a superperk site (`perk Loud: Named`), beside the kinds of the declarations
# that constrain a type parameter.
SUPERPERK_KIND = "perk"

# The words of each rule for a site: (the use-site rule CE4011, the leak rule CE3010).
_SITE_WORDS = {
    True: ("name as a superperk", "extends"),
    False: ("constrain a type parameter with", "constrains a type parameter with"),
}


@dataclass(frozen=True)
class ConstraintSite:
    """One perk a declaration names in a type-parameter constraint.

    Not a `TypeSite`: a constraint names a PERK, and a perk is not a type. `decl` is the
    declaration whose visibility decides whether the constraint leaks (CE3010).

    `span` marks the perk NAME, and the qualifier with it where the constraint carries
    one. A constraint rule finds fault with the perk, never with the type parameter --
    which is the one name in `@(T: Hidden)` the user cannot change (#706).
    """

    kind: str
    decl: ConstraintDecl
    perk_name: str
    span: Optional[Span]
    # The alias the constraint was written behind, when it was written behind one.
    # A qualified name never enters the flat scope, so a rule that measures the bare
    # name against that scope has to know which shape it is reading.
    namespace: Optional[str] = None

    @property
    def is_superperk(self) -> bool:
        """A superperk site (`perk Loud: Named`), not a constraint of a type parameter."""
        return self.kind == SUPERPERK_KIND

    @property
    def use_action(self) -> str:
        """What the site does with the perk, in the words of CE4011 (#1502)."""
        return _SITE_WORDS[self.is_superperk][0]

    @property
    def leak_relation(self) -> str:
        """How the declaration relates to the perk, in the words of CE3010 (#1502)."""
        return _SITE_WORDS[self.is_superperk][1]


def declared_type_params(decl: object, *,
                         methods: bool = True) -> List['BoundedTypeParam']:
    """The type parameters that one declaration writes, each one time: its `@(...)`
    list, the list of `extend@(...)` (the target arguments), and the list of each method
    of an implementation. With `methods=False`, the lists of the methods stay out: a
    parameter of one method is not in scope in a different method."""
    params: List['BoundedTypeParam'] = [*(getattr(decl, "type_params", None) or ())]
    params.extend(param for param in getattr(decl, "target_params", ()) or ()
                  if param is not None)
    for method in (getattr(decl, "methods", None) or ()) if methods else ():
        params.extend(getattr(method, "type_params", None) or ())
    # `extend@(T) Pair@(T, T)` holds one declared parameter at two arguments.
    unique = {id(param): param for param in params}
    return list(unique.values())


def written_type_params(program: 'Program') -> Iterator[Tuple['BoundedTypeParam', object]]:
    """Each type parameter that the source of one unit writes, with its declaration.

    A perk is not walked: it takes no type parameter at all, and CE4010 is that one
    fault (`perk P@(T):`).
    """
    for decl in (*program.structs, *program.enums, *program.functions,
                 *program.extensions, *program.generic_extensions, *program.perk_impls,
                 *program.generic_perk_impls):
        if not is_written(decl):
            continue
        for param in declared_type_params(decl):
            yield param, decl


def signature_constraints(program: 'Program') -> Iterator[ConstraintSite]:
    """Every perk one unit's declarations name in a `@(T: P)` constraint or as a superperk.

    A separate walk from `signature_types` for one reason: a constraint carries a name and
    not a type, so a rule over it reads a different field. Both walks cover the same
    declarations.

    The span is the constraint's own, and the type parameter is only the fallback: a
    declaration the source did not write -- a library template rebuilt from a manifest --
    carries the names and no span for them.
    """
    # Named, so that the four kinds stay one union. Left inline, the pairs read as
    # their common base class and every field below goes unchecked again.
    declared: Tuple[Tuple[str, TypeParamDecl], ...] = (
        *(("function", func) for func in program.functions),
        *(("struct", struct) for struct in program.structs),
        *(("enum", enum) for enum in program.enums),
        *((extension_kind(ext), ext) for ext in
          [*program.extensions, *program.generic_extensions]),
    )
    for kind, decl in declared:
        fallback = decl.name_span or decl.loc
        yield from _constraint_sites(kind, decl, decl.type_params or (), fallback)
    # The bounds a target puts on its type parameters (#1070). A copy is an instance and
    # carries none, so each written bound is read one time.
    targets: Tuple[Tuple[str, TargetDecl], ...] = (
        *((extension_kind(ext), ext) for ext in
          [*program.extensions, *program.generic_extensions]),
        *(("perk implementation", impl) for impl in
          [*program.perk_impls, *program.generic_perk_impls]),
    )
    for target_kind, target in targets:
        params = [param for param in target.target_params or () if param is not None]
        yield from _constraint_sites(target_kind, target, params,
                                     target.target_type_span or target.loc)
    # The superperks of a perk (`perk Loud: Named`, PC15) name perks as a constraint does.
    for perk in program.perks:
        for parent in perk.parents:
            yield ConstraintSite(SUPERPERK_KIND, perk, parent.name,
                                 parent.span or perk.name_span or perk.loc,
                                 parent.namespace)


def _constraint_sites(kind: str, decl: ConstraintDecl, params,
                      fallback: Optional[Span]) -> Iterator[ConstraintSite]:
    """One site for each constraint of each bounded type parameter."""
    for param in params:
        constraints = param.constraints or ()
        namespaces = param.constraint_namespaces or ()
        for index, constraint in enumerate(constraints):
            if isinstance(constraint, str):
                yield ConstraintSite(
                    kind, decl, constraint,
                    param.constraint_span(index) or param.loc or fallback,
                    namespaces[index] if index < len(namespaces) else None)


def _callable_sites(kind: str, decl: CallableOwner,
                    callable_node: CallableDecl) -> Iterator[TypeSite]:
    """The return, the error arm and every parameter of one callable.

    `decl` and `callable_node` are the same object for a free function, and differ for a
    method: the signature is the method's, the visibility is its perk's or its target's.
    """
    fallback = callable_node.name_span or callable_node.loc
    yield TypeSite(kind, "return", decl, callable_node.ret,
                   callable_node.ret_span or fallback, callable_node)
    yield TypeSite(kind, "error", decl, callable_node.err_type,
                   callable_node.err_span or fallback, callable_node)
    for param in callable_node.params or ():
        yield TypeSite(kind, "parameter", decl, param.ty,
                       param.type_span or fallback, callable_node)


def signature_types(program: 'Program') -> Iterator[TypeSite]:
    """Every type one unit's declarations name in a SIGNATURE. Never in a body.

    The signature is where a type crosses a boundary, so this is the walk both fences over
    declared types run on: the `ptr` quarantine (CE5009), the public-signature rules
    (CE5008, CE3009), and nothing that cares about a local.

    A body is deliberately absent. A private type is perfectly legal in a local variable,
    and CE5009 -- which does care -- reads `body_types()` beside this one.

    A SYNTHESIZED declaration is yielded here, unlike in `declarations()`: a generic's
    own signature names type parameters that are in no table, so `validate_declared_types`
    skips the template and reads the name off the instance instead. A rule that must
    report one source line once filters with `is_written` (#657).
    """
    for const in program.constants:
        yield TypeSite("variable" if isinstance(const, VarDef) else "constant",
                       "type", const, const.ty, const.type_span or const.loc)

    for struct in program.structs:
        for field in struct.fields:
            yield TypeSite("struct", "field", struct, field.ty,
                           field.loc or struct.name_span or struct.loc, field)

    for enum in program.enums:
        for variant in enum.variants:
            span = variant.name_span or variant.loc or enum.name_span or enum.loc
            for ty in variant.associated_types or ():
                yield TypeSite("enum", "variant", enum, ty, span, variant)

    for perk in program.perks:
        for signature in perk.methods:
            yield from _callable_sites("perk method", perk, signature)

    for impl in [*program.perk_impls, *program.generic_perk_impls]:
        yield TypeSite("perk implementation", "receiver", impl,
                       impl.target_type, impl.target_type_span or impl.loc)
        for method in impl.methods:
            yield from _callable_sites("perk method", impl, method)

    for func in program.functions:
        yield from _callable_sites("function", func, func)

    for ext in [*program.extensions, *program.generic_extensions]:
        kind = extension_kind(ext)
        yield TypeSite(kind, "receiver", ext, ext.target_type,
                       ext.target_type_span or ext.loc)
        yield from _callable_sites(kind, ext, ext)


# A node that holds no type and no sub-expression. Named rather than implied, so the
# gate can tell a deliberate leaf from a forgotten arm.
TERMINAL_NODES = frozenset({
    "Break", "Continue",
    "Name", "IntLit", "FloatLit", "BoolLit", "CharLit", "BlankLit", "StringLit",
    "DynamicArrayNew",
})


def _lambda_types(lam) -> Iterator[TypeMention]:
    """The types a lambda literal names: its parameters, its return, its error arm."""
    for param in lam.params or ():
        yield param.ty, param.type_span or param.loc or lam.loc
    yield lam.ret, lam.loc
    yield lam.err_type, lam.loc
    yield from _body_of(lam.body)


def _call_type_args(call) -> Iterator[TypeMention]:
    """Explicit call-site type arguments: `identity@(ptr)(p)` names `ptr`."""
    for ty in call.type_args or ():
        yield ty, call.type_args_loc or call.loc


def _array_literal_types(literal) -> Iterator[TypeMention]:
    """An array literal's elements, each with its optional repeat count."""
    for element in literal.elements:
        yield from _expr_types(element.value)
        yield from _expr_types(element.count)


def _expr_types(expr) -> Iterator[TypeMention]:
    """Every type an expression NAMES, and where to point at it.

    Total over the `Expr` union. A kind with nothing to walk is in `TERMINAL_NODES`;
    `tests/unit/test_body_walk_is_total.py` is the gate.
    """
    from sushi_lang.semantics import ast as a

    if expr is None:
        return
    match expr:
        case a.Name() | a.IntLit() | a.FloatLit() | a.BoolLit() | a.CharLit() \
                | a.BlankLit() | a.StringLit() | a.DynamicArrayNew():
            return
        case a.InterpolatedString():
            for part in expr.parts:
                if not isinstance(part, str):
                    yield from _expr_types(part)
        case a.ArrayLiteral():
            yield from _array_literal_types(expr)
        case a.DynamicArrayFrom():
            yield from _array_literal_types(expr.elements)
        case a.IndexAccess():
            yield from _expr_types(expr.array)
            yield from _expr_types(expr.index)
        case a.UnaryOp():
            yield from _expr_types(expr.expr)
        case a.BinaryOp():
            yield from _expr_types(expr.left)
            yield from _expr_types(expr.right)
        case a.RangeExpr():
            yield from _expr_types(expr.start)
            if expr.end is not None:
                yield from _expr_types(expr.end)
        case a.Call():
            yield from _call_type_args(expr)
            yield from _expr_types(expr.callee)
            for arg in expr.args:
                yield from _expr_types(arg)
        case a.DotCall():
            yield from _call_type_args(expr)
            if expr.receiver_type is not None:
                yield expr.receiver_type, expr.receiver.loc or expr.loc
            yield from _expr_types(expr.receiver)
            for arg in expr.args:
                yield from _expr_types(arg)
        case a.MethodCall():
            yield from _expr_types(expr.receiver)
            for arg in expr.args:
                yield from _expr_types(arg)
        case a.MemberAccess():
            if expr.receiver_type is not None:
                yield expr.receiver_type, expr.receiver.loc or expr.loc
            yield from _expr_types(expr.receiver)
        case a.EnumConstructor():
            for arg in expr.args:
                yield from _expr_types(arg)
        case a.CastExpr():
            yield expr.target_type, expr.loc
            yield from _expr_types(expr.expr)
        case a.Borrow() | a.TryExpr():
            yield from _expr_types(expr.expr)
        case a.Spread():
            yield from _expr_types(expr.value)
        case a.Lambda():
            yield from _lambda_types(expr)
        case a.TupleLiteral():
            for element in expr.elements:
                yield from _expr_types(element)


def _stmt_types(stmt) -> Iterator[TypeMention]:
    """Every type one statement NAMES, and where to point at it.

    Total over the `Stmt` subclasses; see `_expr_types` for the gate.
    """
    from sushi_lang.semantics import ast as a

    match stmt:
        case a.Break() | a.Continue():
            return
        case a.Let():
            yield stmt.ty, stmt.type_span or stmt.loc
            for binder in a.destructure_binders(stmt.targets):
                yield binder.ty, binder.type_span or binder.loc
            yield from _expr_types(stmt.value)
        case a.Rebind():
            yield from _expr_types(stmt.target)
            yield from _expr_types(stmt.value)
        case a.ExprStmt():
            yield from _expr_types(stmt.expr)
        case a.Return() | a.Print() | a.PrintLn():
            yield from _expr_types(stmt.value)
        case a.Assert():
            yield from _expr_types(stmt.cond)
            if stmt.message is not None:
                yield from _expr_types(stmt.message)
        case a.If():
            for cond, block in stmt.arms:
                yield from _expr_types(cond)
                yield from _body_of(block)
            yield from _body_of(stmt.else_block)
        case a.While():
            yield from _expr_types(stmt.cond)
            yield from _body_of(stmt.body)
        case a.Foreach():
            yield stmt.item_type, stmt.item_type_span or stmt.loc
            yield from _expr_types(stmt.iterable)
            yield from _body_of(stmt.body)
        case a.Expand():
            yield from _expr_types(stmt.iterable)
            yield from _body_of(stmt.body)
        case a.Match():
            yield from _expr_types(stmt.scrutinee)
            for arm in stmt.arms:
                yield from _body_of(arm.body)


def _body_of(body) -> Iterator[TypeMention]:
    """A body slot, which holds a block or a single expression."""
    from sushi_lang.semantics.ast import Block

    if body is None:
        return
    if isinstance(body, Block):
        for stmt in body.statements:
            yield from _stmt_types(stmt)
    else:
        yield from _expr_types(body)


def types_in_body(body) -> Iterator[TypeMention]:
    """Every type ONE body names, as (type, span): the per-declaration `body_types()`."""
    yield from _body_of(body)


def body_types(program: 'Program') -> Iterator[TypeMention]:
    """Every type one unit's BODIES name, as (type, span). Never a signature.

    The companion to `signature_types()`: a signature is where a type crosses a boundary,
    a body is where it is merely spelled. Only a rule about the SPELLING reads this one --
    the `ptr` quarantine (CE5009), which refuses `ptr` anywhere in a unit that declares no
    danger zone. A private type in a local is perfectly legal, so the leak fence does not.

    A slot the source left blank yields `(None, span)`; the caller filters.
    `tests/unit/test_body_walk_is_total.py` is the gate.
    """
    for node in bodied(program):
        yield from _body_of(node.body)


# --- The structural walk, over the nodes themselves --------------------------------

# What one FIELD of a node holds, as the node walk sorts it. Three kinds can hold a
# node and the walk descends all three; everything else is a leaf and the walk stops.
#
# The kinds are named rather than implied because the seven walks this replaced
# disagreed about them: the lifter's own two walks descended a tuple on one side and
# skipped it on the other, so one new node kind with a tuple field would have been
# seen by the lambda search and missed by the capture rewrite (#688). A field kind that
# can hold a node and is not descended here is a node every reader silently misses, so
# `tests/unit/test_node_walk_is_total.py` measures the claim instead of trusting it: it
# proves that no leaf value anywhere in a parsed corpus holds a node.
# A perk method is a plain record, but a default body (#1476) holds a block: the walk
# descends that block, and no other field of the method.
DESCENDED_FIELD_KINDS = frozenset({"node", "list", "tuple", "perk method"})
FIELD_KINDS = DESCENDED_FIELD_KINDS | {"leaf"}


def field_kind(value: object) -> str:
    """How the node walk sorts one field VALUE. Total: every value answers a kind.

    A `leaf` is a span, a typesys `Type`, a plain `ast` record (`Param`, `StructField`,
    `DocBlock`) or a scalar. None of those declares an `Expr`, a `Stmt` or a `Block`, so
    the node graph and the type graph stay separate walks -- `type_walk.py` owns the
    other one. A `perk method` is a record that can hold a default body (#1476): the walk
    descends the body alone.
    """
    if isinstance(value, Node):
        return "node"
    if isinstance(value, PerkMethodSignature):
        return "perk method"
    if isinstance(value, list):
        return "list"
    if isinstance(value, tuple):
        return "tuple"
    return "leaf"


def node_fields(node: Node, *, aliases: bool = True) -> Iterator[Tuple[str, object]]:
    """Every declared field of one node, as (name, value), in DECLARATION order.

    The one reader of `dataclasses.fields` over a node. A node is slotted, so its
    declared fields are all it has; there is no `__dict__` to walk beside them.
    `aliases=False` leaves out a field marked `ast.ALIAS`: it names a node that another
    field holds, so a walk that read it would visit that node two times (#1174).
    """
    for f in fields(node):
        if not aliases and f.metadata.get("alias"):
            continue
        yield f.name, getattr(node, f.name)


def nodes_in(value: object) -> Iterator[Node]:
    """Every node one field VALUE holds, in the order the value holds them."""
    kind = field_kind(value)
    if kind == "node":
        yield cast(Node, value)
    elif kind == "perk method":
        yield from nodes_in(cast("PerkMethodSignature", value).body)
    elif kind in DESCENDED_FIELD_KINDS:
        for item in cast(Iterable[object], value):
            yield from nodes_in(item)


def children(node: Node) -> Iterator[Node]:
    """Every node `node` holds directly, in field-declaration order.

    The order is part of the contract: a reader gets the same answer on every run.
    """
    for _name, value in node_fields(node, aliases=False):
        yield from nodes_in(value)


def walk_nodes(root: object, visit: Callable[[Node], bool]) -> None:
    """Visit every node under `root`, a parent before its children.

    `visit` answers whether to DESCEND into the node it was given. A walk that lifts a
    lambda out, or that refuses a `??`, answers False there and leaves that subtree
    alone; a walk that only reads answers True everywhere.

    `root` is a node, or a list or tuple of them -- a body, a statement list, an arm.
    Anything else holds no node and the walk does nothing with it, so a blank slot
    needs no guard at the call site.

    There is deliberately NO cycle guard. Four of the walks this replaced carried none
    and the AST they walk is a tree; the one that needs a guard keeps it in its own
    visitor, where the reason for it stays next to the walk that needs it.
    """
    for node in nodes_in(root):
        _walk_one(node, visit)


def _walk_one(node: Node, visit: Callable[[Node], bool]) -> None:
    if not visit(node):
        return
    for child in children(node):
        _walk_one(child, visit)


def terminates(node, *, leaves_round: bool = False) -> bool:
    """Does every path through this statement (or block) leave the function?

    With `leaves_round`, a `break` and a `continue` end a path too: they leave the round
    of the loop, and the loop frame keeps their facts (#993). This is the question of a
    join inside a loop body. A nested loop is not descended: a `break` in it ends that
    loop's round, not this path.
    """
    match node:
        case Return():
            return True
        case Break() | Continue():
            return leaves_round
        case Block():
            # Any terminating statement terminates the block. Later statements are
            # unreachable; they are still checked, which over-checks and never
            # under-checks.
            return any(terminates(stmt, leaves_round=leaves_round)
                       for stmt in node.statements)
        case If():
            return bool(node.else_block) and (
                all(terminates(arm, leaves_round=leaves_round) for _cond, arm in node.arms)
                and terminates(node.else_block, leaves_round=leaves_round))
        case Match():
            arms = getattr(node, "arms", ())
            return bool(arms) and all(terminates(arm.body, leaves_round=leaves_round)
                                      for arm in arms)
        case _:
            return False
