"""Match statement and pattern parsing."""
from __future__ import annotations
import re
from typing import TYPE_CHECKING, List, Union
from lark import Tree, Token
from sushi_lang.semantics.ast import (
    Match, MatchArm, Pattern, LiteralPattern, WildcardPattern, OwnPattern, Block, Expr,
    NomBinding, OrPattern, PatternItem, RangePattern, RefBinding, TuplePattern,
)
from sushi_lang.semantics.ast_builder.utils.tree_navigation import first_tree, ice, expect, unhandled
from sushi_lang.semantics.ast_builder.utils.expression_discovery import EXPR_NODES
from sushi_lang.internals.diagnostics import SyntaxDiagnostic
from sushi_lang.internals.report import span_of

if TYPE_CHECKING:
    from sushi_lang.semantics.ast_builder.builder import ASTBuilder


def parse_match_stmt(node: Tree, ast_builder: 'ASTBuilder') -> Match:
    """Parse match_stmt: MATCH expr ":" _NEWLINE _INDENT match_arm+ _DEDENT"""
    scrutinee_tree = None
    arms: List[MatchArm] = []
    nom_token = None

    for child in node.children:
        if isinstance(child, Token) and child.type == "NOM":
            nom_token = child
        elif isinstance(child, Tree):
            if child.data == "match_arm":
                arms.append(parse_matcharm(child, ast_builder))
            elif child.data in EXPR_NODES and scrutinee_tree is None:
                scrutinee_tree = child

    if scrutinee_tree is None:
        ice(node, "missing scrutinee expression")

    if not arms:
        ice(node, "must have at least one match arm")

    scrutinee = ast_builder._expr(scrutinee_tree)
    return Match(scrutinee=scrutinee, arms=arms,
                 consumes_scrutinee=nom_token is not None,
                 loc=span_of(node))


_ARM_PATTERNS = ("pattern", "literal_pattern", "neg_literal_pattern", "range_pattern",
                 "wildcard_pattern", "tuple_pattern")


def _read_arm_pattern(t: Tree, ast_builder: 'ASTBuilder'
                      ) -> Union[Pattern, LiteralPattern, RangePattern, WildcardPattern,
                                 TuplePattern]:
    """Read one top-level pattern of an arm: the whole pattern, or one alternative."""
    if t.data == "tuple_pattern":
        return parse_tuple_pattern(t, ast_builder, nested=False)
    if t.data == "pattern":
        return parse_pattern(t, ast_builder)
    if t.data in ("literal_pattern", "neg_literal_pattern"):
        return parse_literal_pattern(t, ast_builder)
    if t.data == "range_pattern":
        return parse_range_pattern(t, ast_builder)
    if t.data == "wildcard_pattern":
        return WildcardPattern(loc=span_of(t))
    unhandled(t)


def parse_matcharm(t: Tree, ast_builder: 'ASTBuilder') -> MatchArm:
    """Parse match_arm: a pattern, or `|` alternatives of patterns, "->" and a body."""
    t = expect(t, "match_arm")

    pattern: Union[Pattern, LiteralPattern, RangePattern, WildcardPattern, TuplePattern,
                   OrPattern]
    alternatives_tree = first_tree(t.children, "arm_alternatives")
    pattern_tree = next((c for c in t.children
                         if isinstance(c, Tree) and c.data in _ARM_PATTERNS), None)
    if alternatives_tree is not None:
        alternatives: List[Union[PatternItem, WildcardPattern]] = [
            _read_arm_pattern(c, ast_builder)
            for c in alternatives_tree.children if isinstance(c, Tree)]
        pattern = OrPattern(alternatives=alternatives, loc=span_of(alternatives_tree))
    elif pattern_tree is not None:
        pattern = _read_arm_pattern(pattern_tree, ast_builder)
    else:
        ice(t, "missing pattern")

    body: Union[Expr, Block] = None  # type: ignore
    for child in t.children:
        if isinstance(child, Tree):
            if child.data == "block":
                body = ast_builder._block(child)
                break
            elif child.data == "match_arm_inline":
                inline_child = child.children[0]
                if isinstance(inline_child, Tree):
                    # Every statement alternative of `match_arm_inline` is named
                    # `<something>_stmt`, so the statement parser answers for all of
                    # them and the grammar stays the only list. A bare expression is
                    # the one alternative that is not a statement.
                    if inline_child.data.endswith("_stmt"):
                        body = Block(statements=ast_builder.stmt_parser.parse_stmts(inline_child),
                                     loc=span_of(child))
                    elif inline_child.data in EXPR_NODES:
                        body = ast_builder._expr(inline_child)
                    else:
                        unhandled(inline_child)
                else:
                    unhandled(inline_child)
                break

    if body is None:
        ice(t, "missing body")

    return MatchArm(pattern=pattern, body=body, loc=span_of(t))


