"""Atom and call chain expression parsing."""
from __future__ import annotations
from typing import TYPE_CHECKING
from lark import Tree, Token
from sushi_lang.semantics.ast import (
    Expr, Name, BlankLit, MemberAccess, DotCall, TryExpr, Call, TupleLiteral, RangeExpr)
from sushi_lang.semantics.ast_builder.utils.tree_navigation import read_method_name, unhandled
from sushi_lang.internals.report import span_of

if TYPE_CHECKING:
    from sushi_lang.semantics.ast_builder.builder import ASTBuilder


def expr_atom(atom: Tree | Token, ast_builder: 'ASTBuilder') -> Expr:
    """Parse atom: INT | TRUE | FALSE | NAME | array_literal | \"(\" expr \")\" """
    from sushi_lang.semantics.ast_builder.expressions import literals, arrays

    if isinstance(atom, Token):
        return literals.expr_from_token(atom, ast_builder)

    if isinstance(atom, Tree) and atom.data == "array_literal":
        return arrays.array_literal(atom, ast_builder)

    if isinstance(atom, Tree) and atom.data == "dynamic_array_new":
        return arrays.dynamic_array_new(atom)

    if isinstance(atom, Tree) and atom.data == "dynamic_array_from":
        return arrays.dynamic_array_from(atom, ast_builder)

    if isinstance(atom, Tree) and atom.data == "tuple_literal":
        return TupleLiteral(elements=[ast_builder._expr(child) for child in atom.children
                                      if isinstance(child, (Tree, Token))],
                            loc=span_of(atom))

    if isinstance(atom, Tree) and atom.data == "blank_literal":
        return BlankLit(loc=span_of(atom))

    # Primitive float type names usable as a static-method namespace, e.g.
    # f64.from_bits(bits) / f32.from_bits(bits). They lower to a Name receiver so the
    # call chain builds a DotCall, exactly like List.new(). A bare `f64`/`f32` in value
    # position is meaningless and is rejected downstream by the from_bits handler.
    if isinstance(atom, Tree) and atom.data == "f64_name":
        return Name(id="f64", loc=span_of(atom))

    if isinstance(atom, Tree) and atom.data == "f32_name":
        return Name(id="f32", loc=span_of(atom))

    # `string.from_bytes(nom b)` (#1091): the same device for the string type name.
    if isinstance(atom, Tree) and atom.data == "string_name":
        return Name(id="string", loc=span_of(atom))

    # `char.from_u32(v)`: the same device for the char type name.
    if isinstance(atom, Tree) and atom.data == "char_name":
        return Name(id="char", loc=span_of(atom))

    # Expression-body lambda literal (closure). Block-body lambdas are not atoms;
    # they are built from the `let` statement (see statements/variables.py).
    if isinstance(atom, Tree) and atom.data == "lambda_expr":
        from sushi_lang.semantics.ast_builder.expressions import lambdas
        return lambdas.parse_lambda(atom, ast_builder)

    # Everything else, a parenthesized expression included. `?atom` is inlined, so an
    # `atom` Tree never arrives: what stands here is an ordinary expression tree and
    # the WHOLE node goes back to the dispatcher, which names an unknown shape.
    # Taking its first Tree child dropped the operator and every operand but the
    # first (#496).
    return ast_builder._expr(atom)


def expr_call_chain(t: Tree, ast_builder: 'ASTBuilder') -> Expr:
    """Handle maybe_call: atom followed by zero or more calls/method_calls/member_access/index/try_op."""
    from sushi_lang.semantics.ast_builder.expressions import calls, members

    atom_node = t.children[0]
    result_expr = expr_atom(atom_node, ast_builder)

    for i in range(1, len(t.children)):
        call_node = t.children[i]
        if isinstance(call_node, Tree):
            if call_node.data == "call":
                if isinstance(result_expr, Name):
                    result_expr = calls.call_from_parts(result_expr, call_node, ast_builder)
                elif isinstance(result_expr, MemberAccess):
                    args, field_names = calls.extract_call_args(call_node, ast_builder)
                    type_args, type_args_loc = calls.extract_call_type_args(
                        call_node, ast_builder)
                    # A `@(...)` list is carried, never refused here: whether the
                    # receiver is a VALUE or a bound alias is a question only a pass
                    # with the namespace table can answer, and CE6102 asks it there
                    # (`docs/design/unit-namespaces.md` section 5.1).
                    result_expr = DotCall(
                        receiver=result_expr.receiver,
                        method=result_expr.member,
                        args=args,
                        field_names=field_names,
                        type_args=type_args,
                        type_args_loc=type_args_loc,
                        loc=_span_through(t, call_node)
                    )
                else:
                    # Call-through an arbitrary expression that evaluates to a
                    # function value: arr[0](), (e)(), getfn()(). The callee is
                    # any Expr; the type checker requires it to be a FunctionType.
                    args, field_names = calls.extract_call_args(call_node, ast_builder)
                    type_args, type_args_loc = calls.extract_call_type_args(
                        call_node, ast_builder)
                    result_expr = Call(
                        callee=result_expr,
                        args=args,
                        field_names=field_names,
                        type_args=type_args,
                        type_args_loc=type_args_loc,
                        loc=span_of(t),
                    )

            elif call_node.data == "method_call":
                method = str(read_method_name(call_node))
                args, field_names = calls.extract_call_args(call_node, ast_builder)
                if method == "rev" and isinstance(result_expr, RangeExpr):
                    result_expr = _reversed_range(result_expr, args,
                                                  _span_through(t, call_node), ast_builder)
                    continue
                # Carried, not read here: `sh.Point(y: 2, x: 1)` parses as a
                # method call on `sh`, and only a pass with the namespace table can
                # tell that it is a named struct construction (#561).
                result_expr = DotCall(
                    receiver=result_expr,
                    method=method,
                    args=args,
                    field_names=field_names,
                    loc=_span_through(t, call_node)
                )

            elif call_node.data == "member_access":
                result_expr = members.member_access_from_parts(
                    result_expr, call_node, _span_through(t, call_node))

            elif call_node.data in ("tuple_index", "tuple_index_pair"):
                result_expr = members.tuple_index_from_parts(
                    result_expr, call_node, _span_through(t, call_node))

            elif call_node.data == "index":
                result_expr = members.index_access_from_parts(
                    result_expr, call_node, ast_builder, _span_through(t, call_node))

            elif call_node.data == "try_op":
                result_expr = TryExpr(expr=result_expr, loc=_span_through(t, call_node))

            else:
                unhandled(call_node)

    return result_expr


def _reversed_range(expr: RangeExpr, args: list, loc, ast_builder: 'ASTBuilder') -> RangeExpr:
    """`(a..b).rev()` is the range node with `reverse` toggled, not a method call.

    A range is not a value (CE2122), so `.rev()` cannot be an ordinary method: the node
    stays one `RangeExpr`, and every reader of a range position sees it unchanged. The
    span grows to cover the call.
    """
    from sushi_lang.internals.diagnostics import SushiError

    folded = RangeExpr(start=expr.start, end=expr.end, inclusive=expr.inclusive,
                       reverse=not expr.reverse, loc=loc)
    if args:
        return ast_builder.recover(
            SushiError("CE2009", span=loc, name="rev", expected=0, got=len(args)), folded)
    return folded


def _span_through(chain: Tree, step: Tree):
    """The span of a chain from its first atom through `step`, not the whole chain."""
    whole, last = span_of(chain), span_of(step)
    if whole is None or last is None:
        return whole
    return type(whole)(whole.line, whole.col, last.end_line, last.end_col)
