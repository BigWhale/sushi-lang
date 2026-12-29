"""SHIR to SLIR: the rebind of a local (docs/design/ir.md 8.9, 8.10).

A rebind of a local writes the new value first, then drops the old one, then stores, then
writes the flag (rules 4 and 6). A by-value parameter that holds the value of the caller
drops nothing (rule 5), and an address local drops the old value at its address (rule 8).
`s := s.concat(x)` of a local that holds a value of its own is the concat peephole: one
call of `string.concat_in_place` and no drop (8.9). The rebind of a `var` is in
`lower_globals.py`. Each arm is a free function that takes the
`Lowering` of `lower.py` first. This module reads `lower.py` for its types only.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Callable

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.method_effects import CONCAT_IN_PLACE, STRING_FAMILY
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.slir import lower_aggregate as agg
from sushi_lang.semantics.slir import lower_calls as calls
from sushi_lang.semantics.slir import lower_views as views
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.drops import with_origin
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.slir.lower_values import CallValue, ShortCircuit
from sushi_lang.semantics.typesys import BuiltinType

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.lower import Lowering


def rebind(low: Lowering, stmt: s.Assign, target: e.LocalRef) -> None:
    """A rebind: the new value first, then the drop of the old one, then the store, then
    the flag (rules 4 and 6). An old value that a move took, or that the caller owns,
    drops nothing. A new value that may still read the old one (a live owning value, a
    local that a view lends, `and`, `or`) goes into a temporary first: then the region of a
    view whose last use is the new value ends before the store."""
    capture = low.captures.get(target.local)
    if capture is not None:
        _rebind_capture(low, stmt, capture)
        return
    ident = low.local_of(target.local, target.loc)
    if concat_in_place(low, stmt, target, ident):
        return
    value = low.value(stmt.value)
    if isinstance(value, ShortCircuit) or (
            (low.placement.holds_live_value(ident) or low.placement.is_lent(p.Local(ident)))
            and not (isinstance(value, r.Use) and isinstance(value.operand, p.Const))):
        ty = low.type_of(stmt.value)
        temp = p.Local(low.temporary(value, ty, stmt.value.loc))
        value = r.Use(p.Move(temp) if low.owns(ty) else p.Copy(temp))
    store_over(low, p.Local(ident), lambda: low.write(p.Local(ident), value, stmt.loc),
               stmt.loc)


def _rebind_capture(low: Lowering, stmt: s.Assign, capture: p.Capture) -> None:
    """A rebind of a capture stays for the next call: the new value into a temporary, the drop
    of the old value of the slot, then the store (rule 6)."""
    ty = low.type_of(stmt.value)
    temp = p.Local(low.temporary(low.value(stmt.value), ty, stmt.value.loc))
    if low.owns(ty):
        value = r.Use(p.Move(temp))
        store_over(low, capture, lambda: low.write(capture, value, stmt.loc), stmt.loc)
    else:
        low.write(capture, r.Use(p.Copy(temp)), stmt.loc)


def store_over(low: Lowering, place: p.Place, store: Callable[[], None], span: Span) -> None:
    """Rule 6: drop the old value of `place`, then `store` the new one. A local drops a
    value that it holds and is live again (its flag), a field or an element drops its old
    part, which always holds a value."""
    origin = st.ChangeOrigin.REBIND if isinstance(place, p.Local) else st.ChangeOrigin.PLACE_WRITE
    low.store_origin = origin
    try:
        if isinstance(place, p.Local):
            low.emit(with_origin(low.placement.drop_old_value(place.id, span), origin))
            store()
            low.emit(low.placement.flag_stored(place.id, span))
            return
        if not isinstance(place, (p.Field, p.Index)):
            er.raise_internal_error("CE0000", span=span, detail="a part write of no part")
        low.emit(with_origin(low.placement.drop_part(place, span), origin))
        store()
    finally:
        low.store_origin = None


def concat_in_place(low: Lowering, stmt: s.Assign, target: e.LocalRef,
                    ident: LocalId) -> bool:
    """The concat peephole (ir.md 8.9): `s := s.concat(x)` of a local that holds a value of
    its own, and over which no borrow region is open, is ONE call of
    `string.concat_in_place` into a `~` temporary, with the receiver `Inout` and the
    argument `Guaranteed`, and no `Drop` of the old value. The argument is evaluated first.
    An argument that is a view of the local (`views_local`: `s.trim()`, `s[0..4]`, the
    answer of a call with a `peek` return over `s`) opens a region over it for the
    statement, so that rebind takes the general path too: the call, then the rebind, as
    `borrow` reads it. An argument that can call takes the general path too: the call reads
    its receiver after the argument, in a region (`lower_aggregate.held_receiver`), so the
    check of a view sees a change of the local by the argument (#1408). Answers False for any
    other rebind, which takes the general path."""
    node = stmt.value
    if not isinstance(node, e.Call) or len(node.args) != 1:
        return False
    resolved = low.typeck.callee_of(node.shir_id)
    callee = None if resolved is None else resolved.callee
    if not (isinstance(callee, Builtin) and callee.method.family == STRING_FAMILY
            and callee.method.name == "concat" and isinstance(callee.recv, e.LocalRef)
            and callee.recv.local == target.local):
        return False
    if views.views_local(low, node.args[0].value, target.local) or agg.any_calls(
            low, [node.args[0].value]):
        return False
    held = p.Local(ident)
    if not low.placement.holds_own_value(ident) or low.placement.is_lent(held):
        return False
    method = replace(callee.method, name=CONCAT_IN_PLACE)
    argument = calls.argument(low, node, 0, node.args[0])
    low.temporary(CallValue(st.Builtin(method, ()),
                            ((p.Copy(held), Convention.INOUT), argument)),
                  BuiltinType.BLANK, stmt.loc)
    return True
