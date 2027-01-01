"""Drop placement: the one home of the drops that SHIR-to-SLIR lowering writes (docs/design/ir.md 8.10).

`DropPlacement` keeps the scopes of one function and the state of each local in them.
Lowering tells it what happens along its walk: a parameter, a block, the statement whose
temporaries it makes, the declaration of a local (in its block) or of a temporary (in its
statement), a move (from a `move` row of `borrow`, or a temporary that lowering moves),
a rebind, and the join of the paths that meet at a block. It answers with the statements
that a scope exit, a jump or a rebind needs. ONE method, `_exit`, places the statements
of every exit: for each local of the scopes that the path leaves, the newest declaration
first, its drop, then the `StorageDead` of its flag, then its own `StorageDead`. A function
exit then drops each `Owned` parameter that owns, and each `Guaranteed` one that a rebind
gave a value of its own: such a parameter starts moved, because it holds the value of the
caller (rule 5). An `InGuaranteed` parameter never drops. The old value of a rebind drops
when it may be live (rule 6), and the old value of an owning field or element at its write
always drops, as does each owning part that a take leaves behind. A rebind through an
owning address local drops the old value at its address (rule 8).

The state of a local is live, moved or unknown. A move marks it moved, and a declaration or
a rebind marks it live. A join keeps a state that every path gives; a local whose state
differs between the paths becomes unknown, and it must have a drop flag (rule 4). The
state decides the drop: a live local gets `Drop`, a moved local nothing, an unknown local
`DropIfSet` with its flag (rule 3). The flag of a local is set `true` after its declaration
and at each rebind, and `false` after each move; the write of `false` waits in `_pending`
until lowering flushes it at the end of the statement or before a jump (L13).
Gate: `tests/unit/test_slir_drop_placement_is_one.py` (no other module builds a `Drop`).

The path state holds the borrow regions too (ir.md 8.6): each view local, address local or
lent iterator of the open scopes whose region began, with the `BorrowId` and the loans of
its region. No statement ends a region: the check of a view reads where a region ends from
the reads of its local (`liveness.py`). An exit of a scope forgets the regions of its
locals.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Optional, Sequence

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.ids import BorrowId, LocalId
from sushi_lang.semantics.typesys import BorrowMode

_LIVE, _MOVED, _UNKNOWN = "live", "moved", "unknown"


@dataclass(slots=True)
class _Scope:
    """A block, or a statement and its temporaries; the locals in declaration order."""
    statement: bool
    locals: list[LocalId] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class OpenRegion:
    """The borrow region of a local of an open scope: its `BorrowId`, and its loans (the
    field place of each owner)."""
    view: LocalId
    id: BorrowId
    owners: tuple[p.Place, ...] = ()


@dataclass(frozen=True, slots=True)
class FlowState:
    """The state of the locals on one path: the moved ones and the unknown ones, and the
    open borrow regions."""
    moved: frozenset[LocalId]
    unknown: frozenset[LocalId]
    regions: tuple[OpenRegion, ...] = ()

    def of(self, local: LocalId) -> str:
        if local in self.moved:
            return _MOVED
        return _UNKNOWN if local in self.unknown else _LIVE

    def changed_by(self, states: Sequence[FlowState],
                   among: Sequence[LocalId]) -> tuple[LocalId, ...]:
        """The locals of `among` whose state here (a loop header) is exact and that a path
        of `states` (a back edge) brings with another state."""
        return tuple(local for local in among if self.of(local) != _UNKNOWN
                     and any(state.of(local) != self.of(local) for state in states))

    def loans_added_by(self, states: Sequence[FlowState]) -> tuple[tuple[LocalId, p.Place], ...]:
        """Each loan that a path of `states` (a back edge) brings to the region of a view and
        that the region does not have here (a loop header), with the view."""
        here = {(region.view, owner) for region in self.regions for owner in region.owners}
        return tuple(dict.fromkeys(
            (region.view, owner) for state in states for region in state.regions
            for owner in region.owners if (region.view, owner) not in here))


@dataclass(slots=True)
class DropPlacement:
    """The scopes of one function, the newest last, and the state of each local."""
    _scopes: list[_Scope] = field(default_factory=list)
    _owning: set[LocalId] = field(default_factory=set)
    _moved: set[LocalId] = field(default_factory=set)
    _unknown: set[LocalId] = field(default_factory=set)
    _flags: dict[LocalId, LocalId] = field(default_factory=dict)
    _pending: dict[LocalId, Span] = field(default_factory=dict)
    _owning_params: list[LocalId] = field(default_factory=list)
    _borrowed: set[LocalId] = field(default_factory=set)
    _never_moved: set[LocalId] = field(default_factory=set)
    _addresses: set[LocalId] = field(default_factory=set)
    _owning_addresses: set[LocalId] = field(default_factory=set)
    _open: list[OpenRegion] = field(default_factory=list)
    _borrows: int = 0

    def parameter(self, local: LocalId, convention: Convention, owning: bool) -> None:
        """A parameter: an `Owned` one is an owning local of the function (L15). A
        `Guaranteed` one that owns holds the value of the caller, so it starts moved, and a
        rebind gives it a value of its own (rule 5). An `InGuaranteed` one is a view."""
        if owning:
            self._owning.add(local)
        if not convention.consumes:
            self._never_moved.add(local)
        if convention is Convention.IN_GUARANTEED:
            self._borrowed.add(local)
        elif owning and convention in (Convention.OWNED, Convention.GUARANTEED):
            self._owning_params.append(local)
            if convention is Convention.GUARANTEED:
                self._moved.add(local)

    def flag(self, local: LocalId, flag: LocalId) -> None:
        """`flag` is the drop flag of `local` (rule 4)."""
        self._flags[local] = flag

    def open_scope(self) -> None:
        """A block."""
        self._scopes.append(_Scope(statement=False))

    def open_statement(self) -> None:
        """A statement, or a part of one: its temporaries die at its end (L12)."""
        self._scopes.append(_Scope(statement=True))

    def declare(self, local: LocalId, owning: bool, beside: Optional[LocalId] = None) -> None:
        """A local of the newest block, or of the block that holds `beside`. It holds its
        value: it is live."""
        blocks = [scope for scope in self._scopes if not scope.statement
                  and (beside is None or beside in scope.locals)]
        if not blocks:
            er.raise_internal_error("CE0000", detail="a SLIR local outside every block")
        self._add(blocks[-1], local, owning)

    def address(self, local: LocalId, owning: bool) -> None:
        """An address local of the newest block (ir.md 8.2): its storage is the place of
        another value, so it never drops at an exit and never moves (rule 8). A rebind
        through it drops the old value at its address when its type owns."""
        self.declare(local, False)
        self._addresses.add(local)
        self._never_moved.add(local)
        if owning:
            self._owning_addresses.add(local)

    def temporary_address(self, local: LocalId) -> None:
        """An address local of the statement that lowering is in. Nothing is rebound through
        it."""
        self.temporary(local, False)
        self._addresses.add(local)
        self._never_moved.add(local)

    def is_address(self, local: LocalId) -> bool:
        return local in self._addresses

    def temporary(self, local: LocalId, owning: bool) -> None:
        """A temporary of the statement that lowering is in. It is live."""
        if not self._scopes or not self._scopes[-1].statement:
            er.raise_internal_error("CE0000", detail="a SLIR temporary outside every statement")
        self._add(self._scopes[-1], local, owning)

    def is_temporary(self, local: LocalId) -> bool:
        """Whether the storage of `local` ends with a statement that lowering is in."""
        return any(scope.statement and local in scope.locals for scope in self._scopes)

    def detach(self, local: LocalId) -> None:
        """`local` leaves the newest scope: from here on lowering ends its storage itself
        (a condition local, at the top of each block that its switch goes to)."""
        self._scopes[-1].locals.remove(local)

    def ends_at_close(self, local: LocalId) -> bool:
        """Whether the end of the newest scope ends the storage of `local`."""
        return bool(self._scopes) and local in self._scopes[-1].locals

    def _add(self, scope: _Scope, local: LocalId, owning: bool) -> None:
        scope.locals.append(local)
        if owning:
            self._owning.add(local)

    def move(self, local: LocalId, span: Span) -> None:
        """A move out of `local`. A move of a parameter that the function does not own is an
        internal error: `borrow` refuses it, and such a body does not lower. A second move,
        or a move of a local that may be moved, changes no state: it is a use after a move,
        which the check of a move reports (`borrowck/moves.py`, CE2405), and the function
        then goes to no verifier."""
        if local in self._never_moved:
            er.raise_internal_error(
                "CE0000", span=span,
                detail=f"SLIR lowering moves the parameter _{local.index}, which the function "
                       f"does not own")
        if local in self._moved or local in self._unknown:
            return
        self._moved.add(local)
        if local in self._flags:
            self._pending[local] = span

    def holds_live_value(self, local: LocalId) -> bool:
        """Whether a write to `local` may drop its old value first (rule 6)."""
        return local in self._owning_addresses or (local in self._owning
                                                   and local not in self._moved)

    def is_lent(self, place: p.Place) -> bool:
        """Whether an open region has an owner that overlaps `place`: a write of `place`
        changes that owner, so a new value that reads the view goes into a temporary before
        the store (ir.md 8.10, rule 6)."""
        return any(p.overlaps(place, owner) for region in self._open for owner in region.owners)

    def holds_own_value(self, local: LocalId) -> bool:
        """Whether `local` holds a value of its own on every path here: a live owning
        local, an `Inout` parameter, or an owning address local (the concat peephole,
        ir.md 8.9)."""
        return local in self._owning_addresses or (
            local in self._owning and local not in self._borrowed
            and local not in self._moved and local not in self._unknown)

    def drop_old_value(self, local: LocalId, span: Span) -> list[st.SlirStatement]:
        """The drop of the old value of a rebind, if it may be live; the new value is live.
        An owning address local drops the old value at its address (rule 8)."""
        if local in self._borrowed and local in self._owning:
            er.raise_internal_error(
                "CE0000", span=span,
                detail=f"SLIR lowering rebinds _{local.index}, a borrow that it does not own")
        if local in self._addresses:
            return [st.Drop(p.Local(local), span)] if local in self._owning_addresses else []
        dropped = self._drop(local, span)
        self._moved.discard(local)
        self._unknown.discard(local)
        self._pending.pop(local, None)
        return dropped

    def drop_on_path(self, local: LocalId, span: Span) -> list[st.SlirStatement]:
        """The drop of the temporary `local` on a path that does not take it (`realise`,
        `err`, a read-through `or_err`): on each path it ends moved."""
        dropped = self._drop(local, span)
        self._moved.add(local)
        return dropped

    def drop_part(self, place: p.Field | p.Index, span: Span) -> list[st.SlirStatement]:
        """The drop of an owning part that holds a value: the old value at the write of an
        owning field or element (rule 6), and each part that a take leaves behind (a field
        take, a `_` of a destructure, ir.md 8.9). The root keeps its state."""
        return [st.Drop(place, span)]

    def drop_global(self, place: p.Global, span: Span) -> list[st.SlirStatement]:
        """The drop of the old value of a `Global` that owns, right before its store at a
        rebind (rule 6). A `Global` always holds a value and has no flag."""
        return [st.Drop(place, span)]

    def drop_step(self, local: LocalId, span: Span) -> st.Drop:
        """The drop of the answer of a step of a walk that holds an owned item, on an edge
        that does not take the item (rule 7)."""
        return st.Drop(p.Local(local), span)

    def _drop(self, local: LocalId, span: Span) -> list[st.SlirStatement]:
        """The drop of `local` by its state: `Drop`, `DropIfSet` or nothing (rule 3)."""
        if local not in self._owning or local in self._moved:
            return []
        if local in self._unknown:
            return [st.DropIfSet(p.Local(local), self._flags[local], span)]
        return [st.Drop(p.Local(local), span)]

    # -- drop flags (rule 4, L13) --------------------------------------------------------

    def flag_declared(self, local: LocalId, span: Span) -> list[st.SlirStatement]:
        """After the statement that declares `local`: its flag is live, and `true`, but
        `false` for a parameter that holds the value of the caller (rule 4)."""
        flag = self._flags.get(local)
        if flag is None:
            return []
        return [st.StorageLive(flag, span), _set(flag, local not in self._moved, span)]

    def flag_stored(self, local: LocalId, span: Span) -> list[st.SlirStatement]:
        """After the store of a rebind: the flag of `local` is `true` again."""
        flag = self._flags.get(local)
        return [] if flag is None else [_set(flag, True, span)]

    def flush(self) -> list[st.SlirStatement]:
        """The `false` writes of the flags of the locals moved since the last flush."""
        writes: list[st.SlirStatement] = [
            _set(self._flags[local], False, span)
            for local, span in self._pending.items() if local in self._moved]
        self._pending.clear()
        return writes

    # -- paths and joins -----------------------------------------------------------------

    def state(self) -> FlowState:
        """The state of the locals on the path that lowering is on."""
        return FlowState(frozenset(self._moved), frozenset(self._unknown), tuple(self._open))

    def restore(self, state: FlowState) -> None:
        """Go on along another path, from a state that `state` took."""
        self._moved = set(state.moved)
        self._unknown = set(state.unknown)
        self._open = list(state.regions)
        self._pending.clear()

    def in_scope(self) -> tuple[LocalId, ...]:
        """The owning locals that a join compares: each parameter that can own its value
        and each owning local of the open scopes, in declaration order."""
        locals_ = [local for scope in self._scopes for local in scope.locals]
        return tuple(local for local in [*self._owning_params, *locals_] if local in self._owning)

    def join(self, states: Sequence[FlowState], among: Sequence[LocalId]) -> tuple[LocalId, ...]:
        """The state after the paths `states` meet: for each local of `among`, the state
        that every path gives, else unknown. The answer is each local whose states differ
        and that has no flag; it keeps the state of the first path, and lowering must not
        use the output of a walk that met one."""
        self.restore(states[0])
        self._open = list(dict.fromkeys(region for state in states for region in state.regions))
        lacking = []
        for local in among:
            if len({state.of(local) for state in states}) == 1:
                continue
            if local not in self._flags:
                lacking.append(local)
                continue
            self._moved.discard(local)
            self._unknown.add(local)
        return tuple(lacking)

    def mark_unknown(self, local: LocalId) -> None:
        """The state of `local` is not known here (a loop header that a back edge reaches
        with another state)."""
        if local not in self._flags:
            er.raise_internal_error("CE0000",
                                    detail=f"the unknown local _{local.index} has no drop flag")
        self._moved.discard(local)
        self._unknown.add(local)

    # -- borrow regions (ir.md 8.6) ------------------------------------------------------

    def begin_region(self, view: LocalId, owners: Sequence[p.Place], span: Span,
                     mode: BorrowMode = BorrowMode.PEEK,
                     spine: bool = False) -> list[st.SlirStatement]:
        """The region of `view` over the loans `owners`: one `BeginBorrow`, with the mode
        `mode`, and the `spine` mark of a region that reads their length only. A region with
        no loan reads storage that the program keeps: it has none."""
        if not owners:
            return []
        ident = BorrowId(self._borrows)
        self._borrows += 1
        self._open = [region for region in self._open if region.view != view]
        self._open.append(OpenRegion(view, ident, tuple(owners)))
        return [st.BeginBorrow(ident, tuple(owners), mode, view, span, spine)]

    def add_loan(self, view: LocalId, owner: p.Place) -> None:
        """At a loop header: a back edge brings a value of `view` that reads `owner`."""
        at = next((at for at, region in enumerate(self._open) if region.view == view), None)
        if at is None:
            er.raise_internal_error("CE0000", detail=f"a back edge brings a loan to the view "
                                                     f"_{view.index}, which has no region")
        region = self._open[at]
        if owner not in region.owners:
            self._open[at] = replace(region, owners=(*region.owners, owner))

    def open_regions(self) -> tuple[OpenRegion, ...]:
        return tuple(self._open)

    def meet_binders(self, states: Sequence[FlowState], flagged: frozenset[LocalId]) -> bool:
        """The paths `states` of an arm with alternatives meet at its body (ir.md 8.9): each
        path gives the same moved and unknown locals, but the temporaries `flagged` that the
        caller gives a flag. The regions are those of any path, by their ids, and the owners
        of a region are the owners of every path that began it (the parts of a tuple literal
        are two owners; a binder of a constant on one path has no region there). False when
        two paths give two states."""
        first = states[0]
        if any(state.moved - flagged != first.moved - flagged or state.unknown != first.unknown
               for state in states):
            return False
        met: dict[tuple[LocalId, BorrowId], OpenRegion] = {}
        for state in states:
            for region in state.regions:
                known = met.get((region.view, region.id))
                met[(region.view, region.id)] = region if known is None else replace(
                    known, owners=tuple(dict.fromkeys((*known.owners, *region.owners))))
        self._open = list(met.values())
        return True

    def next_region(self) -> int:
        """The count of the region ids that the function has."""
        return self._borrows

    def region_again(self, mark: int) -> None:
        """The next region gets the id `mark` again: each path of an arm with alternatives
        begins the regions of its binders with the same ids (ir.md 8.9)."""
        self._borrows = mark

    # -- exits ---------------------------------------------------------------------------

    def depth(self) -> int:
        """The count of the open scopes: a jump exits each scope after it."""
        return len(self._scopes)

    def exit_to(self, depth: int, span: Span) -> list[st.SlirStatement]:
        """A `break` or a `continue`: the exit of each scope after `depth`, the newest
        first. The scopes stay, because the statements that jump close them."""
        return self._exit(self._scopes[depth:], span)

    def close_scope(self, span: Span) -> list[st.SlirStatement]:
        """The end of the newest scope: the statements of its exit, and the scope goes."""
        statements = self._exit(self._scopes[-1:], span)
        self._scopes.pop()
        return statements

    def leave_scope(self) -> None:
        """The newest scope goes with no statement: the path left it by its own exit."""
        self._scopes.pop()

    def exit_function(self, span: Span) -> list[st.SlirStatement]:
        """A `return`: the exit of every scope, the newest first, then of each parameter
        that can own its value, by its state. The scopes stay, because the statement that
        returns closes them."""
        statements = self._exit(self._scopes, span)
        for local in reversed(self._owning_params):
            statements.extend(self._drop(local, span))
            if local in self._flags:
                statements.append(st.StorageDead(self._flags[local], span))
        return statements

    def _exit(self, scopes: list[_Scope], span: Span) -> list[st.SlirStatement]:
        """The exit of the scopes `scopes`: each local, the newest declaration first, gets
        its drop by its state, then the `StorageDead` of its flag, then its own (rules 1 to
        4). The regions of the locals are forgotten."""
        leaving = {local for scope in scopes for local in scope.locals}
        self._open = [region for region in self._open if region.view not in leaving]
        statements: list[st.SlirStatement] = []
        for scope in reversed(scopes):
            origin = (st.ChangeOrigin.STATEMENT_END if scope.statement
                      else st.ChangeOrigin.SCOPE_END)
            for local in reversed(scope.locals):
                statements.extend(with_origin(self._drop(local, span), origin))
                flag = self._flags.get(local)
                if flag is not None:
                    statements.append(st.StorageDead(flag, span))
                statements.append(st.StorageDead(local, span))
        return statements


def with_origin(statements: list[st.SlirStatement],
                origin: st.ChangeOrigin) -> list[st.SlirStatement]:
    """`statements`, each drop with the source form `origin` (for the text of a diagnostic)."""
    return [replace(stmt, origin=origin) if isinstance(stmt, (st.Drop, st.DropIfSet)) else stmt
            for stmt in statements]


def _set(flag: LocalId, value: bool, span: Span) -> st.Assign:
    return st.Assign(p.Local(flag), r.Use(p.Const(k.Bool(value))), span)

