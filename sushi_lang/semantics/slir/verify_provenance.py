"""The cross-check of the owner lists of the lowering (docs/design/ir.md 8.13): the rules "the
owners of a region cover the view" and "no frame address in the return slot" of the SLIR
verifier. Both read the provenance of each value (`borrowck/provenance.py`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from sushi_lang.semantics.generics.iterators import holds_an_iterator
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.provenance import (
    Held, Origin, Points, Provenance, State)
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.slir.place_types import is_inline
from sushi_lang.semantics.slir.printer import show
from sushi_lang.semantics.slir.verify_loans import facts_of, needs_no_loan
from sushi_lang.semantics.slir.verify_rules import COVERED_VIEW, FRAME_ADDRESS
from sushi_lang.semantics.typesys import IteratorType, deref_type

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.verify import Check
    from sushi_lang.semantics.slir.verify_loans import _Loans

_RESULT = LocalId(0)


def check_provenance(check: Check) -> None:
    """CE0158 at the first value of a view with a region that names no owner of it, and at the
    first `return` whose `_0` holds an address of the frame."""
    if not _can_hold_an_address(check.function):
        return
    rules = _Rules(check, facts_of(check))
    flow = Provenance(check.function, check.drops, check.types, rules.sources,
                      lambda detail, span: check.fail(COVERED_VIEW, detail, span))
    for node, state in flow.points():
        if isinstance(node, tm.Return):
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


def _can_hold_an_address(function: SlirFunction) -> bool:
    """Whether the function has a region, or a `peek` return."""
    return function.locals[0].view or isinstance(function.locals[0].ty, IteratorType) or any(
        isinstance(stmt, st.BeginBorrow)
        for block in function.blocks for stmt in block.statements)


@dataclass(slots=True)
class _Rules:
    check: Check
    facts: _Loans

    def sources(self, callee: st.Direct) -> Optional[tuple[int, ...]]:
        """The sources of the declaration of `callee`; None with no declaration or no tables."""
        declared = self.check.declared(callee)
        if declared is None or self.check.tables is None:
            return None
        return declared.sources(self.check.tables)

    def covered(self, flow: Provenance, state: State, region: st.BeginBorrow,
                held: Held) -> None:
        """`region` names, or reaches, each place that the value `held` of its view points
        into. The table `NO_OWNER` is asked as `verify_loans.py` asks it: a temporary needs no
        loan beside an owner that the region names."""
        named = flow.named(state, region.loans)
        missed = [each for each in held.origins if named.isdisjoint(p.with_bases(each.place))]
        view = region.view if len(missed) == len(held.origins) else None
        for origin in missed:
            if not self._is_of_the_caller(origin.place) and not needs_no_loan(
                    self.facts, view, p.root_of(origin.place)):
                self.check.fail(COVERED_VIEW, f"{show(region)} names no owner of "
                                              f"{show(origin.place)}, which the value of "
                                              f"_{region.view.index} points into", region.span)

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
