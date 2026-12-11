"""Parser for generic type instantiations."""
from __future__ import annotations
from typing import (Callable, Dict, List, Mapping, NoReturn, Optional,
                    TYPE_CHECKING, Tuple)
from types import MappingProxyType
from lark import Tree, Token
from sushi_lang.internals.diagnostics import SyntaxDiagnostic
from sushi_lang.semantics.generics.extension_targets import TargetParams
from sushi_lang.semantics.generics.types import GenericTypeRef
from sushi_lang.semantics.typesys import Type
from sushi_lang.semantics.ast import BoundedTypeParam
from sushi_lang.semantics.ast_builder.utils.tree_navigation import (
    first_name, first_tree, ice, is_type_node, name_tokens)
from sushi_lang.internals.report import Span, span_of

if TYPE_CHECKING:
    from sushi_lang.semantics.ast_builder.builder import ASTBuilder


def _is_type_arg(child: object) -> bool:
    """An element of a `type_list`: a type, or a bounded type argument (`T: Clone`)."""
    return is_type_node(child) or (isinstance(child, Tree)
                                   and child.data == "bounded_type_arg")


# What one reader makes of one element of a `type_list`: the type, and what a target
# argument declares (None outside a target).
ArgReader = Callable[[Tree], Tuple[Optional[Type], Optional[BoundedTypeParam]]]


def _read_type_args(type_list_node: Tree, read_arg: ArgReader
                    ) -> Tuple[List[Type], TargetParams]:
    """Each element of a `type_list` through `read_arg`: the ONE walk of the list.

    The grammar gives every element a shape that reads as a type, so an element that
    reads as nothing is a fault of the builder: dropping it would change the count of
    the arguments in silence.
    """
    args: List[Type] = []
    params: List[Optional[BoundedTypeParam]] = []
    for child in type_list_node.children:
        if not _is_type_arg(child):
            continue
        arg_type, param = read_arg(child)
        if arg_type is None:
            ice(child, "a type argument read as no type")
        args.append(arg_type)
        params.append(param)
    return args, tuple(params)


def _read_generic(node: Tree, read_arg: ArgReader
                  ) -> Tuple[Optional[GenericTypeRef], TargetParams]:
    """A generic type instantiation, bare or behind an alias: the ONE reader of its parts.

    `qualified_generic_type_t` carries two NAMEs and `generic_type_t` one. The
    qualifier is recorded and the base name is the table key (Ruling 4).
    """
    names = name_tokens(node.children)
    type_list_node = first_tree(node.children, "type_list")
    if not names or type_list_node is None:
        return None, ()
    args, params = _read_type_args(type_list_node, read_arg)
    if not args:
        return None, ()
    namespace = str(names[0]) if len(names) > 1 else None
    return (GenericTypeRef(base_name=str(names[-1]), type_args=tuple(args),
                           namespace=namespace), params)


def _plain_reader(ast_builder: 'ASTBuilder') -> ArgReader:
    """Every position but the top level of a target: a bound reaches `_parse_type` (CE6110)."""
    return lambda child: (ast_builder._parse_type(child), None)


def parse_type_list(type_list_node: Tree, ast_builder: 'ASTBuilder') -> List[Type]:
    """Turn a `type_list` parse node into a list of resolved Types.

    A bounded argument goes through `_parse_type` too, which refuses it (CE6110): this
    reader serves every position but the top level of an `extend` target.
    """
    return _read_type_args(type_list_node, _plain_reader(ast_builder))[0]


# The two grammar nodes of a bound in a type position: `T: Clone` in a type-argument
# list, and `(T: Clone)` as a parenthesized type. Every position refuses one (CE6110).
BOUNDED_ARGUMENT_NODES = ("bounded_type_arg", "bounded_paren_t")


# What `extend@(...)` declares, by name (#1442): the one source of a target's type
# parameters. Empty for a target with no `@(...)` list.
DeclaredParams = Mapping[str, BoundedTypeParam]
NO_DECLARED_PARAMS: DeclaredParams = MappingProxyType({})


def declared_target_params(type_params_node: Optional[Tree],
                           ast_builder: 'ASTBuilder') -> Dict[str, BoundedTypeParam]:
    """The type parameters an `extend@(...)` list declares, by name, in written order.

    A name written twice is CE2133 at the second one: the target could not tell the two
    apart (#1442).
    """
    declared: Dict[str, BoundedTypeParam] = {}
    for param in parse_bounded_type_params(type_params_node) or ():
        if param.name in declared:
            ast_builder.recover(
                SyntaxDiagnostic("CE2133", span=param.loc, name=param.name).help(
                    f"remove the second '{param.name}', or give it a name of its own"),
                None)
            continue
        declared[param.name] = param
    return declared


