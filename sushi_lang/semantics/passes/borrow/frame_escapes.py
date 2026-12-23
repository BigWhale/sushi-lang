"""The forms that make no copy in the stack frame, for the help of CE2443 (#1649,
docs/design/borrow-model.md S10h).

A view of a copy (`frame_storage.py`) is legal when the name that holds the copy is a reference
into the storage of the caller. The help names a `peek` only where that form compiles: a `let`
of a place (`names_a_place`, `reaches_storage`), a binder of a `match` over a place or a slot, at
a position that takes a mode (CE2424), and an item of a walk that has storage (`walks_places`).
The answer of a call is no place, and a binder of a destructure takes no mode (CE6107). A
reference to another copy views that copy, so each name of the chain needs its `peek`.
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Optional, cast

from sushi_lang.semantics.places import (
    is_a_place, names_a_place, reaches_storage, slot_receiver, walks_places)
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import patterns as p
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.body import ShirBody
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.shir.walk import walk

from .bindings import bare_binders
from .frame_storage import binder_place, frame_element, frame_place
from .state import TemporaryOwner

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker
    from .state import Owner

#: The storage of the frame that a `peek` form still points at (None: it views no copy), in a
#: tuple of one for each root; None when the form is an error.
_Reached = Optional[tuple[Optional['Owner'], ...]]


def slot_of(checker: 'BorrowChecker', storage: Owner) -> Optional[e.ShirExpr]:
    """The slot (`o.get()`, `m.get_or_insert(k, v)`) that the temporary copy `storage` was read
    out of, when a `let peek` can point into it, or None: a view out of that `let` is a view
    of no copy. The answer of a `peek T` function has no slot to point into."""
    if (isinstance(storage, TemporaryOwner) and names_a_place(storage.value)
            and reaches_storage(checker.answers(), storage.value)):
        return storage.value
    return None


def peek_steps(checker: 'BorrowChecker', storage: Owner) -> Optional[list[str]]:
    """Each name that must be a `peek` so that a view of `storage` is a view of no copy, as the
    text of a help. None when a name of the chain cannot be one."""
    steps: list[str] = []
    waiting: list[Owner] = [storage]
    params = {param.local for param in _body(checker).params}
    seen: set[Owner] = set()
    while waiting:
        copy = waiting.pop()
        if copy in seen:
            continue
        seen.add(copy)
        if isinstance(copy, (TemporaryOwner, str)) or _is_rebound(checker, copy):
            return None
        name = checker.name_of(copy)
        if copy in params:
            steps.append("take the receiver as `peek self`" if name == "self"
                         else f"take '{name}' with `peek`")
            continue
        reached = _as_a_reference(checker, copy)
        if reached is None:
            return None
        steps.append(f"bind '{name}' with `peek`")
        waiting.extend(owner for owner in reached if owner is not None)
    return steps


def _body(checker: 'BorrowChecker') -> ShirBody:
    return cast(ShirBody, checker.body)


def _is_rebound(checker: 'BorrowChecker', local: LocalId) -> bool:
    """Does the body rebind `local`? A `peek` reference is no name to rebind."""
    return any(isinstance(node, s.Assign) and not node.is_init
               and isinstance(node.target, e.LocalRef) and node.target.local == local
               for _path, node in walk(_body(checker).block, ""))


def _as_a_reference(checker: 'BorrowChecker', local: LocalId) -> _Reached:
    """What `local` points at when its `let`, its pattern or its walk binds it with `peek`."""
    for _path, node in walk(_body(checker).block, ""):
        if (isinstance(node, s.Assign) and node.is_init and isinstance(node.target, e.LocalRef)
                and node.target.local == local):
            return _let(checker, node.value)
        if isinstance(node, s.Match):
            for arm in node.arms:
                if any(binder == local for binder, _at in bare_binders(arm.pattern) or ()):
                    return _binder(checker, node, arm.pattern, local)
        if (isinstance(node, s.Loop) and isinstance(node.source, s.Items)
                and node.source.binder == local):
            return _item(checker, node, node.source)
    return None


def _let(checker: 'BorrowChecker', value: e.ShirExpr) -> _Reached:
    if not names_a_place(value) or not reaches_storage(checker.answers(), value):
        return None
    return (frame_place(checker, value, by_reference=True),)


def _binder(checker: 'BorrowChecker', node: s.Match, pattern: p.ShirPattern,
            local: LocalId) -> _Reached:
    from .statements import roots_of_binder
    roots = roots_of_binder(node, pattern, local)
    if node.consumes or not _takes_a_mode(pattern, local) or not all(
            is_a_place(root) or (root is node.scrutinee
                                 and slot_receiver(checker.answers(), root) is not None)
            for root in roots):
        return None
    return tuple(binder_place(checker, root) for root in roots)


def _takes_a_mode(item: p.ShirPattern | p.PatBinding, local: LocalId,
                  nested: bool = False) -> bool:
    """Is a `peek` legal at each binder of `local` in `item`? Not in a pattern inside the
    pattern of the arm (CE2424), but for a tuple in a tuple and `Own(peek x)`."""
    if isinstance(item, p.PatBinding):
        return item.local != local or not nested
    if isinstance(item, p.Or):
        parts = [(alternative, nested) for alternative in item.alternatives]
    elif isinstance(item, p.Own):
        parts = [(item.inner, not isinstance(item.inner, p.PatBinding))]
    elif isinstance(item, p.Variant):
        parts = [(part, nested or isinstance(part, (p.Variant, p.Tuple))) for part in item.items]
    elif isinstance(item, p.Tuple):
        parts = [(part, nested or isinstance(part, p.Variant)) for part in item.elements]
    else:
        parts = []
    return all(_takes_a_mode(part, local, inside) for part, inside in parts)


def _item(checker: 'BorrowChecker', node: s.Loop, source: s.Items) -> _Reached:
    if not walks_places(checker.answers().loop_kind_of(node.shir_id), source.iterable):
        return None
    resolved = checker.answers().callee_of(source.iterable.shir_id)
    container = cast(Builtin, resolved.callee if resolved is not None else None).recv
    return (frame_element(checker, container, by_reference=True),)