def parse_literal_pattern(t: Tree, ast_builder: 'ASTBuilder') -> LiteralPattern:
    """Parse literal_pattern / neg_literal_pattern: an integer (#415), a byte (`a'x'`), a
    char (`'x'`) or a string arm.

    Delegates the token to `expr_from_token` so radix handling, underscore
    stripping, the leading-zero rejection (CE2071) and the string escapes stay in
    one place.
    """
    from sushi_lang.semantics.ast import CharLit, IntLit, StringLit
    from sushi_lang.semantics.ast_builder.expressions.literals import expr_from_token
    from sushi_lang.semantics.ast_builder.utils.string_processing import process_string_escapes

    tok = next((c for c in t.children if isinstance(c, Token)), None)
    if tok is None:
        ice(t, "literal pattern without a literal token")
    lit = expr_from_token(tok, ast_builder)
    if isinstance(lit, CharLit):
        return LiteralPattern(value=lit.value, display=str(tok.value), is_char=True,
                              loc=span_of(t))
    if isinstance(lit, StringLit):
        return LiteralPattern(value=lit.value, display=str(tok.value), loc=span_of(t))
    if tok.type == "STRING":
        # A hole is a run-time value. The substitute is the value the help asks for:
        # the same text with each brace escaped, with no hole.
        text = str(tok.value)[1:-1]
        escaped = re.sub(r"\\.|[{}]", lambda m: m[0] if len(m[0]) == 2 else "\\" + m[0], text)
        return ast_builder.recover(
            SyntaxDiagnostic("CE2123", span=span_of(tok))
            .help(f'write "{escaped}" to match the braces as text'),
            LiteralPattern(value=process_string_escapes(escaped), display=str(tok.value),
                           loc=span_of(t)))
    if not isinstance(lit, IntLit):
        ice(t, f"literal pattern is not an integer: {tok.value}")

    negative = t.data == "neg_literal_pattern"
    value = -lit.value if negative else lit.value
    display = f"-{tok.value}" if negative else str(tok.value)
    # A negated literal is a VALUE, never a bit pattern.
    radix = 10 if negative else lit.radix
    return LiteralPattern(value=value, display=display, radix=radix,
                          is_byte=lit.byte_spelling is not None, loc=span_of(t))


def parse_range_pattern(t: Tree, ast_builder: 'ASTBuilder') -> RangePattern:
    """Parse range_pattern: two literal bounds and `..` or `..=` between them."""
    t = expect(t, "range_pattern")
    bounds = [child for child in t.children if isinstance(child, Tree)]
    operator = next((child for child in t.children if isinstance(child, Token)), None)
    if len(bounds) != 2 or operator is None:
        ice(t, "a range pattern needs two bounds and an operator")
    low, high = (parse_literal_pattern(bound, ast_builder) for bound in bounds)
    return RangePattern(low=low, high=high, inclusive=operator.type == "RANGE_INCLUSIVE",
                        loc=span_of(t))


def _read_pattern_item(node: Tree, ast_builder: 'ASTBuilder',
                       tuple_nested: bool = True) -> PatternItem:
    """Read one `pattern_item`: a nested pattern, a wildcard, an `Own(...)`, a tuple
    pattern, a literal (an integer or a string), an integer range or a NAME.

    A binding MODE is not read here: `peek`/`poke` and `nom` rename the whole node
    (`ref_binding`, `nom_binding`), and `_read_list_item` reads a marked binding beside
    this one. `tuple_nested` is the CE2424 rule for a nested tuple pattern: a tuple in a
    tuple keeps the rule of its parent, and a tuple anywhere else is nested. Another shape
    is grammar/builder drift and is an ICE with a location -- a binding dropped without a
    word makes `Pattern.bindings` shorter than the payload, and the arity check downstream
    then blames the count of the payload.
    """
    inner_pattern = first_tree(node.children, "pattern")
    if inner_pattern is not None:
        return parse_pattern(inner_pattern, ast_builder, nested=True)

    if first_tree(node.children, "wildcard_pattern") is not None:
        return "_"

    inner_own = first_tree(node.children, "own_pattern_call")
    if inner_own is not None:
        return parse_own_pattern(inner_own, ast_builder)

    inner_tuple = first_tree(node.children, "tuple_pattern")
    if inner_tuple is not None:
        return parse_tuple_pattern(inner_tuple, ast_builder, nested=tuple_nested)

    literal = (first_tree(node.children, "literal_pattern")
               or first_tree(node.children, "neg_literal_pattern"))
    if literal is not None:
        return parse_literal_pattern(literal, ast_builder)

    range_tree = first_tree(node.children, "range_pattern")
    if range_tree is not None:
        return parse_range_pattern(range_tree, ast_builder)

    token = next((c for c in node.children if isinstance(c, Token)), None)
    if token is None or token.type != "NAME":
        ice(node, "invalid pattern item")
    return str(token.value)