def parse_extension_target(node: Tree, ast_builder: 'ASTBuilder',
                           declared: DeclaredParams = NO_DECLARED_PARAMS
                           ) -> Tuple[Optional[Type], TargetParams]:
    """The target of an `extend`, and the declared type parameter at each top-level argument.

    The second value is index-aligned with the `@(...)` arguments, or it holds the one
    array element: the `BoundedTypeParam` that `extend@(...)` declares for a bare name
    there, and None for every other argument (#1442). A bound in the target itself goes
    through `_parse_type`, which refuses it (CE6110): a bound stands in the list.
    """
    if node.data in ("generic_type_t", "qualified_generic_type_t"):
        return _read_generic(node, _target_reader(ast_builder, declared))
    if node.data == "dynamic_array_t":
        element = next((child for child in node.children if is_type_node(child)), None)
        if element is not None:
            return ast_builder._parse_type(node), (_declared_at(element, declared),)
    return ast_builder._parse_type(node), ()


def _target_reader(ast_builder: 'ASTBuilder', declared: DeclaredParams) -> ArgReader:
    """A `@(...)` target argument: its type, and the parameter it declares, if any."""
    return lambda child: (ast_builder._parse_type(child), _declared_at(child, declared))


def _declared_at(node: Tree, declared: DeclaredParams) -> Optional[BoundedTypeParam]:
    """The declared type parameter a bare name at the top level of a target names.

    A `peek` on an iterator item is part of the item mode, so `Iterator@(peek T)` names
    `T` too.
    """
    if node.data == "reference_t":
        node = next((child for child in node.children if is_type_node(child)), node)
    if node.data != "name_t":
        return None
    name = first_name(node.children)
    return declared.get(str(name)) if name is not None else None


def parse_method_target(node: Tree, ast_builder: 'ASTBuilder',
                        declared: DeclaredParams = NO_DECLARED_PARAMS
                        ) -> Tuple[Optional[Type], TargetParams]:
    """The target of an extension method: `parse_extension_target`, and `Iterator@(...)`.

    An iterator target keeps its item, with its mode, as in a type position. A bare name
    that `extend@(...)` declares, as the item, is a type parameter, as it is in the
    element of an array target. A perk implementation reads its target here too, so
    that the collect pass knows an iterator target and refuses it with CE4025 (#1515):
    an iterator is no target of a perk implementation.
    """
    from sushi_lang.semantics.ast_builder.types.iterators import (
        is_iterator_node, parse_iterator_type)
    if node.data not in ("generic_type_t", "qualified_generic_type_t") \
            or not is_iterator_node(node):
        return parse_extension_target(node, ast_builder, declared)
    type_list = first_tree(node.children, "type_list")
    if type_list is None:
        ice(node, "a generic type without a type list")
    args = [child for child in type_list.children if _is_type_arg(child)]
    target = parse_iterator_type(node, args, ast_builder)
    return target, (_declared_at(args[0], declared),)


def reject_unused_target_params(declared: DeclaredParams, params: TargetParams,
                                target_node: Optional[Tree],
                                ast_builder: 'ASTBuilder') -> None:
    """CE2132 for a type parameter that `extend@(...)` declares and the target does not hold.

    A type parameter of an extension is solved from the receiver alone, so a parameter
    that the target does not name can never be solved (#1442). A name that the target
    holds deeper than its top level (`extend@(T) T[][]`, `extend@(T) Box@(T[])`) is not
    this error: the collect pass judges that target (CE2101 for an array).
    """
    used = {param.name for param in params if param is not None}
    if target_node is not None:
        used |= _held_names(target_node, top=True)
    for name, param in declared.items():
        if name in used:
            continue
        ast_builder.recover(
            SyntaxDiagnostic("CE2132", span=param.loc, name=name).help(
                f"write '{name}' as an argument of the target, or remove it from the "
                f"'extend@(...)' list"), None)


def _held_names(node: Tree, top: bool) -> set:
    """The names that a target holds in a type-argument, element or item position, at
    any depth. The base name of a generic (`Box` in `Box@(i32)`) and a target that is a
    bare name (`extend@(T) T`) hold no parameter."""
    if node.data == "name_t":
        name = first_name(node.children)
        return set() if top or name is None else {str(name)}
    children = node.children
    if node.data in ("generic_type_t", "qualified_generic_type_t"):
        children = first_tree(node.children, "type_list").children
    held: set = set()
    for child in children:
        if isinstance(child, Tree):
            held |= _held_names(child, top=False)
    return held


