"""SHIR to SLIR: the arms of a struct and a tuple, and the place of a field or an element (docs/design/ir.md 8.9).

A construction evaluates its fields in the written order (ruling R1), then builds ONE
`Aggregate` with the parts in the declaration order. A field is a `Field` projection of a
place, an element an `Index` projection and a slice a view (`lower_arrays.py`); a base that
is a constant is read in its read-only home (`Static`), and any other base that is no place
goes into a temporary of the statement first. A field write and an element
write store into the projection. A destructure gives one `Field` place for each target. Each arm
is a free function that takes the `Lowering` of `lower.py` first; the tables of `lower.py`
name them. This module reads `lower.py` for its types only. It and `lower_arrays.py` import
each other as modules, and each reads the other only inside a function, so the cycle is
safe at import time.

A construction moves each owning part. A write of an owning field or element drops the old
part between the new value and the store (`part_write`). A destructure of a value that owns
is the arm of `lower_takes.py`. A declaration cannot write a field of a reference type
(CE2415), and an instance over a borrow has one (`Box(peek x)`): its part is the operand of
the place, and the emitter stores the address of that place (ir.md 8.7).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Sequence, cast

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import dispatch
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.ids import LocalId as ShirLocalId
from sushi_lang.semantics.shir.nodes import ShirNode
from sushi_lang.semantics.slir import lower_arrays as arrays
from sushi_lang.semantics.slir import lower_globals as globals_
from sushi_lang.semantics.slir import lower_rebind as rebinds
from sushi_lang.semantics.slir import lower_views as views
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.function import STAGE
from sushi_lang.semantics.slir.lower_values import ShortCircuit, Value, ViewValue
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.typesys import BorrowMode, Type

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.lower import Lowering


def struct_init(low: Lowering, node: e.StructInit) -> Value:
    """`Aggregate(Struct)` of the instance type, the fields in the written order."""
    ty = _instance(low, node)
    values = [arg.value for arg in node.fields]
    return r.Aggregate(r.AggStruct(ty), in_written_order(low, values, node.written_order))


def tuple_init(low: Lowering, node: e.TupleInit) -> Value:
    """`Aggregate(Tuple)` of the instance type, the parts in the written order."""
    ty = _instance(low, node)
    return r.Aggregate(r.AggTuple(ty), in_written_order(low, node.parts,
                                                         range(len(node.parts))))


def _instance(low: Lowering, node: e.StructInit | e.TupleInit) -> Type:
    ty = low.typeck.instance_of(node.shir_id)
    if ty is None:
        er.raise_internal_error("CE0000", span=node.loc,
                                detail=f"a {type(node).__name__} with no type reached SLIR")
    return ty


def in_written_order(low: Lowering, values: Sequence[e.ShirExpr],
                      order: Sequence[int]) -> tuple[p.Operand, ...]:
    """The operand of each value, evaluated in `order`, in the declaration order (`settled`)."""
    operands: dict[int, p.Operand] = {}
    for at, index in enumerate(order):
        value = values[index]
        operands[index] = settled(low, value, low.operand(value),
                                  [values[later] for later in order[at + 1:]])
    return tuple(operands[index] for index in range(len(values)))


def settled(low: Lowering, value: e.ShirExpr, operand: p.Operand,
            later: Sequence[e.ShirExpr], *, read_at_the_end: bool = False,
            through_a_view: bool = False) -> p.Operand:
    """`operand`, or its copy in a temporary when it reads a place of a plain value (a `var`
    that it reads where it is included) and a later value of the statement can call a
    function: the call can change the place through a `poke`, or move its root, before the
    reader of the operand runs. A place of an owning value goes into a view local, in a
    region over the owners of the place: a temporary would drop a copy that it does not own,
    and the region lets the check of a view see a later change of the place (CE2412). A
    place of a local or a `var` that its reader reads at the end of the statement
    (`read_at_the_end`: a hole of an interpolation, which reads each hole when it joins
    them) goes into a view local also when it is plain (#1408). With `through_a_view` (the
    value receiver of a built-in method), so does a place read through a view local (the
    answer of a call with a `peek` return); any other plain part of an answer of a call is a
    copy."""
    if (isinstance(operand, p.Copy)
            and (isinstance(value, (e.LocalRef, e.Field, e.Index))
                 or isinstance(operand.place, p.Global))
            and any_calls(low, later)):
        root = p.root_of(operand.place)
        named = isinstance(walk_place(value, Step.MEMBER | Step.INDEX).node,
                           (e.LocalRef, e.StorageRef)) or (
            through_a_view and isinstance(root, p.Local) and low.locals[root.id.index].view)
        if (read_at_the_end and named) or low.owns(low.type_of(value)):
            return _viewed(low, value, operand)
        return _copied(low, value, operand)
    return operand


def held_receiver(low: Lowering, value: e.ShirExpr, operand: p.Operand, convention: Convention,
                  later: Sequence[e.ShirExpr], *, built_in: bool) -> p.Operand:
    """The receiver `operand` of a call, which the call reads or writes where it is, after
    each later argument ran (#1406, #1408). When a later argument can call a function, the
    receiver is in a region from its position on, so the check of a view sees a change of its
    owner by the argument (CE2412): a built-in method reads a value receiver at the end
    (`settled`), and a receiver by address is an address local of the statement. A bare local
    or `var` that the call writes keeps its address, and an address local is a region already.
    A receiver in a temporary of the statement is read there: no argument can name the
    temporary, and a view in one has its region (`ends_with_the_statement`)."""
    if not isinstance(operand, p.Copy) or not any_calls(low, later):
        return operand
    if not convention.by_address:
        return settled(low, value, operand, later, read_at_the_end=built_in,
                       through_a_view=built_in)
    root = p.root_of(operand.place)
    if isinstance(root, p.Local) and low.placement.is_address(root.id):
        return operand
    if views.ends_with_the_statement(low, operand.place):
        return operand
    if convention is Convention.INOUT and isinstance(value, (e.LocalRef, e.StorageRef)):
        return operand
    return p.Copy(addressed(low, value, operand.place,
                            BorrowMode.POKE if convention is Convention.INOUT
                            else BorrowMode.PEEK))


def addressed(low: Lowering, value: e.ShirExpr, place: p.Place, mode: BorrowMode) -> p.Place:
    """An address local of the statement over `place`, the place of `value`, which is in no
    temporary of the statement (`views.ends_with_the_statement`): a reader after a
    later call reads the storage where it is, and the region lets the check of a view see a
    change of its owner by that call (CE2412)."""
    ident = low.new_local(low.type_of(value), None, None, False)
    low.placement.temporary_address(ident)
    owners = list(dict.fromkeys((place, *views.owners_of(low, place))))
    low.emit([st.StorageLive(ident, value.loc),
              *low.placement.begin_region(ident, owners, value.loc, mode),
              st.Assign(p.Local(ident), r.Ref(place, mode), value.loc)])
    return p.Local(ident)


def read_beside_a_writer(low: Lowering, value: e.ShirExpr, operand: p.Operand) -> p.Operand:
    """`operand`, or a view local over it when it reads a place of an owning value where it
    is, and another operand of its call is `Inout`: the callee reads the argument while it
    writes that place, and the region lets the check of a view see a write that frees the
    storage of the argument (CE2412)."""
    if (isinstance(operand, p.Copy)
            and (isinstance(value, (e.LocalRef, e.Field, e.Index))
                 or isinstance(operand.place, p.Global))
            and low.owns(low.type_of(value))):
        return _viewed(low, value, operand)
    return operand


def read_by_a_changing_call(low: Lowering, value: e.ShirExpr, operand: p.Operand,
                            symbols: frozenset[str]) -> p.Operand:
    """`operand`, or a view local over it when it reads an owning part of a `var` that the
    body of its call changes (`symbols`): the callee reads the argument while it changes
    the `var`, and the region lets the check of a view see that (CE2412)."""
    if (isinstance(operand, p.Copy) and symbols
            and isinstance(root := p.root_of(operand.place), p.Global)
            and root.symbol in symbols and low.owns(low.type_of(value))):
        return _viewed(low, value, operand)
    return operand


def read_out_of_view(low: Lowering, value: e.ShirExpr, operand: p.Operand) -> p.Operand:
    """`operand`, or its copy in a temporary when it reads a plain part of a view: the call
    that takes it can change the owner of the view, and the copy is no view, so the check of a
    view (`borrowck/`) finds no read of the view in that call."""
    root = p.root_of(operand.place) if isinstance(operand, p.Copy) else None
    if (isinstance(root, p.Local) and low.locals[root.id.index].view
            and not low.owns(low.type_of(value))):
        return _copied(low, value, operand)
    return operand


def _viewed(low: Lowering, value: e.ShirExpr, operand: p.Copy) -> p.Operand:
    owners = tuple(views.owners_of(low, operand.place))
    return p.Copy(p.Local(low.temporary(ViewValue(r.Use(operand), owners),
                                        low.type_of(value), value.loc)))


def _copied(low: Lowering, value: e.ShirExpr, operand: p.Operand) -> p.Operand:
    return p.Copy(p.Local(low.temporary(r.Use(operand), low.type_of(value), value.loc)))


def any_calls(low: Lowering, values: Sequence[e.ShirExpr]) -> bool:
    """Whether a value of `values` can call a function (`_calls`)."""
    return any(_calls(low, each) for each in values)


def _calls(low: Lowering, expr: e.ShirExpr) -> bool:
    """Whether a value can call a function, which can change a place through a `poke`. A
    literal, a name of a constant, a place, an element read, an operator and a construction
    over such values call none. The answer of each node is kept (`Lowering.calls`), so a
    deep nest of operators is read one time."""
    known = low.calls.get(expr.shir_id)
    if known is None:
        known = low.calls[expr.shir_id] = _reads_a_call(low, expr)
    return known


def _reads_a_call(low: Lowering, expr: e.ShirExpr) -> bool:
    if isinstance(expr, (e.Lit, e.ConstRef, e.LocalRef, e.StorageRef)):
        return False
    if isinstance(expr, e.Field):
        return _calls(low, cast(e.ShirExpr, walk_place(expr, Step.MEMBER).node))
    if isinstance(expr, e.Index):
        return _calls(low, expr.base) or _calls(low, expr.index)
    if isinstance(expr, (e.Unary, e.Cast)):
        return _calls(low, expr.operand)
    if isinstance(expr, e.Binary):
        return _calls(low, expr.lhs) or _calls(low, expr.rhs)
    if isinstance(expr, e.TupleInit):
        return any(_calls(low, part) for part in expr.parts)
    if isinstance(expr, (e.StructInit, e.EnumInit)):
        args = expr.fields if isinstance(expr, e.StructInit) else expr.payload
        return any(_calls(low, arg.value) for arg in args)
    return True


def place_of(low: Lowering,
             expr: e.LocalRef | e.StorageRef | e.Field | e.Index | e.Slice) -> p.Place:
    """The place of a local, a `var`, a field, an element or a slice: one projection for
    each step of the walk to its root, from the root out. A part of a constant is read in
    its home (`Lowering.constant_place`). Any other root that is no place goes into
    a temporary of the statement, which drops it at its end, after its part is read; the
    root that a view of a `let` keeps goes into a hidden owner local (`lower_views.py`). The
    payload of a `??` that reads its wrapper is read where it is, and goes into a view local when
    a bound can call: a bound that writes the wrapper is then a change under a view (CE2412)."""
    walked = walk_place(expr, Step.MEMBER | Step.INDEX)
    root: object = walked.node
    steps = [cast(e.Field | e.Index | e.Slice, step) for step in reversed(walked.path)]
    place: p.Place
    if isinstance(root, e.LocalRef):
        place = low.local_place(root.local, root.loc)
    elif isinstance(root, e.StorageRef):
        place = globals_.global_place(low, root)
    elif isinstance(root, e.ConstRef) and steps:
        place = low.constant_place(root, held=root.shir_id == low.holder)
    elif isinstance(root, ShirNode) and steps:
        base = cast(e.ShirExpr, root)
        if any(isinstance(step, e.Slice) for step in steps):
            low.viewed.add(base.shir_id)
        value = low.new_value(base)
        payload = None if any_calls(low, _bounds(steps)) else (
            views.payload_read_in_place(base, value))
        place = payload or p.Local(low.temporary(
            value, low.type_of(base), base.loc, held=base.shir_id == low.holder))
    else:
        er.raise_internal_error("CE0000", span=expr.loc, detail="a field of no value")
    return project(low, place, steps)


def _bounds(steps: Sequence[e.Field | e.Index | e.Slice]) -> list[e.ShirExpr]:
    """The values that the steps of a place evaluate: each index, and each bound of a slice."""
    return [value for step in steps if not isinstance(step, e.Field)
            for value in ((step.index,) if isinstance(step, e.Index) else (step.start, step.end))
            if value is not None]


def project(low: Lowering, place: p.Place,
            steps: Sequence[e.Field | e.Index | e.Slice]) -> p.Place:
    """The place of the field, element and slice `steps` off `place`, from the root out."""
    for step in steps:
        if isinstance(step, e.Index):
            place = arrays.element(low, place, step)
        elif isinstance(step, e.Slice):
            place = arrays.view(low, place, step)
        else:
            place = p.Field(place, _field_index(low, step))
    return place


def _field_index(low: Lowering, member: e.Field) -> int:
    index = low.typeck.field_index_of(member.shir_id)
    if index is None:
        er.raise_internal_error("CE0000", span=member.loc,
                                detail="a field with no index reached SLIR")
    return index


def field(low: Lowering, node: e.Field) -> Value:
    """A value that its statement stores at once, so a place in a `var` is read where it
    is."""
    return r.Use(low.operand(node, in_place=True))


def field_write(low: Lowering, stmt: s.Assign, target: e.Field | e.Index) -> None:
    """`p.x := v` and `a[i] := v`: the new value first, then the store into the projection.
    `and` and `or` go into a temporary first, because the right operand reads the place
    again. When the place holds an index, a value that is no constant goes into a
    temporary first too: the index and its check come after the whole value. So does a
    value of a place whose root a view lends (`is_lent`). A write of an owning field or
    element drops the old value (`part_write`)."""
    if low.owns(low.type_of(target)):
        part_write(low, stmt, target)
        return
    value = low.value(stmt.value)
    indexed = any(isinstance(step, (e.Index, e.Slice))
                  for step in walk_place(target, Step.MEMBER | Step.INDEX).path)
    place = None if indexed else place_of(low, target)
    first = indexed or (place is not None and low.placement.is_lent(place))
    if isinstance(value, ShortCircuit) or (first and not (
            isinstance(value, r.Use) and isinstance(value.operand, p.Const))):
        value = r.Use(p.Copy(p.Local(low.temporary(value, low.type_of(stmt.value),
                                                   stmt.value.loc))))
    low.write(place_of(low, target) if place is None else place, value, stmt.loc)


def part_write(low: Lowering, stmt: s.Assign, target: e.Field | e.Index) -> None:
    """`p.x := v` and `a[i] := v` of an owning part (ir.md 8.10, rule 6): the new value
    first, in a temporary unless it is a constant, then each index and its check, then the
    `Drop` of the old part, which always holds a value, then the store."""
    value = low.value(stmt.value)
    if not (isinstance(value, r.Use) and isinstance(value.operand, p.Const)):
        value = r.Use(p.Move(p.Local(low.temporary(value, low.type_of(stmt.value),
                                                   stmt.value.loc))))
    place = place_of(low, target)
    if not isinstance(place, (p.Field, p.Index)):
        er.raise_internal_error("CE0000", span=stmt.loc, detail="a part write of no part")
    rebinds.store_over(low, place, lambda: low.write(place, value, stmt.loc), stmt.loc)


def destructure(low: Lowering, stmt: s.Destructure) -> None:
    """One `Field` place for each target (ir.md 8.9). A `let` form reads a place of the
    value where it is; any other value, and the value of a rebind form, goes into a
    temporary of the statement first. Then each target from left to right: a binder is a
    new local of the block, and a place is rebound."""
    ty = low.type_of(stmt.value)
    if low.owns(ty):
        from sushi_lang.semantics.slir import lower_takes as takes
        takes.destructure(low, stmt)
        return
    if isinstance(stmt.value, (e.LocalRef, e.Field)) and not _rebinds(stmt.targets):
        operand = low.operand(stmt.value)
        if isinstance(operand, p.Const):
            er.raise_internal_error("CE0000", span=stmt.loc, detail="a place is a constant")
        source = operand.place
    else:
        source = p.Local(low.temporary(low.value(stmt.value), ty, stmt.value.loc))
    _bind(low, stmt.targets, source, stmt.loc)


def _rebinds(targets: Sequence[s.DestructureTarget]) -> bool:
    return any(isinstance(target, s.Place)
               or (isinstance(target, s.Nested) and _rebinds(target.targets))
               for target in targets)


def _bind(low: Lowering, targets: Sequence[s.DestructureTarget], source: p.Place,
          span: Span) -> None:
    for index, target in enumerate(targets):
        element = r.Use(p.Copy(p.Field(source, index)))
        if isinstance(target, s.Nested):
            _bind(low, target.targets, p.Field(source, index), span)
        elif isinstance(target, s.Place):
            if not isinstance(target.target, (e.LocalRef, e.StorageRef, e.Field, e.Index)):
                dispatch.unhandled(STAGE, target.target)
            low.write(place_of(low, target.target), element, span)
        elif isinstance(target, ShirLocalId):
            ident, ty = low.bind(target, span)
            if low.owns(ty):
                er.raise_internal_error("CE0000", span=span,
                                        detail="a binder that owns reached SLIR")
            low.placement.declare(ident, False)
            low.emit([st.StorageLive(ident, span)])
            low.write(p.Local(ident), element, span)