def _read_list_item(child: Tree, owner: Tree, ast_builder: 'ASTBuilder', nested: bool,
                    tuple_nested: bool) -> PatternItem:
    """Read one item of a payload list or of a tuple pattern, a marked binding included.

    A reference binding (`poke x`) points into the scrutinee. It is legal at the top of an
    arm: a payload of the arm's enum pattern, or an element of the arm's tuple pattern at
    any tuple depth (#300 phase 3). In a NESTED position (`nested`) it stays CE2424:
    nested extraction walks through temporary copies, so a pointer into one writes to
    storage nobody reads.
    """
    if child.data == "ref_binding":
        mode_tok = next((c for c in child.children
                         if isinstance(c, Token) and c.type == "BORROW_MODE"), None)
        name_tok = next((c for c in child.children
                         if isinstance(c, Token) and c.type == "NAME"), None)
        if mode_tok is None or name_tok is None:
            ice(owner, "malformed ref_binding in pattern")
        if nested:
            return ast_builder.recover(
                SyntaxDiagnostic("CE2424", span=span_of(child))
                .help("bind the payload by value in the nested pattern, or "
                      "restructure to match the inner enum at the top level"),
                str(name_tok.value))
        return RefBinding(name=str(name_tok.value), mode=str(mode_tok.value),
                          loc=span_of(child))
    if child.data == "nom_binding":
        # `Variant(nom x)` (ruling R11): the arm TAKES this payload. Legal nested as well
        # as at the top level -- nothing here points into the scrutinee, so the
        # temporary-copy hazard that fences `poke` (CE2424) does not apply.
        name_tok = next((c for c in child.children
                         if isinstance(c, Token) and c.type == "NAME"), None)
        if name_tok is None:
            ice(owner, "malformed nom_binding in pattern")
        return NomBinding(name=str(name_tok.value), loc=span_of(child))
    if child.data == "pattern_item":
        return _read_pattern_item(child, ast_builder, tuple_nested=tuple_nested)
    if child.data == "item_alternatives":
        return _read_alternatives(child, owner, ast_builder, nested, tuple_nested)
    ice(child, "invalid pattern list child")


def _read_alternatives(child: Tree, owner: Tree, ast_builder: 'ASTBuilder', nested: bool,
                       tuple_nested: bool) -> OrPattern:
    """Read `|` alternatives in one position: `Maybe.Some(1 | 2)`.

    Each alternative is read as the position itself would be, so the CE2424 rule for a
    reference binding holds for each one.
    """
    alternatives: List[Union[PatternItem, WildcardPattern]] = [
        _read_list_item(alt, owner, ast_builder, nested, tuple_nested)
        for alt in child.children if isinstance(alt, Tree)]
    return OrPattern(alternatives=alternatives, loc=span_of(child))


def parse_tuple_pattern(t: Tree, ast_builder: 'ASTBuilder', nested: bool) -> TuplePattern:
    """Parse tuple_pattern: "(" pattern_item "," pattern_item ("," pattern_item)* ")"."""
    t = expect(t, "tuple_pattern")
    elements = [_read_list_item(child, t, ast_builder, nested=nested, tuple_nested=nested)
                for child in t.children if isinstance(child, Tree)]
    return TuplePattern(elements=elements, loc=span_of(t))


def parse_pattern(t: Tree, ast_builder: 'ASTBuilder', nested: bool = False) -> Pattern:
    """Parse pattern: [NAME "."] NAME "." NAME ["(" pattern_list ")"]"""
    t = expect(t, "pattern")

    names = [ch for ch in t.children if isinstance(ch, Token) and ch.type == "NAME"]
    if len(names) < 2:
        ice(t, "expected EnumName.VariantName format")

    # Three segments is `alias.Enum.Variant`; two is the bare form. A match arm has its
    # own production and counted to exactly two before section 5.2.
    namespace_tok = names[-3] if len(names) > 2 else None
    enum_name_tok = names[-2]
    variant_name_tok = names[-1]

    bindings: List[PatternItem] = []
    pattern_list_tree = first_tree(t.children, "pattern_list")
    if pattern_list_tree is not None:
        # `pattern_list: pattern_item ("," pattern_item)*` and `pattern_item` carries no
        # `?`, so every child is a Tree -- a `pattern_item`, or one of the two aliases
        # the marked forms rename it to (#635 closed the drift that dropped one).
        for child in pattern_list_tree.children:
            if not isinstance(child, Tree):
                ice(child, "invalid pattern_list child")
            bindings.append(_read_list_item(child, t, ast_builder, nested=nested,
                                            tuple_nested=True))

    return Pattern(
        enum_name=str(enum_name_tok.value),
        variant_name=str(variant_name_tok.value),
        bindings=bindings,
        enum_name_span=span_of(enum_name_tok),
        variant_name_span=span_of(variant_name_tok),
        namespace=None if namespace_tok is None else str(namespace_tok.value),
        loc=span_of(t),
    )