def _target_param(node: Tree) -> BoundedTypeParam:
    """A bare name or a bounded name, with its span."""
    name = first_name(node.children)
    if name is None:
        ice(node, "a target argument without a name")
    constraints, namespaces, spans = parse_perk_constraints(
        first_tree(node.children, "perk_constraints"))
    return BoundedTypeParam(name=str(name), constraints=constraints, loc=span_of(node),
                            constraint_namespaces=namespaces, constraint_spans=spans)


def reject_misplaced_bound(node: Tree) -> NoReturn:
    """CE6110: a bound in a type position that is not the top level of an `extend` target.

    Fatal, as CE6105 is, so that no later pass sees a half-built type.
    """
    param = _target_param(node)
    perks = " + ".join(param.written_constraints())
    raise SyntaxDiagnostic("CE6110", span=span_of(node), param=param.name, perks=perks) \
        .help(f"write the bound in the type-parameter list of the declaration: "
              f"'@({param.name}: {perks})'")


def parse_generic_type(node: Tree, ast_builder: 'ASTBuilder') -> Optional[Type]:
    """Parse a generic type instantiation, bare or behind an alias (`_read_generic`).

    `Iterator@(...)` is the compiler's own type, and its item takes a mode.
    """
    from sushi_lang.semantics.ast_builder.types.iterators import (
        is_iterator_node, parse_iterator_type)
    if is_iterator_node(node):
        type_list = first_tree(node.children, "type_list")
        if type_list is None:
            ice(node, "a generic type without a type list")
        args = [child for child in type_list.children if _is_type_arg(child)]
        return parse_iterator_type(node, args, ast_builder)
    return _read_generic(node, _plain_reader(ast_builder))[0]


def parse_bounded_type_params(type_params_node: Optional[Tree]) -> Optional[List[BoundedTypeParam]]:
    """Parse type_params node and extract bounded type parameters with constraints."""
    if type_params_node is None:
        return None

    param_list_node = first_tree(type_params_node.children, "type_param_list")
    if param_list_node is None:
        return None

    bounded_params: List[BoundedTypeParam] = []

    # `type_param_list: type_param ("," type_param)*` and `type_param` carries no `?`,
    # so every child is a `type_param` Tree. A bare NAME Token never arrives here.
    for child in param_list_node.children:
        if isinstance(child, Tree) and child.data == "type_param":
            # A type pack (`...Ts`) is prefixed with an ELLIPSIS token; the NAME is
            # then `children[1]`. A regular param has no prefix (NAME is first).
            is_pack = any(
                isinstance(c, Token) and c.type == "ELLIPSIS"
                for c in child.children
            )

            param_name = first_name(child.children)
            if param_name is None:
                continue

            perk_constraints_node = first_tree(child.children, "perk_constraints")
            constraints, namespaces, spans = parse_perk_constraints(
                perk_constraints_node)

            bounded_params.append(BoundedTypeParam(
                name=str(param_name),
                constraints=constraints,
                loc=span_of(child),
                is_pack=is_pack,
                constraint_namespaces=namespaces,
                constraint_spans=spans,
            ))

    return bounded_params if bounded_params else None


def parse_perk_constraints(
    perk_constraints_node: Optional[Tree],
) -> tuple[List[str], List[Optional[str]], List[Optional[Span]]]:
    """The perk names one type parameter is constrained by, their qualifiers and spans.

    Index-aligned lists rather than one list of triples: `constraints` is the table key
    every existing reader wants, only the rule that checks a qualifier reaches for the
    second (`docs/design/unit-namespaces.md` section 5), and only a diagnostic reaches
    for the third. A span covers the `perk_constraint` node whole, so a qualified name
    is marked with its qualifier (#706).
    """
    constraints: List[str] = []
    namespaces: List[Optional[str]] = []
    spans: List[Optional[Span]] = []
    if perk_constraints_node is None:
        return constraints, namespaces, spans

    constraint_list_node = first_tree(perk_constraints_node.children,
                                      "perk_constraint_list")
    if constraint_list_node is None:
        return constraints, namespaces, spans

    for constraint_child in constraint_list_node.children:
        if not isinstance(constraint_child, Tree) or constraint_child.data != "perk_constraint":
            continue
        names = name_tokens(constraint_child.children)
        if not names:
            continue
        constraints.append(str(names[-1]))
        namespaces.append(str(names[0]) if len(names) > 1 else None)
        spans.append(span_of(constraint_child))

    return constraints, namespaces, spans
