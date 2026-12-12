"""Aggregate lowering: the constructions and the places (docs/design/ir.md 7.4, 7.10).

The rows of a struct, an enum, a tuple and an array construction, of a range, and of the
places that read into a value (a member read `x.m`, an index `a[i]` and a slice `a[i..j]`)
are in the one table `LOWERING` of `lower_nodes.py`; this module holds their lowering. A
call shape gives a construction through `_call` and `_dotted` there, and calls
`struct_init` and `enum_init` here.

What a written name before a dot denotes decides each node, and lowering reads it from
`Bindings` and from the declaration tables (`DeclLookup`), never from a type:

- A struct name as the callee is a `StructInit`, also when the name is a concrete
  function of another unit and no function of the unit or generic function of the scope
  takes the call (#1076). It keeps
  `decl_loc`, where a diagnostic of its written type points, and `named`, true for a
  named construction. A named construction gives `fields` in the declaration order of
  the struct, and `written_order` keeps the order that the source writes, which is the
  order of evaluation (ruling R1). SHIR has no temporary for it:
  SHIR-to-SLIR lowering evaluates the fields in `written_order` where it lowers the
  expression. A named construction whose names are not the fields of a struct (an
  unknown, a repeated or a missing name), or whose name has no struct, keeps its fields
  in the written order and its written names in `names`: the program has an error, and
  the typecheck pass reports it (CE2080, CE2081, CE2082).
- `T.m(...)` and `T.m` on an enum `T` with a variant `m` are an `EnumInit`, also behind an
  alias. The declaration is the written name, the alias included (`geo.Sign`), as a pattern
  names it.
- `ns.m` on a namespace is the `ConstRef`, the `StorageRef` or the `GlobalRef` of what the
  namespace holds under `m`, with the qualified name as written. A function and a C global
  of an `unsafe external` block (`libc.environ`) are a `GlobalRef`. A type and a name that
  the namespace does not hold are holes.
- Any other `x.m` is a `Field` of `x`. Which field it is, and its index, are answers of the
  typecheck pass (ruling S5).
- `a[i]` is an `Index` with the index as written, and with the `unchecked` mark that the
  AST builder puts on an index in a `dont_panic` body (ir.md 4.9). A range in the index
  position is a slice (docs/design/slices.md): a `Slice` with the bounds and `inclusive` of
  the range. The open slice `a[i..]` has no end. A slice with a reversed range is an error
  hole: the program always has an error (CE2122), and a `Slice` has no field for `.rev()`,
  so the hole never stops strict mode.

`from([...])` and `new()` are an `ArrayInit` of the kind `Dynamic`, and `[...]` one of the
kind `Fixed`, with a run for each element: `Single`, `Repeat` (the value, then the count:
ruling R2) and `RangeRun`. A range is a `Range` in each position, a run and a value alike.
The count of a repeat, the bounds of a range or a slice and an index are as written:
lowering records no value (ir.md 7.4).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional, Sequence, cast

from sushi_lang.semantics import ast as a
from sushi_lang.semantics.array_runs import is_range_element
from sushi_lang.semantics.receiver import RECEIVER_NAME
from sushi_lang.semantics.shir import bindings as bd
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.lookup import GLOBAL_KINDS, VARIABLE_KIND, DeclLookup
from sushi_lang.semantics.shir.nodes import UnknownMember
from sushi_lang.semantics.typesys import UnknownType
from sushi_lang.semantics.written_types import WrittenType, written_name

if TYPE_CHECKING:
    from sushi_lang.internals.report import Span
    from sushi_lang.semantics.shir.lower_nodes import BodyLowerer


# -- constructions ---------------------------------------------------------------------


def struct_init(lw: BodyLowerer, node: Any, written: str, declared: str, args: list[Any],
                names: Optional[list[str]], decl_loc: Span) -> e.ShirExpr:
    """`S(...)`, `S(f: ...)` or `ns.S(...)`: the struct `written`, which the table calls `declared`.

    A positional construction keeps its arguments as written. A named one puts them in the
    declaration order, and `written_order` keeps the order of evaluation (ruling R1). A
    named one whose names are not the fields of the struct keeps the written order and
    the written names. `decl_loc` is where a diagnostic of the written type points (R25).
    """
    positions = None if names is None else _declared_positions(lw.lookup, declared, names)
    ident = lw.ident()
    written_args = lw.arguments(args)
    decl = lw.decls.refer(written)
    named = names is not None
    if positions is None:
        kept = None if names is None else tuple(names)
        return e.StructInit(ident, lw.span(node), decl, written_args, tuple(range(len(args))),
                            kept, named, decl_loc)
    fields = [arg for _position, arg in sorted(zip(positions, written_args, strict=True),
                                               key=lambda pair: pair[0])]
    return e.StructInit(ident, lw.span(node), decl, fields, tuple(positions), None, named,
                        decl_loc)


def _declared_positions(lookup: Optional[DeclLookup], declared: str,
                        names: Sequence[str]) -> Optional[list[int]]:
    """The declaration position of each written name, or None when the names are not the
    fields of the struct: a name that it does not declare, a repeated or a missing one."""
    fields = None if lookup is None else lookup.field_names(declared)
    if fields is None or sorted(names) != sorted(fields):
        return None
    return [fields.index(name) for name in names]


def enum_init(lw: BodyLowerer, node: Any, ty: WrittenType, variant: str,
              args: list[Any]) -> e.EnumInit:
    """The variant `variant` of the enum that `ty` writes, with the payload as written."""
    ident = lw.ident()
    return e.EnumInit(ident, lw.span(node), lw.decls.refer(written_name(ty)), variant,
                      lw.arguments(args), lw.span(node.receiver))


def lower_tuple(lw: BodyLowerer, node: a.TupleLiteral) -> e.TupleInit:
    ident = lw.ident()
    return e.TupleInit(ident, lw.span(node), [lw.expr(part) for part in node.elements])


# -- arrays ----------------------------------------------------------------------------


def lower_array(lw: BodyLowerer, node: a.ArrayLiteral) -> e.ArrayInit:
    """`[...]`: a fixed array."""
    ident = lw.ident()
    return e.ArrayInit(ident, lw.span(node), e.Fixed(), _runs(lw, node.elements))


def lower_from(lw: BodyLowerer, node: a.DynamicArrayFrom) -> e.ArrayInit:
    """`from([...])`: a dynamic array with the runs of its literal (ir.md 7.10)."""
    ident = lw.ident()
    return e.ArrayInit(ident, lw.span(node), e.Dynamic(), _runs(lw, node.elements.elements))


def lower_new(lw: BodyLowerer, node: a.DynamicArrayNew) -> e.ArrayInit:
    """`new()`: a dynamic array with no run."""
    return e.ArrayInit(lw.ident(), lw.span(node), e.Dynamic(new=True), [])


def _runs(lw: BodyLowerer, elements: list[a.ArrayElement]) -> list[e.ArrayRun]:
    return [_run(lw, element) for element in elements]


def _run(lw: BodyLowerer, element: a.ArrayElement) -> e.ArrayRun:
    """One element. A repeat lowers its value first and then its count (ruling R2).

    A range with a count (`[0..3; 2]`) is a repeat as written, and the typecheck pass
    refuses it.
    """
    if element.count is not None:
        value = lw.expr(element.value)
        return e.Repeat(value, lw.expr(element.count))
    if is_range_element(element):
        return e.RangeRun(lower_range(lw, cast(a.RangeExpr, element.value)))
    return e.Single(lw.expr(element.value))


def lower_range(lw: BodyLowerer, node: a.RangeExpr) -> e.Range:
    """`a..b`, `a..=b` and `(a..b).rev()`."""
    ident = lw.ident()
    start = lw.expr(node.start)
    return e.Range(ident, lw.span(node), start, lw.expr(cast(a.Expr, node.end)),
                   node.inclusive, node.reverse)


# -- an index and a slice --------------------------------------------------------------


def lower_index(lw: BodyLowerer, node: a.IndexAccess) -> e.ShirExpr:
    """`a[i]`, or the slice `a[i..j]` when the index is a range."""
    if node.is_slice:
        return _slice(lw, node, cast(a.RangeExpr, node.index))
    ident = lw.ident()
    base = lw.expr(node.array)
    return e.Index(ident, lw.span(node), base, lw.expr(node.index), node.unchecked)


def _slice(lw: BodyLowerer, node: a.IndexAccess, bounds: a.RangeExpr) -> e.ShirExpr:
    """`a[i..j]`, `a[i..=j]` and `a[i..]`: a borrowed view. An open slice has no end. A
    reversed range is an error hole (CE2122) with the span of the range, where the error
    points.

    A borrow of the slice in a `let peek` is refused first (CE2404, the slice is a
    temporary), so the hole accepts CE2404 too.
    """
    if bounds.reverse:
        return lw.error_hole(bounds, "CE2122", "CE2404")
    ident = lw.ident()
    base = lw.expr(node.array)
    start = lw.expr(bounds.start)
    end = None if bounds.end is None else lw.expr(bounds.end)
    return e.Slice(ident, lw.span(node), base, start, end, bounds.inclusive)


# -- a member read ---------------------------------------------------------------------


def lower_member(lw: BodyLowerer, node: a.MemberAccess) -> e.ShirExpr:
    """`x.m`: a member of a namespace, a unit variant of an enum, or a field of a value."""
    found = lw.bindings.resolution_of(node.receiver)
    if isinstance(found, bd.Namespace):
        return _namespace_member(lw, node, found.name)
    held = lw.held_before_dot(node)
    # A held receiver with no written type name holds no variant: `Self` of a `T[]`
    # target (the scope pass said CE2105). A type parameter is held on a `DotCall` only,
    # never on a member read, so it never reaches here. The member is read on the written
    # name `Self`, which names no enum.
    ty = (lw.type_before_dot(node.receiver) if held is None
          else held.name or UnknownType(RECEIVER_NAME))
    if ty is not None:
        return _unit_variant(lw, node, ty)
    ident = lw.ident()
    return e.Field(ident, lw.span(node), lw.expr(node.receiver), node.member,
                   node.member_span or lw.span(node))


def _namespace_member(lw: BodyLowerer, node: a.MemberAccess, alias: str) -> e.ShirExpr:
    """`ns.m`: what the namespace holds under `m`, by the qualified name as written."""
    lookup = lw.lookup
    kind = None if lookup is None else lookup.member_kind(alias, node.member)
    loc = lw.span(node)
    written = f"{alias}.{node.member}"
    if kind == "constant":
        return e.ConstRef(lw.ident(), loc, lw.decls.refer(written))
    if kind == VARIABLE_KIND:
        return e.StorageRef(lw.ident(), loc, lw.decls.refer(written))
    if kind in GLOBAL_KINDS:
        return e.GlobalRef(lw.ident(), loc, lw.decls.refer(written))
    return lw.hole(node)


def _unit_variant(lw: BodyLowerer, node: a.MemberAccess, ty: WrittenType) -> e.ShirExpr:
    """`T.V`: a variant with no payload.

    Any other member of a type is an error hole: the program always has an error. A name
    that is no variant is CE2045 on an enum (a static too, because a static is a value only
    in a call), and a member of another type is CE2105, or CE2007 or CE2008 behind an
    alias. The hole keeps the written type, the member and its span, which CE2045 reads
    (ir.md 7.4). With no lookup, it is a hole.
    """
    if lw.lookup is None:
        return lw.hole(node)
    if not lw.lookup.is_variant(str(ty), node.member):
        member = UnknownMember(written_name(ty), node.member,
                               node.member_span or lw.span(node))
        return lw.error_hole(node, "CE2045", "CE2105", "CE2007", "CE2008", member=member)
    return enum_init(lw, node, ty, node.member, [])
