"""The cross-check of the owner lists of the lowering (docs/design/ir.md 8.13): the rules "the
owners of a region cover the view" and "no frame address in the return slot" of the SLIR
verifier. Both read the provenance of each value (`borrowck/provenance.py`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional

from sushi_lang.semantics.generics.iterators import holds_an_iterator
from sushi_lang.semantics.method_effects import steps_a_cursor
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.provenance import (
    Held, Origin, Points, Provenance, State)
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.liveness import live_after
from sushi_lang.semantics.slir.place_types import is_inline
from sushi_lang.semantics.slir.printer import show
from sushi_lang.semantics.slir.verify_rules import COVERED_VIEW, FRAME_ADDRESS
from sushi_lang.semantics.typesys import IteratorType, deref_type

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.verify import Check

_RESULT = LocalId(0)


def check_provenance(check: Check) -> None:
    """CE0158 at the first value of a view with a region that names no owner of it, and at the
    first `return` whose `_0` holds an address of the frame."""
    if not _can_hold_an_address(check.function):
        return
    rules = _Rules(check)
    flow = Provenance(check.function, check.drops, check.types, rules.sources,
                      lambda detail, span: check.fail(COVERED_VIEW, detail, span))
    for block, index, node, state in flow.points():
        if isinstance(node, st.Drop):
            rules.dropped(flow, state, node, (block, index))
        elif isinstance(node, tm.Return):
            rules.returned(state, node)
        elif isinstance(node, st.BeginBorrow):
            regions = state.regions.get(node.view)
            if regions is not None and regions.bare and node.view in state.values:
                rules.covered(flow, state, node, state.values[node.view])
        elif isinstance(node, (st.Assign, st.Call)):
            view = flow.written_view(node)
            if view is not None and view in state.regions and state.regions[view].waiting:
                held = flow.given(state, node)
                for at in sorted(state.regions[view].waiting):
                    rules.covered(flow, state, flow.begins[at], held)
            if isinstance(node, st.Call):
                rules.stepped(flow, state, node)


def _can_hold_an_address(function: SlirFunction) -> bool:
    """Whether the function has a region, or a `peek` return."""
    return function.locals[0].view or function.locals[0].by_address or isinstance(function.locals[0].ty, IteratorType) or any(
        isinstance(stmt, st.BeginBorrow)
        for block in function.blocks for stmt in block.statements)


@dataclass(slots=True)
class _Rules:
    check: Check
    live: Optional[Callable[[BlockId, int], frozenset[LocalId]]] = None

    def sources(self, callee: st.Direct) -> Optional[tuple[int, ...]]:
        """The sources of the declaration of `callee`; None with no declaration or no tables."""
        declared = self.check.declared(callee)
        if declared is None or self.check.tables is None:
            return None
        return declared.sources(self.check.tables)

    def covered(self, flow: Provenance, state: State, region: st.BeginBorrow,
                held: Held) -> None:
        """`region` names, or reaches, each place that the value `held` of its view points
        into."""
        named = flow.named(state, region.loans)
        missed = [each for each in held.origins if named.isdisjoint(p.with_bases(each.place))]
        alone = len(missed) == len(held.origins) and self._keeps_its_owner(region.view)
        for origin in missed:
            if not self._is_of_the_caller(origin.place) and not self._needs_no_loan(
                    p.root_of(origin.place), alone):
                self.check.fail(COVERED_VIEW, f"{show(region)} names no owner of "
                                              f"{show(origin.place)}, which the value of "
                                              f"_{region.view.index} points into", region.span)

    def stepped(self, flow: Provenance, state: State, call: st.Call) -> None:
        """The region of the cursor that `call` steps covers the map that it reads: the value of
        a cursor is a plain count, which names no map."""
        if not (isinstance(call.callee, st.Builtin) and isinstance(
                call.callee.method, BuiltinMethod) and steps_a_cursor(call.callee.method)):
            return
        (walked, _), (cursor, _) = call.args
        if not (isinstance(walked, p.Copy) and isinstance(cursor, p.Copy)
                and isinstance(cursor.place, p.Local)):
            return
        regions = state.regions.get(cursor.place.id)
        for at in sorted(regions.held) if regions is not None else ():
            self.covered(flow, state, flow.begins[at], Held(flow.read(state, walked.place)))

    def dropped(self, flow: Provenance, state: State, drop: st.Drop,
                at: tuple[BlockId, int]) -> None:
        """No statement reads a value that points into a temporary after the drop of the
        temporary: it needs no loan only while it lives."""
        root = p.root_of(drop.place)
        if not isinstance(root, p.Local) or not self._nameless(root.id):
            return
        place = flow.normal(drop.place)
        readers = [local for local, held in state.values.items() if local != root.id and any(
            p.overlaps(place, origin.place) for origin in held.origins)]
        if not readers:
            return
        if self.live is None:
            self.live = live_after(flow.function, frozenset(
                local.id for local in flow.function.locals), flow.addresses)
        for local in sorted(self.live(*at) & set(readers), key=lambda each: each.index):
            self.check.fail(COVERED_VIEW, f"{show(drop)} ends the temporary that the value of "
                                          f"_{local.index} points into, and a later statement "
                                          f"reads it", drop.span)

    def _nameless(self, local: LocalId) -> bool:
        return self.check.function.locals[local.index].name is None

    def _keeps_its_owner(self, view: LocalId) -> bool:
        """Whether `view` has a source name and is no iterator: it lives after its statement, so
        its region names the hidden local that keeps its temporary."""
        return not self._nameless(view) and not holds_an_iterator(
            deref_type(self.check.type_of(view)))

    def _needs_no_loan(self, owner: p.Place, alone: bool) -> bool:
        """The reasons `constant` and `temporary` of `verify_loans.NO_OWNER`, read from the
        locals and not from a region: the storage of a constant never changes, and no source
        name reaches a temporary. A temporary that is `alone` behind a view that keeps its owner
        needs a loan."""
        return isinstance(owner, p.Static) or (
            isinstance(owner, p.Local) and self._nameless(owner.id) and not alone)

    def _is_of_the_caller(self, place: p.Place) -> bool:
        """Whether `place` is what an iterator parameter walks (`Provenance._brought_in`):
        storage of the caller, which no statement of the function names."""
        if not isinstance(place, p.Deref) or not isinstance(place.base, p.Local):
            return False
        local = place.base.id
        return local in self.check.conventions and holds_an_iterator(
            deref_type(self.check.type_of(local)))

    def returned(self, state: State, node: tm.Return) -> None:
        held = state.values.get(_RESULT)
        for origin in held.origins if held is not None else ():
            root = p.with_bases(origin.place)[-1]
            if isinstance(root, p.Local) and self._in_the_frame(root.id, origin):
                self.check.fail(FRAME_ADDRESS, f"_0 points into {show(origin.place)}, which "
                                               f"ends with the frame", node.span)

    def _in_the_frame(self, local: LocalId, origin: Origin) -> bool:
        """Whether the frame holds `origin`: a local of the function, the storage of a parameter
        that comes by value, or a value that a `nom` parameter owns."""
        convention = self.check.conventions.get(local)
        if convention is None:
            return True
        if convention.by_address:
            return False
        if origin.points is Points.ADDRESS and is_inline(self.check.function, origin.place):
            return True
        return convention.consumes and not isinstance(
            deref_type(self.check.type_of(local)), IteratorType)
