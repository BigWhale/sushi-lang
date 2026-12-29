"""Registration and lifetime of the bindings a `match` arm or a `foreach` introduces.

A literal arm binds no name. A `Variant` and a `Tuple` bind the local of each bare
`PatBinding` in them (`bare_binders`), and each arm declares its binders as read-only views
of the payload or of the part (`declare_bare_binders`, docs/design/ir.md 7.9); a binder of a
payload that owns is a borrowed view of the scrutinee, with a borrow region. A `peek` or
`poke` binder is a reference into its payload, its part or the pointee of an `Own(...)`
(`reference_binders`; `references.py` declares it). A `nom` binder takes its payload
(`pattern_takes.py`).
"""

from __future__ import annotations
from typing import Iterable, Optional, TYPE_CHECKING

from sushi_lang.internals.report import Span
from sushi_lang.semantics.ownership import TypeClass
from sushi_lang.semantics.shir import patterns as p
from sushi_lang.semantics.shir.stmts import Bare, Ref
from sushi_lang.semantics.typesys import BorrowMode

from .regions import note_binder
from .kinds import BindingKind
from .state import ANY_SLOT, BorrowState, HeldPlace, Place, record_owners

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId
    from sushi_lang.semantics.shir.nodes import ShirBlock

    from . import BorrowChecker
    from .state import Owner


def release_binding_borrow(owner_state: Optional[BorrowState], binding: str) -> None:
    """Drop one binding from the list of live `let`-borrows out of an owner."""
    if owner_state is not None:
        owner_state.binding_borrows = [
            entry for entry in owner_state.binding_borrows if entry[0] != binding
        ]


def bare_binders(pattern: p.ShirPattern | p.PatBinding,
                 at: Optional[Span] = None) -> Optional[list[tuple[LocalId, Span]]]:
    """The bare binders of a pattern, each with the span of the variant name or of the tuple
    pattern that holds it, in the written order. An `Own(...)` binds the binders of its
    pointee, with the span of the pattern that holds the `Own`. A `peek` or `poke` binder is
    a reference (`reference_binders`), and a `nom` binder takes its payload
    (`pattern_takes.py`). None for a binder at the top of a pattern, which no arm writes.

    The alternatives of `|` bind one local for each name (CE2126), so the first alternative
    gives the binders.
    """
    if isinstance(pattern, (p.Wildcard, p.Literal, p.IntRange)):
        return []
    if isinstance(pattern, p.PatBinding):
        if not isinstance(pattern.by, Bare):
            return []
        if at is None:
            return None
        return [(pattern.local, at)]
    if isinstance(pattern, (p.Variant, p.Tuple)):
        items, holder = ((pattern.items, pattern.variant_loc) if isinstance(pattern, p.Variant)
                         else (pattern.elements, pattern.loc))
        found: list[tuple[LocalId, Span]] = []
        for item in items:
            inner = bare_binders(item, holder)
            if inner is None:
                return None
            found.extend(inner)
        return found
    if isinstance(pattern, p.Own):
        return bare_binders(pattern.inner, at)
    if isinstance(pattern, p.Or):
        alternatives = [bare_binders(item, at) for item in pattern.alternatives]
        if any(binders is None for binders in alternatives):
            return None
        return alternatives[0]
    return None


def declare_bare_binders(checker: 'BorrowChecker', binders: Iterable[tuple[LocalId, Span]],
                         owners: Optional[dict[LocalId, tuple[Owner, ...]]] = None,
                         body: Optional[ShirBlock] = None,
                         frame: Optional[list[tuple[Owner, Owner]]] = None,
                         places: Optional[dict[LocalId, tuple[HeldPlace, ...]]] = None) -> None:
    """Declare each binder of an arm as a read-only view of its payload (CE2414).

    The note of CE2414 points at the name of the variant or at the tuple pattern that binds
    it, as on `main`. A binder of a payload that owns views the storage of its root: it
    freezes the `owners` of the binder while it lives (CE2412), and it has a borrow region
    over the statements of `body`, the arm (docs/design/ir.md 7.9). `frame` holds the
    owners that the end of the arm releases, and `places` the places of each binder under
    its owners.
    """
    for local, at in binders:
        ty = checker.local_type(local)
        state = BorrowState(name=checker.name_of(local), local=local, var_type=ty,
                            kind=BindingKind.MATCH_BINDER, bound_at_span=at)
        checker.declare(state)
        if body is not None and checker.types.type_class(ty) is TypeClass.MOVE:
            record_owners(checker.borrow_state, state, (owners or {}).get(local, ()), at,
                          checker._scope_binding_borrows[-1] if frame is None else frame,
                          (places or {}).get(local, ()))
            note_binder(checker, state, body)


def binder_parts(pattern: p.ShirPattern | p.PatBinding) -> list[tuple[LocalId, Place]]:
    """Each binder of a pattern with its place under the value that the pattern reads, one
    time for each alternative of `|`. Two slots of one variant or of one tuple are two
    places."""
    if isinstance(pattern, p.PatBinding):
        return [(pattern.local, Place(exact=True))]
    if isinstance(pattern, p.Or):
        return [part for item in pattern.alternatives for part in binder_parts(item)]
    if isinstance(pattern, p.Own):
        slots = [(ANY_SLOT, pattern.inner)]
    elif isinstance(pattern, p.Variant):
        slots = [(f"{pattern.variant}.{at}", item) for at, item in enumerate(pattern.items)]
    elif isinstance(pattern, p.Tuple):
        slots = [(str(at), item) for at, item in enumerate(pattern.elements)]
    else:
        return []
    return [(local, Place((step,), exact=True).then(part))
            for step, item in slots for local, part in binder_parts(item)]


def reference_binders(pattern: p.ShirPattern | p.PatBinding
                      ) -> list[tuple[LocalId, BorrowMode, Optional[Span]]]:
    """Each `peek` or `poke` binder of a pattern, with its mode and the span of `poke x` of
    an `Own(poke x)` (None for any other binder), in the written order. The first
    alternative of `|` gives them (CE2126)."""
    if isinstance(pattern, p.PatBinding):
        return ([(pattern.local, pattern.by.mode, pattern.by.loc)]
                if isinstance(pattern.by, Ref) else [])
    if isinstance(pattern, p.Own):
        return reference_binders(pattern.inner)
    if isinstance(pattern, p.Variant):
        return [ref for item in pattern.items for ref in reference_binders(item)]
    if isinstance(pattern, p.Tuple):
        return [ref for item in pattern.elements for ref in reference_binders(item)]
    if isinstance(pattern, p.Or):
        return reference_binders(pattern.alternatives[0])
    return []
