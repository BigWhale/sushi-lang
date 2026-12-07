"""Struct definition and field parsing."""
from __future__ import annotations
from typing import TYPE_CHECKING, List, Optional
from lark import Token, Tree
from sushi_lang.semantics.ast import StructDef, StructField
from sushi_lang.semantics.ast_builder.utils.tree_navigation import (
    expect, first_name, first_tree, ice, is_type_node, read_public)
from sushi_lang.semantics.ast_builder.declarations.docs import attach_docs
from sushi_lang.semantics.ast_builder.types.generics import parse_bounded_type_params
from sushi_lang.internals.diagnostics import SyntaxDiagnostic
from sushi_lang.internals.report import Span, span_of
from sushi_lang.semantics.visibility import declared_public

if TYPE_CHECKING:
    from sushi_lang.semantics.ast_builder.builder import ASTBuilder


def parse_structdef(t: Tree, ast_builder: 'ASTBuilder') -> StructDef:
    """Parse struct_def: (PUBLIC [struct_marker])? STRUCT NAME [type_params] ":" _NEWLINE _INDENT struct_field+ _DEDENT"""
    t = expect(t, "struct_def")

    name_tok = first_name(t.children)
    if name_tok is None:
        ice(t, "missing struct NAME")

    type_params_node = first_tree(t.children, "type_params")
    type_params = parse_bounded_type_params(type_params_node) if type_params_node else None

    fields: List[StructField] = []
    for child in t.children:
        if isinstance(child, Tree) and child.data == "struct_field":
            fields.append(parse_structfield(child, ast_builder))

    if not fields:
        ice(t, "struct must have at least one field")

    attach_docs(t.children, fields, ast_builder)

    marked, public_span = read_public(t.children)
    opaque = _opaque_marker(first_tree(t.children, "struct_marker"))

    return StructDef(
        name=str(name_tok),
        fields=fields,
        type_params=type_params,
        loc=span_of(t),
        name_span=span_of(name_tok),
        is_public=declared_public("struct", marked),
        public_span=public_span,
        opaque_span=opaque,
    )


def _opaque_marker(node: Optional[Tree]) -> Optional[Span]:
    """The span of the `opaque` marker, or None. The word is a NAME in the grammar, so
    that `opaque` stays an identifier; any other word is refused as the parser refuses a
    token (CE6001)."""
    if node is None:
        return None
    word = node.children[0]
    if not isinstance(word, Token) or word.type != "NAME":
        ice(node, "a struct_marker with no NAME")
    if word.value != "opaque":
        raise SyntaxDiagnostic("CE6001", span=span_of(word), token=str(word.value)).help(
            "only `opaque` can stand between `public` and `struct`")
    return span_of(word)


def parse_structfield(t: Tree, ast_builder: 'ASTBuilder') -> StructField:
    """Parse struct_field: type NAME _NEWLINE"""
    t = expect(t, "struct_field")

    type_node = None
    for child in t.children:
        if is_type_node(child):
            type_node = child
            break

    name_tok = first_name(t.children)
    if name_tok is None:
        ice(t, "missing field NAME")

    field_type = ast_builder._parse_type(type_node) if type_node else None

    return StructField(
        ty=field_type,
        name=str(name_tok),
        loc=span_of(t),
    )


