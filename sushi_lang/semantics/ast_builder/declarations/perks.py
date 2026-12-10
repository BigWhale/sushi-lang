"""Perk definition and implementation parsing."""
from __future__ import annotations
from typing import TYPE_CHECKING, List, Optional
from lark import Tree, Token
from sushi_lang.semantics.ast import (
    Block, PerkDef, PerkMethodSignature, PerkParent, ExtendWithDef, FuncDef)
from sushi_lang.semantics.ast_builder.utils.tree_navigation import (
    expect, first_name, first_token, first_tree, ice, is_type_node, name_tokens,
    read_method_name, read_public)
from sushi_lang.semantics.ast_builder.declarations.docs import attach_docs, lift_body_doc
from sushi_lang.semantics.ast_builder.declarations.signatures import (
    mark_body, read_signature_types, refuse_borrowed_return, refuse_dont_panic)
from sushi_lang.semantics.ast_builder.types.generics import (
    parse_bounded_type_params, parse_perk_constraints)
from sushi_lang.internals.diagnostics import SyntaxDiagnostic
from sushi_lang.internals.report import span_of
from sushi_lang.semantics.visibility import declared_public

if TYPE_CHECKING:
    from sushi_lang.semantics.ast_builder.builder import ASTBuilder


def parse_impl_methods(children: List, ast_builder: 'ASTBuilder') -> List[FuncDef]:
    """Build an implementation's methods, and refuse a marker on one (CE6103).

    An implementation body is made of `impl_method`, so `public` parses here and used to
    be stored on the method where nothing read it. Ruling 2 says an implementation has no
    marker of its own.
    """
    from sushi_lang.semantics.ast_builder.declarations.functions import parse_funcdef

    methods: List[FuncDef] = []
    # A `static` marker rides the block, not the method rule, so it arrives as a SIBLING
    # token standing just before the method it was written on. Pairing it here is the
    # only place source order still says which method that is.
    pending_static: Optional[Token] = None
    for child in children:
        if isinstance(child, Token) and child.type == "STATIC":
            pending_static = child
            continue
        if isinstance(child, Tree) and child.data == "impl_method":
            method = parse_funcdef(child, ast_builder, takes_never=False)
            if method.public_span is not None:
                ast_builder.recover(
                    SyntaxDiagnostic("CE6103", span=method.public_span).help(
                        "an implementation is as visible as its target type; "
                        "mark the type instead"),
                    None)
                method.is_public = False
                method.public_span = None
            if pending_static is not None:
                method.static_span = span_of(pending_static)
                pending_static = None
            methods.append(method)
    return methods


def parse_perkdef(t: Tree, ast_builder: 'ASTBuilder') -> PerkDef:
    """Parse perk_def: a perk with a body, or a bundle (`perk Key: Hashable + Eq`)."""
    t = expect(t, "perk_def")

    name_tok = first_name(t.children)
    if name_tok is None:
        ice(t, "missing perk NAME")

    type_params_node = first_tree(t.children, "type_params")
    type_params = parse_bounded_type_params(type_params_node) if type_params_node else None

    names, namespaces, spans = parse_perk_constraints(
        first_tree(t.children, "perk_constraints"))
    parents = tuple(PerkParent(name, namespace, span)
                    for name, namespace, span in zip(names, namespaces, spans, strict=True))

    methods: List[PerkMethodSignature] = []
    for child in t.children:
        if isinstance(child, Tree) and child.data == "perk_method":
            methods.append(parse_perk_method_signature(child, ast_builder))

    if not methods and not parents:
        ice(t, "perk must have at least one method")

    attach_docs(t.children, methods, ast_builder)

    marked, public_span = read_public(t.children)

    return PerkDef(
        name=str(name_tok),
        methods=methods,
        type_params=type_params,
        loc=span_of(t),
        name_span=span_of(name_tok),
        is_public=declared_public("perk", marked),
        public_span=public_span,
        parents=parents,
    )