def parse_own_pattern(t: Tree, ast_builder: 'ASTBuilder') -> 'OwnPattern':
    """Parse own_pattern: NAME "(" pattern_item ")" """
    t = expect(t, "own_pattern_call")

    name_token = next((c for c in t.children if isinstance(c, Token) and c.type == "NAME"), None)
    if name_token is None or str(name_token.value) != "Own":
        ice(t, f"expected 'Own' in pattern, got {name_token.value if name_token else 'nothing'}")

    # `Own(poke x)` / `Own(peek x)` (#300 phase 1): the alias renames the whole
    # pattern_item tree, so the reference form arrives as a `ref_binding` sibling.
    # Malloc'd storage is naturally aligned, so the enum-payload wall that defers
    # plain `poke` pattern bindings (CE2424) does not apply here.
    ref_tree = first_tree(t.children, "ref_binding")
    if ref_tree is not None:
        mode_tok = next((c for c in ref_tree.children
                         if isinstance(c, Token) and c.type == "BORROW_MODE"), None)
        name_tok = next((c for c in ref_tree.children
                         if isinstance(c, Token) and c.type == "NAME"), None)
        if mode_tok is None or name_tok is None:
            ice(t, "malformed ref_binding inside Own pattern")
        return OwnPattern(
            inner_pattern=str(name_tok.value),
            inner_borrow=str(mode_tok.value),
            inner_borrow_span=span_of(ref_tree),
            loc=span_of(t)
        )

    # `Own(nom x)` would take the pointee out and leave the heap cell with nothing to
    # free it (ruling R11). Refused where it is written, rather than at a later pass that
    # would have to reconstruct what the user typed.
    nom_tree = first_tree(t.children, "nom_binding")
    if nom_tree is not None:
        nom_name_tok = next((c for c in nom_tree.children
                             if isinstance(c, Token) and c.type == "NAME"), None)
        if nom_name_tok is None:
            ice(t, "malformed nom_binding inside Own pattern")
        return ast_builder.recover(
            _take_from_own(span_of(nom_tree)),
            OwnPattern(inner_pattern=str(nom_name_tok.value), loc=span_of(t)))

    alternatives_tree = first_tree(t.children, "item_alternatives")
    if alternatives_tree is not None:
        inner_alternatives = _read_alternatives(alternatives_tree, t, ast_builder,
                                                nested=True, tuple_nested=True)
        _refuse_takes_inside_own(inner_alternatives, ast_builder)
        return OwnPattern(inner_pattern=inner_alternatives, loc=span_of(t))

    pattern_item_tree = first_tree(t.children, "pattern_item")
    if pattern_item_tree is None:
        ice(t, "own_pattern must contain a pattern_item")

    inner = _read_pattern_item(pattern_item_tree, ast_builder)
    if isinstance(inner, (Pattern, TuplePattern)):
        _refuse_takes_inside_own(inner, ast_builder)
    return OwnPattern(inner_pattern=inner, loc=span_of(t))


def _take_from_own(span) -> SyntaxDiagnostic:
    """CE2434: a `nom` binding anywhere inside an `Own(...)` pattern (ruling R11)."""
    return (SyntaxDiagnostic("CE2434", span=span)
            .help("bind the pointee by value, or `Own(poke x)` to write through it; to "
                  "take the value out, move the whole `Own@(T)` with a `nom` binding on "
                  "the payload that holds it"))


def _refuse_takes_inside_own(pattern: 'Pattern | TuplePattern | OrPattern',
                             ast_builder: 'ASTBuilder') -> None:
    """Refuse each `nom` binding nested in an `Own(...)` pattern, and bind it by value.

    A nested `Own(...)` refused its own inner pattern when it was built, so the walk
    stops there.
    """
    items: list
    if isinstance(pattern, Pattern):
        items = pattern.bindings
    elif isinstance(pattern, TuplePattern):
        items = pattern.elements
    else:
        items = pattern.alternatives
    for index, binding in enumerate(items):
        if isinstance(binding, NomBinding):
            items[index] = ast_builder.recover(_take_from_own(binding.loc), binding.name)
        elif isinstance(binding, (Pattern, TuplePattern, OrPattern)):
            _refuse_takes_inside_own(binding, ast_builder)
