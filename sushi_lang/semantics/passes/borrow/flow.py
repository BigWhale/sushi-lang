"""Path-sensitive facts and the branch / loop joins that carry them, keyed by `LocalId`.

The joins read the one path predicate of SHIR (`semantics/shir/paths.py`), which the
typecheck pass reads too. The pass keeps two facts of a path: `owns_no_heap` (option B) and
the frame storage that a view holds (`frame_storage.py`). A move and a `destroy` are no fact
of the pass: the check of a move on SLIR (`slir/borrowck/moves.py`) finds each use after
one, and the drop placement of SLIR lowering finds each local that is moved on some paths
(docs/design/ir.md 8.10, rule 4).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sushi_lang.semantics.shir.paths import terminates as terminates


if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker


@dataclass(frozen=True)
class FlowFacts:
    """The per-variable facts that must survive a branch join or a loop back edge.

    `owns_no_heap` GRANTS permission, so it joins by INTERSECTION -- believable after the
    join only if it held on every path; union would be unsound. Because it shrinks, a loop
    discovers again while it changes (`check_loop_body`). Because intersection has no empty
    identity, paths go through `join()` over the surviving list, never a fold into a blank
    `FlowFacts()`.
    """
    owns_no_heap: frozenset[LocalId] = frozenset()
    # (name, storage): the views that hold an address of the frame (`frame_storage.py`). A
    # rebind of a view reads no other view that a round can rebind: rule S9 freezes it. So
    # one discovery round finds each entry.
    frame_views: tuple = ()
    # The locals that a consuming use took on some path, with no rebind after it. No check
    # reads it as a move state (the check of a move is on SLIR): a marked whole local in it
    # gets no CE2446, and a `nom` iterator parameter in it has no loan (`went_on`).
    taken: frozenset[LocalId] = frozenset()

    def __or__(self, other: "FlowFacts") -> "FlowFacts":
        """Join two paths: intersection for permission, union for the frame views."""
        return FlowFacts(
            owns_no_heap=self.owns_no_heap & other.owns_no_heap,
            frame_views=_union_by_name(self.frame_views, other.frame_views),
            taken=self.taken | other.taken,
        )

    def without(self, names: frozenset[LocalId]) -> "FlowFacts":
        """Drop every fact about `names`: bindings a loop RE-CREATES on each pass (#548)."""
        if not names:
            return self
        return FlowFacts(
            owns_no_heap=self.owns_no_heap - names,
            frame_views=tuple(e for e in self.frame_views if e[0] not in names),
            taken=self.taken - names,
        )

    @staticmethod
    def join(paths: list["FlowFacts"]) -> "FlowFacts":
        """Join every surviving path of a branch."""
        if not paths:
            return FlowFacts()
        result = paths[0]
        for facts in paths[1:]:
            result = result | facts
        return result


def _union_by_name(first: tuple, second: tuple) -> tuple:
    """The entries of both paths, one per name; the first path's entry wins."""
    seen = {entry[0] for entry in first}
    return first + tuple(entry for entry in second if entry[0] not in seen)


@dataclass
class LoopFrame:
    """The paths that leave one round of a loop body early (#993).

    A `continue` path goes to the back edge; a `break` path goes to the code after the
    loop and never to the next round.
    """
    breaks: list[FlowFacts] = field(default_factory=list)
    continues: list[FlowFacts] = field(default_factory=list)


def snapshot_flow(checker: 'BorrowChecker') -> FlowFacts:
    """Every path-sensitive fact (for branch and loop control-flow joins)."""
    states = checker.borrow_state.items()
    return FlowFacts(
        owns_no_heap=frozenset(n for n, s in states if s.owns_no_heap),
        frame_views=tuple((n, s.frame_view) for n, s in states if s.frame_view is not None),
        taken=frozenset(n for n, s in states if s.taken),
    )


def restore_flow(checker: 'BorrowChecker', facts: FlowFacts) -> None:
    """Set every path-sensitive flag to exactly what `facts` says."""
    frame_views = dict(facts.frame_views)
    for name, state in checker.borrow_state.items():
        state.owns_no_heap = name in facts.owns_no_heap
        state.taken = name in facts.taken
        state.frame_view = frame_views.get(name)