def parse_perk_method_signature(t: Tree, ast_builder: 'ASTBuilder') -> PerkMethodSignature:
    """Parse perk_method: [STATIC] FN method_name "(" [parameters] ")" type ["|" type]
    [dont_panic], then a newline or `":" block` (a default body, #1476)."""
    t = expect(t, "perk_method")

    name_tok = read_method_name(t)
    static_tok = first_token(t.children, "STATIC")

    from sushi_lang.semantics.ast_builder.declarations.functions import parse_params, strip_self_param
    params_node = first_tree(t.children, "parameters")
    params = parse_params(params_node, ast_builder) if params_node else []
    self_mode, self_mode_span, params = strip_self_param(params)

    signature = read_signature_types(t.children, ast_builder)
    body_node = first_tree(t.children, "block")
    body = ast_builder._block(body_node) if body_node is not None else None
    dont_panic = None
    if body is None:
        refuse_dont_panic(t.children, "perk_method", ast_builder)
    else:
        dont_panic = mark_body(t.children, body)
    if signature.borrows:
        refuse_borrowed_return(signature.ret_span, "perk_method", ast_builder)

    # The grammar makes the return type of a perk method mandatory.
    if not signature.declares_return:
        ice(t, "missing return type")

    method = PerkMethodSignature(
        name=str(name_tok),
        params=params,
        ret=signature.ret,
        self_mode=self_mode,
        self_mode_span=self_mode_span,
        err_type=signature.err,
        err_span=signature.err_span,
        loc=span_of(t),
        name_span=span_of(name_tok),
        ret_span=signature.ret_span,
        static_span=span_of(static_tok) if static_tok is not None else None,
        body=body,
        dont_panic=dont_panic,
    )
    if body is not None:
        method.doc = lift_body_doc(body, ast_builder)
        method.default = _default_declaration(method, body)
    return method


def _default_declaration(method: PerkMethodSignature, body: Block) -> FuncDef:
    """The default body of a perk method as a declaration: it shares the parameters, the
    types and the block of the method (`PerkMethodSignature.default`)."""
    return FuncDef(
        name=method.name,
        params=method.params,
        ret=method.ret,
        body=body,
        err_type=method.err_type,
        loc=method.loc,
        name_span=method.name_span,
        ret_span=method.ret_span,
        err_span=method.err_span,
        self_mode=method.self_mode,
        self_mode_span=method.self_mode_span,
        static_span=method.static_span,
        dont_panic=method.dont_panic,
    )


def parse_handle_extend_stmt_with(t: Tree, ast_builder: 'ASTBuilder') -> ExtendWithDef:
    """Handle extend_stmt when it's a perk implementation."""

    target_type_node = None
    for child in t.children:
        if is_type_node(child):
            target_type_node = child
            break

    suffix = None
    for child in t.children:
        if isinstance(child, Tree) and child.data == "extend_with_def":
            suffix = child
            break

    if not suffix:
        ice(t, "missing extend_with_def suffix")

    perk_node = first_tree(suffix.children, "implemented_perk")
    if perk_node is None:
        ice(suffix, "missing implemented_perk")
    perk_names = name_tokens(perk_node.children)
    if not perk_names:
        ice(perk_node, "missing perk NAME")

    methods = parse_impl_methods(suffix.children, ast_builder)
    for method in methods:
        if method.borrowed_return is not None:
            refuse_borrowed_return(method.borrowed_return.span, "perk_implementation",
                                   ast_builder)
            method.borrowed_return = method.borrowed_return.refuse()

    attach_docs(suffix.children, methods, ast_builder)
    from sushi_lang.semantics.ast_builder.types.generics import (
        declared_target_params, parse_extension_target, reject_unused_target_params)
    declared = declared_target_params(first_tree(t.children, "type_params"), ast_builder)
    target_type, target_params = (parse_extension_target(target_type_node, ast_builder,
                                                         declared)
                                  if target_type_node else (None, ()))
    reject_unused_target_params(declared, target_params, target_type_node, ast_builder)

    return ExtendWithDef(
        target_type=target_type,
        target_params=target_params,
        perk_name=str(perk_names[-1]),
        methods=methods,
        loc=span_of(t),
        target_type_span=span_of(target_type_node),
        perk_name_span=span_of(perk_node),
        perk_namespace=str(perk_names[0]) if len(perk_names) > 1 else None,
    )


