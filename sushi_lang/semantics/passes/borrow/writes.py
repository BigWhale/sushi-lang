"""The gates a write must pass: can it reach the value it appears to write?

The rights of a write through a name only. Whether a change of an owner reaches a live view
is the check of a view on SLIR (`slir/borrowck/`)."""

from __future__ import annotations
from typing import Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.places import Step, is_place_call, walk_place
from sushi_lang.semantics.shir import exprs as e

from .diagnostics import parameter_escape, spelled, write_escape
from .kinds import row_of
from .reads import (chain_call_boundary, readonly_view_on_path,
                    string_byte_view_receiver, view_receiver)

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker


def reject_readonly_write(checker: 'BorrowChecker', local: Optional[LocalId],
                          span: Optional[Span], what: str,
                          receiver: Optional[e.ShirExpr] = None,
                          *, rebind: bool = False) -> bool:
    """THE gate: a write that cannot reach the value it appears to write is rejected.

    `local` is the local that the write reaches, and the diagnostic names it by its source
    name. `rebind` names the POSITION: a write to the name itself rather than through it.
    The kind table answers there with its own column (`KindRow.rebind_through`), which is
    why the position is an argument and not a second gate -- one of those grew beside this one
    and covered a single kind, so a match binding was rebindable and freed the owner's
    payload (#590). `receiver` is the receiver of a write through a place: the base of a
    SHIR field.
    """
    if receiver is not None and reject_write_through_view(checker, receiver, span, what):
        return True
    # The sixth kind keys on SHAPE, not on the state of a name (#352, #407): past a call
    # boundary the receiver is a temporary copy, whatever the root's mode is -- so this
    # answers BEFORE the state table, and the boundary is the diagnostic's second location.
    boundary = chain_call_boundary(receiver) if receiver is not None else None
    if boundary is not None:
        diag = checker.err.emit_with(er.ERR.CE2429, span)
        diag.note_at("the value past this expression is a temporary copy, not the "
                     "owner's storage", boundary)
        slot = _bindable_call(checker, receiver)
        if slot is not None:
            diag.help(f"the write ({what}) needs a reference: bind the place first, with "
                      f"`let poke T x = {slot}`, and write through `x`")
        else:
            diag.help(f"the write ({what}) would land on the copy and be lost; bind a "
                      "clone, mutate it, and rebuild the owner -- or mutate in place "
                      "through a nested `Own(poke ...)` reference binding where the "
                      "`Own` sits in an enum payload")
        diag.emit()
        return True
    if local is None:
        return False
    state = checker.borrow_state.get(local)
    if state is None:
        return False
    name = state.name
    row = row_of(state)
    refusal = (row.rebind_through if rebind else row.write_through)(state)
    if refusal is None:
        return False
    callable_kind = "method" if state.is_method_param else "function"
    diag = checker.err.emit_with(refusal.code, span, name=name, callable=callable_kind)
    note_span = refusal.note_span(state)
    if note_span is not None:
        diag.note_at(refusal.note.format(name=name, callable=callable_kind), note_span)
    diag.help(refusal.help.format(name=name, what=what, callable=callable_kind,
                               escape=write_escape(checker, name, state.var_type),
                               copy=parameter_escape(checker, name, state.var_type)))
    diag.emit()
    return True


def _bindable_call(checker: 'BorrowChecker', receiver: e.ShirExpr) -> Optional[str]:
    """The text of the call that `receiver` crosses, when a `let poke` can bind its answer:
    `o.get()` of an `Own`, or `m.get_or_insert(k, v)`, on a place."""
    call = walk_place(receiver, Step.MEMBER | Step.INDEX).node
    owner = view_receiver(checker, call) if is_place_call(call) else None
    if owner is None or chain_call_boundary(owner) is not None:
        return None
    return spelled(checker, call)


def reject_write_through_view(checker: 'BorrowChecker', receiver: e.ShirExpr,
                              span: Optional[Span], what: str) -> bool:
    """CE2426 for a write whose receiver crosses a slice or the bytes `s.as_bytes()` (S4)."""
    view = readonly_view_on_path(checker, receiver)
    if view is None:
        return False
    text = spelled(checker, view)
    diag = checker.err.emit_with(er.ERR.CE2426, span, name=text)
    if isinstance(view, e.Slice):
        if view.loc is not None:
            diag.note_at(f"'{text}' is a slice, a read-only view of the storage of "
                         f"'{spelled(checker, view.base)}'", view.loc)
        diag.help(f"the write ({what}) would go through a view, and a growth would move "
                  "storage that the array keeps; write to the array directly, or copy the "
                  "part with `.ss(start, count)`")
    else:
        recv = string_byte_view_receiver(checker, view)
        if view.loc is not None and recv is not None:
            diag.note_at(f"'{text}' is a read-only byte view of '{spelled(checker, recv)}'",
                         view.loc)
        diag.help(f"the write ({what}) cannot change the bytes of a string; copy the bytes "
                  "with `.to_bytes()` first")
    diag.emit()
    return True
