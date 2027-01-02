"""SHIR to SLIR: the view locals and their borrow regions (docs/design/ir.md 8.2, 8.6, 8.9).

A borrowed view is a shallow `Copy` of a value that an owner keeps, in a VIEW local: it
never drops, never moves and is never an `Owned` argument. A `let` with a `REJECT` row at
its value makes a view local, with one `BeginBorrow` over the places of its `Loan` rows at
the write. No statement ends a region: the check of a view (`borrowck/`) reads the end from
the liveness of the view local. A rebind of the local with a `REJECT` row writes it again,
with a region of its own over the owners of the new value (`rebind_view`). A bare binder of
an owning payload has a region over the owners of the place that it reads (`owners_of`). A
view that goes into a temporary (the answer of a get-out or of a call with a `peek` return,
the payload of a `??` over a borrowed wrapper) has a region over the field place of each
place that it reads (`owners_of`). Each arm is a free function that takes the
`Lowering` of `lower.py` first. This module reads `lower.py` for its types only.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Optional, Sequence, TypeAlias, cast

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.borrowed_return import (
    RECEIVER_POSITION, answered_item, call_sources, points_into)
from sushi_lang.semantics.method_effects import (
    OWN_FAMILY, address_row, answers_view, receiver_convention)
from sushi_lang.semantics.ownership import Ownership
from sushi_lang.semantics.passes.borrow.state import ANY_SLOT
from sushi_lang.semantics.places import Step, Walked, is_place_call, walk_place
from sushi_lang.semantics.shir import dispatch
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import Builtin, BuiltinMethod
from sushi_lang.semantics.shir.ids import LocalId as ShirLocalId
from sushi_lang.semantics.shir.ids import ShirId
from sushi_lang.semantics.shir.ownership import VarRow
from sushi_lang.semantics.shir.nodes import ShirNode
from sushi_lang.semantics.slir import lower_aggregate as agg
from sushi_lang.semantics.slir import lower_calls as calls
from sushi_lang.semantics.slir import lower_globals as globals_
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.slir.place_types import is_inline, type_of_place
from sushi_lang.semantics.slir.function import STAGE
from sushi_lang.semantics.slir.lower_values import CallValue, Value, ViewValue
from sushi_lang.semantics.typesys import (
    ArrayType, DynamicArrayType, EnumType, PointerType, ReferenceType, StructType, Type)

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.lower import Lowering


def let_view(low: Lowering, stmt: s.Assign, target: e.LocalRef) -> None:
    """`let T v = <borrowed value>`: a view local, written in its region (ir.md 8.9). A view
    whose owner is a temporary keeps it: the temporary is a hidden owner local of the block,
    and the region is over it. A view of a constant has no owner and no region: a constant
    never changes. The answer of a call with a `peek` return is in a region over the owners
    of its loan rows; a source that is a literal has none. A `Take` here is no field take: it is its place."""
    value = stmt.value.place if isinstance(stmt.value, e.Take) else stmt.value
    loans = low.answers.ownership.loans_of_view(target.local)
    if loans is None:
        er.raise_internal_error("CE0000", span=stmt.loc,
                                detail="a borrowed let with no loan row reached SLIR")
    root = _root_of_view(low, value)
    constant = isinstance(root, (e.ConstRef, e.Lit))
    borrowed = isinstance(root, e.Call) and low.typeck.sources_of(root.shir_id) is not None
    if not loans and not constant and not borrowed:
        low.holder = held_root(low, value)
    try:
        written, held = _view_of(low, value)
    finally:
        low.holder = None
    owners = (loan_places(low, target.local, stmt.loc) if loans
              else [] if constant or borrowed else list(held))
    ident, _ = low.bind(target.local, stmt.loc, view=True)
    low.placement.declare(ident, False)
    low.emit([st.StorageLive(ident, stmt.loc)])
    if changes_a_source(written):
        low.write(p.Local(ident), written, stmt.loc)
        low.emit(low.placement.begin_region(ident, owners, stmt.loc))
        return
    low.emit(low.placement.begin_region(ident, owners, stmt.loc))
    low.write(p.Local(ident), written, stmt.loc)


def rebind_view(low: Lowering, stmt: s.Assign, target: e.LocalRef) -> None:
    """`v := <view>` of a view local, to a view of a part of its owners (docs/design/slices.md,
    S9): a write of the local in the region that its `let` began. The old value owns
    nothing, so nothing drops. The new value has a region of its own, over the owners of
    the places that it reads: the old region is over the old value. The answer of a call
    comes with its owners, and a view local there holds what the answer points into."""
    ident = low.local_of(target.local, target.loc)
    outer, low.rebound = low.rebound, ident
    try:
        written, held = _view_of(low, stmt.value)
    finally:
        low.rebound = outer
    answered = isinstance(stmt.value, (e.Call, e.Try))
    owners = list(dict.fromkeys(owner for place in held for owner in (
        (place,) if answered else owners_of(low, place))))
    low.write(p.Local(ident), written, stmt.loc)
    low.emit(low.placement.begin_region(ident, owners, stmt.loc))


def _view_of(low: Lowering, value: e.ShirExpr) -> tuple[r.Use | CallValue, tuple[p.Place, ...]]:
    """The value that a view local takes, and the places that it reads."""
    if isinstance(value, (e.LocalRef, e.Field, e.Index, e.Slice)):
        read = p.Copy(agg.place_of(low, value))
        return r.Use(read), (p.root_of(read.place),)
    if isinstance(value, (e.Call, e.Try)):
        lowered = low.value(value)
        if not isinstance(lowered, ViewValue):
            er.raise_internal_error("CE0000", span=value.loc,
                                    detail="a borrowed let of a value that is no view")
        return lowered.value, lowered.owners
    dispatch.unhandled(STAGE, value, state="borrowed")


def changes_a_source(written: object) -> bool:
    """Whether the value is a call that changes a source, as a `poke self` call with a `peek`
    return and `it.next()` do: the region of its view then starts after the write of its
    answer."""
    return isinstance(written, CallValue) and any(
        convention is Convention.INOUT for _, convention in written.args)


def views_local(low: Lowering, value: e.ShirExpr, local: ShirLocalId) -> bool:
    """Whether `value` is a view of the local `local` in a region of its own: no name of
    the local, and its root, through each view call, each `??`, each place step and the
    sources of each call with a `peek` return, is the local (a slice, `s.trim()`,
    `s.split_once(":")??.1`, the answer of a call with a `peek` return over `s`)."""
    return not isinstance(value, e.LocalRef) and _root_is(low, value, local)


def _root_is(low: Lowering, value: e.ShirExpr, local: ShirLocalId) -> bool:
    """Whether the root of `value` is the local `local`, or a call with a `peek` return with
    a source whose root is."""
    root = _root_of_view(low, value)
    if isinstance(root, e.Call) and low.typeck.sources_of(root.shir_id) is not None:
        return any(_root_is(low, source, local)
                   for _, source in call_sources(low.typeck, root))
    return isinstance(root, e.LocalRef) and root.local == local


def held_root(low: Lowering, value: e.ShirExpr) -> ShirId:
    """The node whose value a view of a `let` reads when no local owns it: the root of its
    place, through each `??`, the receiver of each get-out and the receiver of each
    read-through `or_err` (a `reject` row at its receiver)."""
    node = _root_of_view(low, value)
    if not isinstance(node, ShirNode) or isinstance(node, (e.LocalRef, e.StorageRef)):
        er.raise_internal_error("CE0000", span=value.loc,
                                detail="a borrowed let of a temporary with no root")
    return _taker_of(low, value, node).shir_id


def temporary_root(low: Lowering, value: e.ShirExpr) -> Optional[ShirId]:
    """The root of the view `value` when it is a temporary (`held_root`), or None when a
    local or a `var` keeps it."""
    node = _root_of_view(low, value)
    if not isinstance(node, ShirNode) or isinstance(node, (e.LocalRef, e.StorageRef)):
        return None
    return _taker_of(low, value, node).shir_id


def _taker_of(low: Lowering, value: e.ShirExpr, root: ShirNode) -> ShirNode:
    """The node that holds the storage that a view of `root` reads: the `??` over `root`
    when `root` is the answer of a call and the `??` takes it (its payload moves into a
    temporary of its own, as `r??` of an owned local does), else `root`."""
    if not isinstance(root, e.Call) or low.typeck.sources_of(root.shir_id) is not None:
        return root
    for step in _view_walk(low, value).path:
        if isinstance(step, e.Try) and step.inner is root:
            return step
    return root


def _root_of_view(low: Lowering, value: e.ShirExpr) -> object:
    """The end of the owner walk of the borrow pass (`passes/borrow/loans.read_walk`) over
    `value`: a name, a call with a `peek` return, or a temporary."""
    walked = _view_walk(low, value)
    for step in walked.path:
        if isinstance(step, e.Try) and spends_a_local(low, step):
            return step
    return walked.node


def _view_walk(low: Lowering, value: e.ShirExpr) -> Walked:
    """The owner walk of `_root_of_view`, with each node that it crosses."""
    def crosses(call: e.ShirExpr) -> bool:
        resolved = low.typeck.callee_of(call.shir_id)
        return (resolved is not None and isinstance(resolved.callee, Builtin)
                and low.typeck.sources_of(call.shir_id) is None and (
            answers_view(resolved.callee.method)
            or low.answers.ownership.ownership_of(resolved.callee.recv.shir_id)
            is Ownership.REJECT))

    return walk_place(value, Step.MEMBER | Step.INDEX | Step.TRY | Step.CALL,
                      crosses_call=crosses)


def spends_a_local(low: Lowering, node: e.Try) -> bool:
    """Does the `??` move the payload out of an owned local (a `MOVE` row at it,
    `passes/borrow/consume.spends_a_local`)? Its answer is a temporary, and the walk ends."""
    return (isinstance(node.inner, e.LocalRef)
            and low.answers.ownership.ownership_of(node.inner.shir_id) is Ownership.MOVE)


def _owner(low: Lowering, owner: ShirLocalId | str, span: Span) -> p.Place:
    """The place of an owner that a row of `borrow` names: a local, or the `Global` of a `var`."""
    if isinstance(owner, str):
        return globals_.owner_place(low, owner, span)
    return low.local_place(owner, span)


def binds_a_view(low: Lowering, local: ShirLocalId) -> bool:
    """Whether a bare binder of a pattern binds a payload that owns: a view local."""
    ty = low.typeck.local_type(local)
    return ty is not None and low.owns(ty)


def bind_view(low: Lowering, local: ShirLocalId, value: r.Rvalue, span: Span,
              idents: dict[ShirLocalId, LocalId]) -> list[st.SlirStatement]:
    """A bare binder of an owning payload (ir.md 8.9): a view local of the arm, written with
    the `Copy` of its payload place, in a region over the owners of that place. A scrutinee
    that is a view local owns nothing, so the region of the binder is over the owners of that
    local (`owners_of`). Each path of an arm with alternatives writes the one local of
    `idents`."""
    if (low.answers.ownership.loans_of_view(local) is None
            or not (isinstance(value, r.Use) and isinstance(value.operand, p.Copy))):
        er.raise_internal_error("CE0000", span=span,
                                detail="a binder of an owning payload with no loan row "
                                       "reached SLIR")
    ident = idents.get(local)
    if ident is None:
        ident = idents[local] = low.bind(local, span, view=True)[0]
        low.placement.declare(ident, False)
    place = value.operand.place
    walked = _address_owner(low, place)
    owners = (list(walked) if walked else owners_of(low, place)
              if is_view_local(low, place) else [place])
    return [st.StorageLive(ident, span), *low.placement.begin_region(ident, owners, span),
            st.Assign(p.Local(ident), value, span)]


def is_view_local(low: Lowering, place: p.Place) -> bool:
    root = p.root_of(place)
    return isinstance(root, p.Local) and low.locals[root.id.index].view


def _is_walked_item(low: Lowering, place: p.Place) -> bool:
    """Whether `place` is in the hidden view local that a `foreach` with a pattern binds."""
    root = p.root_of(place)
    return (isinstance(root, p.Local) and root.id in low.shir_of
            and low.locals[root.id.index].view and low.locals[root.id.index].name is None)


def bind_part_view(low: Lowering, local: ShirLocalId, read: p.Copy,
                   roots: tuple[p.Place, ...], span: Span) -> None:
    """A binder of an owning part of a borrowed value (ir.md 8.9): a view local of the
    block, written with the `Copy` of its part place, in a region over the owners of its
    loan rows, or over the `roots` that the value reads when no local owns the value. The
    item of a walk is a view local with no source name: its loan rows name the view that the
    loop walks, but the item is in the storage of the owners of its own region (`owners_of`)."""
    loans = low.answers.ownership.loans_of_view(local)
    if loans is None:
        er.raise_internal_error("CE0000", span=span,
                                detail="a view binder of a destructure with no loan row "
                                       "reached SLIR")
    owners = (list(roots) if not loans else owners_of(low, read.place)
              if _is_walked_item(low, read.place) else loan_places(low, local, span))
    ident, _ = low.bind(local, span, view=True)
    low.placement.declare(ident, False)
    low.emit([st.StorageLive(ident, span)])
    low.emit(low.placement.begin_region(ident, owners, span))
    low.emit([st.Assign(p.Local(ident), r.Use(read), span)])


def bind_address(low: Lowering, local: ShirLocalId, value: r.Ref, span: Span,
                 idents: dict[ShirLocalId, LocalId]) -> list[st.SlirStatement]:
    """A `peek` or `poke` binder of a pattern (ir.md 8.2): an address local of the arm,
    written with the `Ref` of its payload place, in a region over the root of that place
    and its extra owners (`_reference_owners`), with the mode of the `Ref`. Each path of an
    arm with alternatives writes the one local of `idents`."""
    if low.answers.ownership.loans_of_view(local) is None:
        er.raise_internal_error("CE0000", span=span,
                                detail="a reference binder with no loan row reached SLIR")
    ident = idents.get(local)
    if ident is None:
        ident, ty = low.bind(local, span)
        idents[local] = ident
        low.placement.address(ident, low.owns(ty))
    owners = _reference_owners(low, local, (*_address_owner(low, value.place), value.place),
                               span, rows=False)
    return [st.StorageLive(ident, span),
            *low.placement.begin_region(ident, owners, span, value.mode),
            st.Assign(p.Local(ident), value, span)]


def let_reference(low: Lowering, stmt: s.Assign, target: e.LocalRef) -> None:
    """`let peek T x = <place>` / `let poke T x = <place>` (ir.md 8.9): an address local of
    the block, written with the `Ref` of its place, in a region over the root of the place,
    the container that keeps the place when the root is an address (`address_local`), and
    the owners of the loan rows, with the mode of the `Ref`."""
    borrow = stmt.value
    if not isinstance(borrow, e.Borrow) or low.answers.ownership.loans_of_view(
            target.local) is None:
        er.raise_internal_error("CE0000", span=stmt.loc,
                                detail="a reference let with no loan row reached SLIR")
    place = reference_place(low, borrow.place)
    ident, ty = low.bind(target.local, stmt.loc)
    low.placement.address(ident, low.owns(ty))
    low.emit([st.StorageLive(ident, stmt.loc)])
    low.emit(low.placement.begin_region(
        ident, _reference_owners(low, target.local, (*_address_owner(low, place), place),
                                 stmt.loc),
        stmt.loc, borrow.mode))
    low.emit([st.Assign(p.Local(ident), r.Ref(place, borrow.mode), stmt.loc)])


def _address_owner(low: Lowering, place: p.Place) -> tuple[p.Place, ...]:
    """The container that keeps `place` when its root is an address that a call answered, or
    the answer of a step of a map walk."""
    root = p.root_of(place)
    if isinstance(root, p.Local) and root.id in low.walk_owners:
        return (low.walk_owners[root.id],)
    return ()


def _reference_owners(low: Lowering, local: ShirLocalId, roots: tuple[p.Place, ...],
                      span: Span, *, rows: bool = True) -> list[p.Place]:
    """The places that the region of a reference is over: its place (`roots`, with the
    container of a slot that a call answers the address of), and its loans (`loan_places`).
    Each path of an arm with alternatives has its own root and the same extra owners (the
    owners of a `let`-borrow root); the loan rows of a binder are the same on each path, so a
    binder (`rows` False) takes its root, and only the loans of its extra owners."""
    extra = None if rows else low.answers.ownership.extra_owners_of(local)
    return list(dict.fromkeys((*roots, *loan_places(low, local, span, extra))))


def loan_places(low: Lowering, local: ShirLocalId, span: Span,
                owners: Optional[tuple[ShirLocalId | str, ...]] = None) -> list[p.Place]:
    """The SLIR place of each loan of the view `local` (`OwnershipResults.loans_of_view`), or
    with `owners` of each loan of one of them: the owner, with each step of the loan that names
    a field of a struct or a slot of an enum variant, and a key of a map (`KEY_SLOT`). A step that names no such part (an
    element, a slot of a container) ends the place: the place is then all of its part. A view
    with no loan row has no place. A loan of a temporary has no place."""
    loans = low.answers.ownership.loans_of_view(local)
    if loans is None:
        return []
    return list(dict.fromkeys(_loan_place(low, loan.owner, loan.steps, span)
                              for loan in loans if isinstance(loan.owner, (ShirLocalId, str))
                              and (owners is None or loan.owner in owners)))


def var_change_places(low: Lowering, rows: Sequence[VarRow],
                      span: Span) -> tuple[tuple[p.Place, bool], ...]:
    """The place of each `var` changes row (`OwnershipResults.var_changes_of`), with whether
    the change frees there. A `var` that the body does not name has no view here: no row."""
    return tuple(dict.fromkeys((_loan_place(low, row.symbol, row.steps, span, elements=True), row.frees)
                               for row in rows if low.typeck.global_type(row.symbol) is not None))


def _loan_place(low: Lowering, owner: ShirLocalId | str, steps: tuple[str, ...],
                span: Span, *, elements: bool = False) -> p.Place:
    place = _owner(low, owner, span)
    ty: Optional[Type] = (place.ty if isinstance(place, p.Global)
                          else low.locals[place.id.index].ty if isinstance(place, p.Local)
                          else low.typeck.local_type(owner) if isinstance(owner, ShirLocalId)
                          else None)
    return place_of_steps(place, ty, steps, elements=elements)


def place_of_steps(place: p.Place, ty: Optional[Type], steps: tuple[str, ...], *,
                   elements: bool = False) -> p.Place:
    """The part of `place`, of type `ty`, that the steps of a loan or a `var` row name (the
    fields of the borrow pass). A step that names no field of a struct, no slot of an enum
    variant and no key of a map ends the place. With `elements`, the step of an element of an
    array is any slot of it, and does not end the place."""
    for step in steps:
        if step == "[key]":
            return p.Index(place, p.KEY_SLOT)
        if elements and step == ANY_SLOT and isinstance(ty, (ArrayType, DynamicArrayType)):
            place, ty = p.Index(place, p.ANY_SLOT), ty.base_type
            continue
        if ty is None or isinstance(ty, (ReferenceType, PointerType)):
            break
        if isinstance(ty, StructType):
            names = [name for name, _ in ty.fields]
            if step not in names:
                break
            at = names.index(step)
            place, ty = p.Field(place, at), ty.fields[at][1]
            continue
        variant, _, slot = step.rpartition(".")
        info = (next((each for each in ty.variants if each.name == variant), None)
                if isinstance(ty, EnumType) and slot.isdigit() else None)
        if info is None or int(slot) >= len(info.associated_types):
            break
        place = p.Field(p.Downcast(place, variant), int(slot))
        ty = info.associated_types[int(slot)]
    return place


def reference_place(low: Lowering, expr: e.ShirExpr, *, new_value: bool = False,
                    temporary: bool = False) -> p.Place:
    """The place that a reference points into: a local or a `var`, a field or an element of
    one, the pointee of an `Own` (`o.get()`, `Deref(Field(place, 0))`), the slot of a map
    (`m.get_or_insert(k, v)`, the `Deref` of the address that the call answers), or a part of
    a constant, read in its home (`Lowering.constant_place`, ir.md 8.9). With `new_value`,
    any other root goes into a temporary of the statement: the container of a direct walk. The
    answer of a call with a `peek` return is a view of its sources there, also when it owns
    nothing (`lower_calls.viewed_answer`). With `temporary`, a root that is a new value goes into
    a temporary of the statement, and a view stays one that the block can keep: the container of
    a lent iterator."""
    walked = walk_place(expr, Step.MEMBER | Step.INDEX | Step.CALL,
                        crosses_call=lambda call: _is_place_step(low, call))
    root = walked.node
    place: p.Place
    if isinstance(root, (e.LocalRef, e.StorageRef)):
        place = agg.place_of(low, root)
    elif isinstance(root, e.ConstRef):
        place = low.constant_place(root, held=True)
    elif new_value and isinstance(root, ShirNode):
        held = cast(e.ShirExpr, root)
        place = p.Local(low.temporary(
            calls.viewed_answer(low, held), low.type_of(held), held.loc))
    elif isinstance(root, e.Try) or (isinstance(root, ShirNode) and (
            temporary or low.typeck.sources_of(root.shir_id) is not None)):
        place = _place_of_answer(low, cast(e.ShirExpr, root), temporary)
    else:
        er.raise_internal_error("CE0000", span=expr.loc,
                                detail="a reference into no place reached SLIR")
    for step in reversed(walked.path):
        if isinstance(step, e.Call):
            place = _place_of_call(low, step, place)
        else:
            place = agg.project(low, place, [step])
    return place


def _place_of_answer(low: Lowering, node: e.ShirExpr, temporary: bool) -> p.Place:
    """The place of a view that `node` answers, kept for the block (`kept_for_a_view`). The
    payload of a `??` that reads a borrowed wrapper through (#1655) is a view of the wrapper
    where it is, and any other answer goes into a view local. With `temporary`, a new value goes
    into a temporary of the statement."""
    lowered = calls.viewed_answer(low, node)
    if not isinstance(lowered, ViewValue):
        if temporary:
            return p.Local(low.temporary(lowered, low.type_of(node), node.loc))
        er.raise_internal_error("CE0000", span=node.loc,
                                detail="a reference into no place reached SLIR")
    place = payload_read_in_place(node, lowered) or p.Local(
        low.temporary(lowered, low.type_of(node), node.loc))
    return kept_for_a_view(low, place, node.loc)


def payload_read_in_place(node: e.ShirExpr, lowered: Value) -> Optional[p.Place]:
    """The place of the payload in its wrapper, when `node` is a `??` that reads the wrapper
    where it is. None for any other value."""
    if (isinstance(node, e.Try) and isinstance(lowered, ViewValue)
            and isinstance(lowered.value, r.Use) and isinstance(lowered.value.operand, p.Copy)):
        return lowered.value.operand.place
    return None


def _is_place_step(low: Lowering, call: e.Call) -> bool:
    """Whether `call` is a call of `PLACE_CALLS` of a built-in container: a method of a user
    type with the same name answers a new value."""
    resolved = low.typeck.callee_of(call.shir_id)
    return (is_place_call(call) and resolved is not None
            and isinstance(resolved.callee, Builtin))


def _place_of_call(low: Lowering, call: e.Call, owner: p.Place) -> p.Place:
    """The place that a call of `PLACE_CALLS` on `owner` reads: the cell of an `Own`, or the
    `Deref` of the address that the call answers."""
    resolved = low.typeck.callee_of(call.shir_id)
    if resolved is None or not isinstance(resolved.callee, Builtin):
        er.raise_internal_error("CE0000", span=call.loc,
                                detail="a place call with no built-in callee reached SLIR")
    method = resolved.callee.method
    if method.family == OWN_FAMILY:
        return p.Deref(p.Field(owner, 0))
    return p.Deref(p.Local(address_local(low, PointerType(low.type_of(call)), method,
                                         calls.arguments(low, call, resolved), owner,
                                         call.loc)))


def address_local(low: Lowering, answer: Type, method: BuiltinMethod,
                  args: tuple[tuple[p.Operand, Convention], ...], owner: p.Place,
                  span: Span, *, temporary: bool = False) -> LocalId:
    """A hidden local of the type `answer` with the address of the slot of `owner` that
    `method` reads: the answer of its `address_of` row (ir.md 8.6). It lives as long as the
    block, because the region of a reference `let` is open after the statement. With
    `temporary` it is a temporary of the statement: the arms of a `match` hold each region
    of a binder. A region of a reference into the slot is over the container
    (`walk_owners`)."""
    row = address_row(method)
    local = low.new_local(answer, None, None)
    (low.placement.temporary if temporary else low.placement.declare)(local, False)
    low.emit([st.StorageLive(local, span)])
    low.write(p.Local(local), CallValue(
        st.Builtin(row, ()), ((p.Copy(owner), receiver_convention(row)), *args)), span)
    low.walk_owners[local] = next(
        iter(_address_owner(low, owner)), p.root_of(owner, keep_fields=True))
    return local


def kept_for_a_view(low: Lowering, place: p.Place, span: Span) -> p.Place:
    """The place that a view holds an address of: `place`, or a hidden view local of the block
    when `place` is inline in a temporary of the statement, because the view can live after the
    statement. The hidden local has the address of `place` when the temporary has one
    (`SlirLocal.by_address`), else a copy. For a rebind, the block is the one of the view (`Lowering.rebound`)."""
    if not ends_with_the_statement(low, place):
        return place
    root = cast(p.Local, p.root_of(place))
    held = low.locals[root.id.index]
    ty = type_of_place(low, place)
    if ty is None or low.owns(held.ty) and not held.view:
        return place
    copy = ViewValue(r.Use(p.Copy(place)), tuple(owners_of(low, place)), held.by_address)
    return p.Local(low.temporary(copy, ty, span, held=True, beside=low.rebound))


def payload_in_place(low: Lowering, call: e.Call) -> Optional[ViewValue]:
    """`o.get()` of an `Own` in a local or a `var`: a view of the payload where it is. None for
    any other call."""
    resolved = low.typeck.callee_of(call.shir_id)
    if (resolved is None or not isinstance(resolved.callee, Builtin)
            or resolved.callee.method.family != OWN_FAMILY or not _is_place_step(low, call)):
        return None
    root = walk_place(call, Step.MEMBER | Step.INDEX | Step.CALL,
                      crosses_call=lambda each: _is_place_step(low, each)).node
    if not isinstance(root, (e.LocalRef, e.StorageRef)):
        return None
    receiver = reference_place(low, resolved.callee.recv)
    return ViewValue(r.Use(p.Copy(_place_of_call(low, call, receiver))),
                     tuple(owners_of(low, receiver)), by_address=True)


def answer_in_place(low: Lowering, expr: e.ShirExpr) -> Value:
    """The value of a `return` of a `peek T[N]` function: the address of its place. An array in
    the frame (a row of `borrow`, or a temporary that holds its bytes) is copied into the storage
    that the caller gives."""
    in_frame = low.answers.ownership.answers_from_the_frame(expr.shir_id)
    root = walk_place(expr, Step.MEMBER | Step.INDEX).node
    if isinstance(root, ShirNode):
        low.viewed.add(root.shir_id)
    lowered = low.new_value(expr)
    value = lowered.value if isinstance(lowered, ViewValue) else lowered
    if isinstance(value, r.Use) and isinstance(value.operand, p.Copy):
        place = value.operand.place
        return r.Use(p.Copy(place), in_frame or (
            ends_with_the_statement(low, place)
            and not low.locals[cast(p.Local, p.root_of(place)).id.index].by_address))
    if (isinstance(value, CallValue) and isinstance(value.callee, st.Direct)
            and value.callee.answers_address and not in_frame):
        return value
    return r.Use(p.Copy(p.Local(low.temporary(lowered, low.type_of(expr), expr.loc))), True)


def ends_with_the_statement(low: Lowering, place: p.Place) -> bool:
    """Whether `place` is inline in a temporary of the statement. An address local is not the
    storage of its place, and the place of one outlives the statement: lowering makes no
    address local over a place that answers true here (`agg.addressed`)."""
    root = p.root_of(place)
    return (isinstance(root, p.Local) and low.placement.is_temporary(root.id)
            and not low.placement.is_address(root.id) and is_inline(low, place))


def view_of_item(low: Lowering, call: e.Call, value: CallValue, receiver: e.ShirExpr,
                 span: Span) -> ViewValue:
    """The answer of `it.next()` over a lent item (docs/design/iteration.md, ruling 12): a
    view over the owners of the region of a `let` that holds a lent iterator, because the
    item is in the storage that the iterator walks, and over the root of the receiver when
    the iterator owns storage (the item view row of `borrow`). Over any other iterator, a
    view over the root of the receiver."""
    loans = (low.answers.ownership.loans_of_view(receiver.local)
             if isinstance(receiver, e.LocalRef) else None)
    if loans is None:
        return view_of_sources(low, value, (RECEIVER_POSITION,), True)
    owners = tuple(dict.fromkeys(_owner(low, loan.owner, span) for loan in loans
                                 if isinstance(loan.owner, (ShirLocalId, str))))
    if low.answers.ownership.item_views_iterator(call.shir_id):
        owners += view_of_sources(low, value, (RECEIVER_POSITION,), True).owners
    return ViewValue(value, tuple(dict.fromkeys(owners)))


def view_of_answer(low: Lowering, call: e.Call, value: CallValue, sources: tuple[int, ...],
                   method: bool) -> ViewValue:
    """The answer of a call of a function with a `peek` return (ir.md 8.9). The call takes the
    iterator at a `nom Iterator@(T)` parameter, and the answer can be an item of it, which is
    in the storage of the owners of the iterator (the row of `borrow`)."""
    item = answered_item(low.type_of(call), True)
    taken = low.typeck.lent_positions_of(call.shir_id)
    view = view_of_sources(low, value, tuple(at for at in sources if at not in taken), method,
                           item)
    walked = [_owner(low, owner, call.loc)
              for owner in low.answers.ownership.taken_owners_of(call.shir_id) or ()]
    owners = [owner for place in walked for owner in owners_of(
        low, place, by_address=points_into(item, type_of_place(low, place)))]
    return ViewValue(value, tuple(dict.fromkeys((*view.owners, *owners))))


def view_of_sources(low: Lowering, value: CallValue, sources: tuple[int, ...],
                    method: bool, item: Optional[Type] = None) -> ViewValue:
    """The answer of a call with a `peek` return (ir.md 8.9): a view over the field place of
    the operand of each argument at a position of the source row, the receiver of a method
    first, or over the owners of a view local (`owners_of`). An answer with items of the type
    `item` can hold an address in an operand that goes by address. A constant has no owner."""
    offset = 1 if method else 0
    args = [value.args[0 if position == RECEIVER_POSITION else position + offset]
            for position in sources]
    owners = [owner for operand, convention in args
              if isinstance(operand, (p.Copy, p.Move))
              for owner in owners_of(low, operand.place, by_address=convention.by_address
                                     and points_into(item, type_of_place(low, operand.place)))]
    return ViewValue(value, tuple(dict.fromkeys(owners)))


def view_of(low: Lowering, value: r.Use | CallValue, read: p.Operand) -> ViewValue:
    """A view of what `read` reads, over the owners of its place (`owners_of`). A constant
    has no owner, so a view of one has no region."""
    if isinstance(read, p.Const):
        return ViewValue(value, ())
    return ViewValue(value, tuple(owners_of(low, read.place)))


def owners_of(low: Lowering, base: p.Place, *, by_address: bool = False) -> list[p.Place]:
    """The owners of the storage that a copy of `base` reads: its field place
    (`places.root_of`), or the owners of the open regions of its root when the root is a view
    local (a slice of a slice, of `trim()`, of a `let` of a view), which owns nothing and which
    a rebind may write again (slices.md, S9). A view of a constant has no owner. An address
    into `base` (`by_address`) reads the storage of the view local too, when `base` is inline
    there: the local is then the first owner. No statement of the source writes a view local
    with no name, so that one is no owner."""
    root = p.root_of(base)
    place = p.root_of(base, keep_fields=True)
    if not (isinstance(root, p.Local) and low.locals[root.id.index].view):
        return [place]
    held = low.locals[root.id.index].name is not None and is_inline(low, base)
    return list(dict.fromkeys((
        *([place] if by_address and held else ()),
        *(owner for region in low.placement.open_regions()
          if region.view == root.id for owner in region.owners))))


def owners_of_items(low: Lowering, base: p.Place) -> list[p.Place]:
    """The owners of what a slice or a lent iterator of `base` reads: each one holds the
    address of the items, and the items of a fixed array are in the place itself."""
    return owners_of(low, base, by_address=isinstance(type_of_place(low, base), ArrayType))


#: How a read of a `Result` or a `Maybe` holds the wrapper that it switches on: in its
#: place, in a view local, as a constant in a temporary, or as a value in a temporary.
Held: TypeAlias = Literal["place", "view", "constant", "value"]


#: The places that a read method of a `Result` or a `Maybe` reads where they are.
PLACES = (e.LocalRef, e.StorageRef, e.Field, e.Index, e.Slice)


def taken_wrapper(low: Lowering, inner: e.ShirExpr, *,
                  viewed: bool = False) -> tuple[p.Place, Held]:
    """The place of the wrapper that a `??` switches on, and how the read holds it. A `??`
    TAKES its wrapper: it reads a borrowed wrapper (a `reject` row) where it is, and a
    wrapper that is a view (a nested `??`) through the view. Any other wrapper goes into a
    temporary of the statement: a view local for a view, else a temporary that the `??` can
    take. With `viewed`, a view can hold an address in the payload, so a wrapper that owns
    nothing is read where it is too, and the view reads the storage that its region names (#1729)."""
    if (low.answers.ownership.ownership_of(inner.shir_id) is Ownership.REJECT
            and isinstance(inner, (e.LocalRef, e.Field, e.Index))):
        return agg.place_of(low, inner), "place"
    if (viewed and isinstance(inner, (e.LocalRef, e.StorageRef, e.Field, e.Index))
            and low.answers.ownership.ownership_of(inner.shir_id) is not Ownership.MOVE):
        return agg.place_of(low, inner), "place"
    lowered = low.new_value(inner)
    if (isinstance(lowered, ViewValue) and isinstance(lowered.value, r.Use)
            and isinstance(lowered.value.operand, p.Copy)):
        return lowered.value.operand.place, "place"
    return _held_in_a_temporary(low, inner, lowered)


def borrowed_wrapper(low: Lowering, inner: e.ShirExpr) -> tuple[p.Place, Held]:
    """The place of the wrapper that a read method (`expect`, `realise`, `err`) switches on,
    and how the read holds it. A read method BORROWS its wrapper: it reads every place where
    it is, and a constant goes into a temporary, because a `Discriminant` reads a place. Any
    other wrapper goes into a temporary of the statement (`read_in_place`)."""
    operand, held = read_in_place(low, inner)
    if isinstance(operand, p.Const):
        return p.Local(low.temporary(r.Use(operand), low.type_of(inner), inner.loc)), held
    return operand.place, held


def read_in_place(low: Lowering, expr: e.ShirExpr) -> tuple[p.Const | p.Copy, Held]:
    """A constant, a place read where it is, or a new value in a temporary of the
    statement."""
    if isinstance(expr, (e.Lit, e.ConstRef)):
        constant = low.operand(expr)
        if isinstance(constant, p.Const):
            return constant, "constant"
    if isinstance(expr, PLACES):
        return p.Copy(agg.place_of(low, expr)), "place"
    place, held = _held_in_a_temporary(low, expr, low.value(expr))
    return p.Copy(place), held


def _held_in_a_temporary(low: Lowering, expr: e.ShirExpr, value: Value) -> tuple[p.Place, Held]:
    """`value` in a temporary of the statement: a view goes into a view local."""
    held: Held = "view" if isinstance(value, ViewValue) else "value"
    return p.Local(low.temporary(value, low.type_of(expr), expr.loc)), held


def receiver_of(low: Lowering, call: e.ShirExpr) -> e.ShirExpr:
    """The receiver of a call of a built-in method. Any other node is an internal error."""
    resolved = low.typeck.callee_of(call.shir_id) if isinstance(call, e.Call) else None
    if resolved is None or not isinstance(resolved.callee, Builtin):
        er.raise_internal_error("CE0000", span=call.loc,
                                detail="a built-in receiver of a node that is no method call")
    return resolved.callee.recv


def read_through(low: Lowering, inner: e.ShirExpr) -> Optional[tuple[p.Place, p.Operand]]:
    """The operand of a `??` that is `m.or_err(nom e)` over a borrowed `Maybe` (a `reject`
    row at the receiver, ir.md 8.9): the place of the `Maybe`, read where it is (`taken_wrapper`),
    and the error operand, evaluated after it. A named error and a field take go into a
    temporary of the statement, so the `None` path moves the temporary and the `Some` path
    drops it at the top of its block. None for any other operand."""
    if not isinstance(inner, e.Call):
        return None
    resolved = low.typeck.callee_of(inner.shir_id)
    if resolved is None or not isinstance(resolved.callee, Builtin):
        return None
    receiver = resolved.callee.recv
    if low.answers.ownership.ownership_of(receiver.shir_id) is not Ownership.REJECT:
        return None
    place, _held = taken_wrapper(low, receiver)
    value = inner.args[0].value
    error = low.operand(value)
    if isinstance(error, p.Move) and isinstance(value, (e.LocalRef, e.Field)):
        error = p.Move(p.Local(low.temporary(r.Use(error), low.type_of(value), value.loc)))
    return place, error
