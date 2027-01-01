"""SHIR to SLIR: the arms of an array (docs/design/ir.md 8.7, 8.9).

An `ArrayInit` is ONE `Aggregate(AggArray)` with a run for each run of the literal: the
values in the written order (ruling R1), the value of a repeat before its count (ruling R2).
A range is a sequence: two constant bounds give its first value and its count as constants
(`plan_range`), and a computed bound gives them as locals of the statement. An element is
the place `Index(place, i)`, and a slice is a `Slice` in a VIEW local, which owns nothing.
A slice and an index of a string are ONE `CharRange`, which gives the byte offsets and the
check. A slice is a `Slice` of the byte offsets; an index is the `CharDecode` of the one
character, and its check goes to RE2020. `s.get(i)` is the same `CharRange` and
`CharDecode`, and its check picks `Some` or `None`. Only the failing block counts the
characters, for the message.
A value of an owning element: a `Single` value moves into its slot, and a repeated value is
a borrow that the emitter copies into each slot. A write of an owning element drops the old
element after the new value and the check of the index (`lower_aggregate.part_write`).
Each index and each bound goes into a local of the statement first, so a later call cannot
change it between the check and the access. An index position takes any integer type, and
its value is widened to `i64` (`index_operand`, docs/adr/0001), a repeat count too. A
checked index reads the `i64` length (`length_of`), compares the two as `u64`, and goes to
the trap RE2020 on the failing edge, so a negative index and an index at or above the
length both fail; a slice checks `0 <= start <= end <= len` the same way and goes to
RE2028. An index under `dont_panic` has no check, and neither has a constant index that
typecheck proved in range. The locals of a compare get no storage marker. Each arm is a free
function that takes the `Lowering` of `lower.py` first.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.generics.list import TypeTables, parse_list_types
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.operators import BinOp
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import lower_aggregate as agg
from sushi_lang.semantics.slir import lower_views as views
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.lower_control import (
    I64_MAX, i64, index_operand, int_of, range_operands, widen_index)
from sushi_lang.semantics.slir.lower_values import Value
from sushi_lang.semantics.typesys import (
    ArrayType, BorrowMode, BuiltinType, DynamicArrayType, StructType, Type, deref_type,
)

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.lower import Block, Lowering

I64, U64, BOOL = BuiltinType.I64, BuiltinType.U64, BuiltinType.BOOL


def array_init(low: Lowering, node: e.ArrayInit) -> Value:
    """`Aggregate(AggArray)` of the type of the literal, its runs in order."""
    ty = low.type_of(node)
    if not isinstance(ty, (ArrayType, DynamicArrayType)):
        er.raise_internal_error("CE0000", span=node.loc,
                                detail=f"an array construction of {display_type(ty)} reached "
                                       f"SLIR")
    values: list[e.ShirExpr] = []
    for run in node.runs:
        if isinstance(run, e.Single):
            values.append(run.value)
        elif isinstance(run, e.Repeat):
            values += [run.value, run.count]
        else:
            values += [run.range.start, run.range.end]
    operands = iter(agg.in_written_order(low, values, range(len(values))))
    runs: list[r.ArrayRun] = []
    parts: list[p.Operand] = []
    for run in node.runs:
        if isinstance(run, e.Single):
            runs.append(r.RunOne())
            parts.append(next(operands))
        elif isinstance(run, e.Repeat):
            runs.append(r.RunRepeat())
            parts += [next(operands), widen_index(low, next(operands),
                                                  low.type_of(run.count), run.count.loc)]
        else:
            runs.append(r.RunSequence(-1 if run.range.reverse else 1))
            parts += range_operands(low, run.range, next(operands), next(operands))
    return r.Aggregate(r.AggArray(ty, tuple(runs)), tuple(parts))


def element(low: Lowering, base: p.Place, node: e.Index) -> p.Place:
    """`Index(base, i)`: the index into a local of the statement, then the bounds check. An
    index of a string is the `char` of the characters `i..i+1`, and its check goes to
    RE2020 as an array index does. An index that can call reads the array after it: the
    array is then in a view local first (`agg.settled`), and the bounds check reads the length
    through it, so the check of a view sees a change of the array by the index (#1408)."""
    held = base
    if deref_type(low.type_of(node.base)) != BuiltinType.STRING:
        settled = agg.settled(low, node.base, p.Copy(base), [node.index], read_at_the_end=True)
        held = settled.place if isinstance(settled, p.Copy) else base
    index = index_operand(low, node.index)
    if deref_type(low.type_of(node.base)) == BuiltinType.STRING:
        found = _char_range(low, base, index, _add(low, index, True, node.loc),
                            None if node.unchecked else ("RE2020", (index,)), node.loc)
        return p.Local(low.temporary(_decode(base, found), BuiltinType.CHAR, node.loc))
    if not node.unchecked:
        length = length_of(low, held, low.type_of(node.base), node.loc)
        at, size = int_of(index), int_of(length)
        if at is None or size is None or not 0 <= at < size:
            ok = _compare(low, "<", index, length, node.loc)
            _guard(low, ok, tm.Trap("RE2020", (index, length), node.loc), node.loc)
    return p.Index(base, index)


def view(low: Lowering, base: p.Place, node: e.Slice) -> p.Place:
    """A view local that a `Slice` writes, after the check of the range (RE2028,
    docs/design/slices.md 3.3). A string is a `_char_view`. An owning base that a bound can
    change goes into a view local first (`agg.settled`). A fixed array in a temporary is kept
    for the view (`kept_for_a_view`) after the bounds, which can read the old value of the view
    that a rebind writes."""
    span = node.loc
    ty = low.type_of(node.base)
    if low.owns(ty):
        base = _base_before_bounds(low, base, node)
    start = index_operand(low, node.start)
    written = None if node.end is None else index_operand(low, node.end)
    dots = p.Const(k.text("..=" if node.inclusive else ".."))
    end = written
    if written is not None and node.inclusive:
        end = _exclusive_end(low, base, ty, (start, dots, written), written, span)
    if deref_type(ty) == BuiltinType.STRING:
        bounds = (start, dots) if written is None else (start, dots, written)
        return _char_view(low, base, start, end, ("RE2028", bounds), span)
    length = length_of(low, base, ty, span)
    stop = length if end is None else end
    first, last, size = int_of(start), int_of(stop), int_of(length)
    if first is None or last is None or size is None or not 0 <= first <= last <= size:
        if end is None:
            ok = _compare(low, "<=", start, length, span)
        else:
            end_ok = _compare(low, "<=", end, length, span)
            start_ok = _compare(low, "<=", start, end, span)
            ok = _check_local(low, r.Binary("&", end_ok, start_ok), BOOL, span)
        shown = length if written is None else written
        _guard(low, ok, tm.Trap("RE2028", (start, dots, shown, length), span), span)
    if isinstance(deref_type(ty), ArrayType):
        base = views.kept_for_a_view(low, base, node.base.loc)
    return _view_local(low, base, start, stop, low.type_of(node), span)


def _base_before_bounds(low: Lowering, base: p.Place, node: e.Slice) -> p.Place:
    """The owning base of a slice, held in a region from before its bounds when a bound can
    call, so the check of a view sees a change of it by the bound. A fixed array is its
    storage, so the slice reads it through an address (`agg.addressed`); a copy would put the
    elements in the frame of the function (#1690). An array in a temporary of the statement,
    and any other base, go into a view local (`agg.settled`)."""
    bounds = [bound for bound in (node.start, node.end) if bound is not None]
    if (isinstance(deref_type(low.type_of(node.base)), ArrayType)
            and not views.ends_with_the_statement(low, base)):
        return (agg.addressed(low, node.base, base, BorrowMode.PEEK)
                if agg.any_calls(low, bounds) else base)
    settled = agg.settled(low, node.base, p.Copy(base), bounds)
    return settled.place if isinstance(settled, p.Copy) else base


def _exclusive_end(low: Lowering, base: p.Place, ty: Type, bounds: tuple[p.Operand, ...],
                   end: p.Operand, span: Span) -> p.Operand:
    """`end + 1` of an inclusive end. An end below 0 or at the `i64` maximum has no
    exclusive end, so it goes to RE2028 with `bounds` before the add."""
    value = int_of(end)
    if value is not None and 0 <= value < I64_MAX:
        return i64(value + 1)
    ok = _compare(low, "<", end, i64(I64_MAX), span)
    fail = _guard(low, ok, None, span)
    low.block, after = fail, low.block
    fail.terminator = tm.Trap("RE2028", (*bounds, _length_of_view(low, base, ty, span)), span)
    low.block = after
    return end if value is not None else _add(low, end, True, span)


def _length_of_view(low: Lowering, base: p.Place, ty: Type, span: Span) -> p.Operand:
    """The length that a failing block prints: a constant of a `T[N]`, else a `Len` in a
    local of the block, which counts the characters of a string."""
    held = deref_type(ty)
    if isinstance(held, ArrayType):
        return i64(held.size)
    return _check_local(low, r.Len(base, chars=held == BuiltinType.STRING), I64, span)


def _char_range(low: Lowering, base: p.Place, start: p.Operand, end: Optional[p.Operand],
                trap: Optional[tuple[str, tuple[p.Operand, ...]]], span: Span) -> p.Place:
    """ONE `CharRange` of the characters `start..end` into a local of the statement: the
    two byte offsets and the check. `trap` is the code and the first values of the trap;
    the failing block counts the characters for the length of the message, and gives the
    end too when `end` is None (the open slice ends at the count). With no `trap` there is
    no check."""
    found = p.Local(low.temporary(r.CharRange(base, start, end), r.CHAR_RANGE, span))
    if trap is not None:
        code, values = trap
        fail = _guard(low, _range_part(found, r.CHAR_RANGE_OK), None, span)
        low.block, after = fail, low.block
        length = _length_of_view(low, base, BuiltinType.STRING, span)
        ends = (length,) if end is None else ()
        fail.terminator = tm.Trap(code, (*values, *ends, length), span)
        low.block = after
    return found


def _range_part(found: p.Place, part: int) -> p.Operand:
    return p.Copy(p.Index(found, i64(part)))


def _decode(base: p.Place, found: p.Place) -> r.CharDecode:
    """The `char` at the byte offsets of the `CharRange` in `found`."""
    return r.CharDecode(base, _range_part(found, r.CHAR_RANGE_START),
                        _range_part(found, r.CHAR_RANGE_END))


def _char_view(low: Lowering, base: p.Place, start: p.Operand, end: Optional[p.Operand],
               trap: tuple[str, tuple[p.Operand, ...]], span: Span) -> p.Place:
    """The string view of the characters `start..end`: the `Slice` reads the byte offsets
    of the `CharRange`."""
    found = _char_range(low, base, start, end, trap, span)
    return _view_local(low, base, _range_part(found, r.CHAR_RANGE_START),
                       _range_part(found, r.CHAR_RANGE_END), BuiltinType.STRING, span)


def string_get(low: Lowering, node: e.Call, base: p.Place) -> Value:
    """`s.get(i)` of the string in `base`, the twin of `s[i]` that never traps: the check of
    the `CharRange` picks the path. The path in range writes `Some` of the decode, and the
    other path keeps `None`."""
    span, answer = node.loc, low.type_of(node)
    index = index_operand(low, node.args[0].value)
    found = _char_range(low, base, index, _add(low, index, True, span), None, span)
    result = p.Local(low.temporary(r.Aggregate(r.AggVariant(answer, "None"), ()), answer,
                                   span))
    outside = _guard(low, _range_part(found, r.CHAR_RANGE_OK), None, span)
    char = _check_local(low, _decode(base, found), BuiltinType.CHAR, span)
    low.write(result, r.Aggregate(r.AggVariant(answer, "Some"), (char,)), span)
    join = low.new_block()
    low.jump(tm.Goto(join.id, span))
    outside.terminator = tm.Goto(join.id, span)
    low.block = join
    return r.Use(p.Copy(result))


def lent(low: Lowering, value: e.ShirExpr) -> Optional[p.Operand]:
    """The whole-list view of a node that typecheck lent as a `T[]` (`is_list_lend`), or
    None for any other node. An argument and a receiver read the row here."""
    return lent_view(low, value) if low.typeck.is_list_lend(value.shir_id) else None


def used_type(low: Lowering, value: e.ShirExpr) -> Type:
    """The type of a node at its use: the `T[]` of a lent `List@(T)`, else its own type."""
    if low.typeck.is_list_lend(value.shir_id):
        return _lent_type(low, value)
    return low.type_of(value)


def lent_view(low: Lowering, value: e.ShirExpr) -> p.Operand:
    """The whole-list view `Slice(list, 0, len)` of a `List@(T)` that is lent as a `T[]`
    (`semantics/list_lend.py`). A list that is no place goes into a temporary of the
    statement, which drops it at the end of the statement. The view needs no check."""
    span = value.loc
    ty = low.type_of(value)
    viewed = _lent_type(low, value)
    if isinstance(value, (e.LocalRef, e.StorageRef, e.Field, e.Index)):
        base = agg.place_of(low, value)
    else:
        base = p.Local(low.temporary(low.value(value), ty, span))
    length = length_of(low, base, ty, span)
    return p.Copy(_view_local(low, base, i64(0), length, viewed, span))


def _lent_type(low: Lowering, value: e.ShirExpr) -> DynamicArrayType:
    """The `T[]` that the `List@(T)` of a lent node is viewed as."""
    ty = low.type_of(value)
    element = (parse_list_types(ty, TypeTables.of(low.tables))
               if isinstance(ty, StructType) else None)
    if element is None:
        er.raise_internal_error("CE0000", span=value.loc,
                                detail=f"a lend of {display_type(ty)}, which is no List")
    return DynamicArrayType(element)


def _view_local(low: Lowering, base: p.Place, start: p.Operand, end: p.Operand, ty: Type,
                span: Span) -> p.Place:
    """A view local of the type `ty` that `Slice(base, start, end)` writes, in a region over
    the owners of `base` (`lower_views.owners_of_items`)."""
    ident = low.new_local(ty, None, None, view=True)
    low.placement.temporary(ident, False)
    low.emit([st.StorageLive(ident, span)])
    owners = views.owners_of_items(low, base)
    low.emit(low.placement.begin_region(ident, owners, span))
    low.emit([st.Assign(p.Local(ident), r.Slice(base, start, end), span)])
    return p.Local(ident)


def length_of(low: Lowering, base: p.Place, ty: Type, span: Span) -> p.Operand:
    """The length as an `i64` (docs/adr/0001). The length of a `T[N]` is a constant; of a
    `T[]`, a `List@(T)` and a `string`, a `Len` into a local of the statement."""
    held = deref_type(ty)
    if isinstance(held, ArrayType):
        return i64(held.size)
    return p.Copy(p.Local(low.temporary(r.Len(base), I64, span)))


def _compare(low: Lowering, op: BinOp, left: p.Operand, right: p.Operand,
             span: Span) -> p.Operand:
    """`left op right` over the two `i64` values read as `u64`: a negative value is above
    every length."""
    return _check_local(low, r.Binary(op, _unsigned(low, left, span),
                                      _unsigned(low, right, span)), BOOL, span)


def _unsigned(low: Lowering, operand: p.Operand, span: Span) -> p.Operand:
    value = int_of(operand)
    if value is not None:
        return p.Const(k.Int(value % (1 << 64), U64))
    return _check_local(low, r.Cast(operand, U64), U64, span)


def _check_local(low: Lowering, value: r.Rvalue, ty: Type, span: Span) -> p.Operand:
    """A local of a compare: its own block writes it and reads it, so it gets no storage
    marker (ir.md 8.9)."""
    ident = low.new_local(ty, None, None)
    low.emit([st.Assign(p.Local(ident), value, span)])
    return p.Copy(p.Local(ident))


def _guard(low: Lowering, ok: p.Operand, trap: Optional[tm.Trap], span: Span) -> Block:
    """`switchInt(ok, [(0, fail)], otherwise: next)`; the failing block ends in `trap`,
    which drops nothing, and lowering goes on in `next`. The blocks are made in the order
    fail, next. With no `trap` the caller ends the failing block, which this answers."""
    fail, next_ = low.new_block(), low.new_block()
    low.jump(tm.SwitchInt(ok, ((0, fail.id),), next_.id, span))
    if trap is not None:
        fail.terminator = trap
    low.block = next_
    return fail


def _add(low: Lowering, operand: p.Operand, one: bool, span: Span) -> p.Operand:
    """`operand`, plus one when `one`: a constant stays a constant."""
    value = int_of(operand)
    if not one:
        return operand
    if value is not None:
        return i64(value + 1)
    return p.Copy(p.Local(low.temporary(r.Binary("+", operand, i64(1)), I64, span)))
