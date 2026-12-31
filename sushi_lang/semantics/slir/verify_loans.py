"""The rule "a loan of each view" of the SLIR verifier (docs/design/ir.md 8.6, 8.13).

The check of a view (`borrowck/views.py`) reads the loans that the lowering wrote. A view
with no loan is silent there, so this rule refuses it. A VIEW here is one of:

- a view local (`SlirLocal.view`): a `let` of a borrowed value, a binder, a slice, the answer
  of a call with a `peek` return, a temporary that reads a place where it is;
- an address local (`address_locals`): a `peek` or `poke` binding or binder;
- a lent iterator: a local that a lent producer writes, a local with a region that is not a
  `spine` one, and a local that takes or clones the value of a lent iterator, a `Result` or a
  `Maybe` around it included.

A statement that gives a view its value has SOURCES (`sources`): the places that the value
reads. A `BeginBorrow` of the view, before the write or between the write and the first read,
names an owner of each source. A source that is a view local has the loans of each region that
reaches the statement, on each path, the back edges of a loop included: the region names each
of them, itself or through a view (`_covered`). A source with no owner in the function has a row in
`NO_OWNER`. The answer of a step of a walk has no region: the region of each binder names the
iterator or the map.

A call of a function that has an iterator as its answer and no region is not judged: SLIR
does not say whether such an iterator owns its storage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Iterable, Mapping, Optional, TypeAlias

from sushi_lang.semantics.generics.iterators import holds_an_iterator
from sushi_lang.semantics.method_effects import maps_a_wrapper, steps_a_cursor
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.borrowck.liveness import uses, written_through_address
from sushi_lang.semantics.slir.borrowck.touches import address_defs, makes_an_address
from sushi_lang.semantics.slir.function import address_locals
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.printer import show
from sushi_lang.semantics.slir.rows import none, nothing, row_of
from sushi_lang.semantics.slir.terminators import successors
from sushi_lang.semantics.slir.verify_rules import VIEW_LOAN
from sushi_lang.semantics.typesys import IteratorType, deref_type

if TYPE_CHECKING:
    from sushi_lang.semantics.slir.verify import Check

_Write: TypeAlias = st.Assign | st.Call


@dataclass(frozen=True, slots=True)
class _Value:
    """The value of a view on one path. `region` is a region that waits for its write,
    `lost` the write whose value has no loan yet, and `held` the region that names the owners
    of the value: each is an index into `_Loans.nodes`."""
    region: Optional[int] = None
    lost: Optional[int] = None
    held: Optional[int] = None


_KNOWN = frozenset({_Value()})
_Values: TypeAlias = dict[LocalId, frozenset[_Value]]


@dataclass(slots=True)
class _Loans:
    """The facts of one function: its views, and the writes and the regions of each local."""
    check: Check
    addresses: frozenset[LocalId]
    lent: set[LocalId] = field(default_factory=set)
    views: set[LocalId] = field(default_factory=set)
    #: Each local that an owner is read through and that is no view: the address of a slot,
    #: and the answer of a step of a walk.
    passed: set[LocalId] = field(default_factory=set)
    writes: dict[LocalId, list[_Write]] = field(default_factory=dict)
    regions: dict[LocalId, list[st.BeginBorrow]] = field(default_factory=dict)
    nodes: list[st.SlirStatement] = field(default_factory=list)
    index: dict[int, int] = field(default_factory=dict)

    def number(self, node: st.SlirStatement) -> int:
        if id(node) not in self.index:
            self.index[id(node)] = len(self.nodes)
            self.nodes.append(node)
        return self.index[id(node)]


def check_loans(check: Check) -> None:
    """CE0158 at the first value of a view that a statement reads and that has no loan."""
    facts = _facts_of(check)
    if not facts.views:
        return
    function = check.function
    at_top: dict[BlockId, _Values] = {function.entry: {}}
    work = [function.entry]
    while work:
        block = check.blocks[work.pop()]
        values = dict(at_top[block.id])
        for node in (*block.statements, block.terminator):
            _read(facts, values, node)
            row_of(LOANS, node, "after")(facts, values, node)
        for target in successors(block.terminator):
            known = at_top.get(target)
            met = values if known is None else {
                view: known.get(view, _KNOWN) | values.get(view, _KNOWN)
                for view in known.keys() | values.keys()}
            if met != known:
                at_top[target] = dict(met)
                work.append(target)


# -- the views of a function ----------------------------------------------------------------


def _facts_of(check: Check) -> _Loans:
    function = check.function
    facts = _Loans(check, address_locals(function))
    slots = {local for local, _ in address_defs(function).values()} - facts.addresses
    for block in function.blocks:
        for stmt in block.statements:
            if isinstance(stmt, st.BeginBorrow):
                facts.regions.setdefault(stmt.view, []).append(stmt)
            elif isinstance(stmt, (st.Assign, st.Call)):
                view = _given(facts, stmt)
                if view is not None:
                    facts.writes.setdefault(view, []).append(stmt)
    named = {local.id for local in function.locals if local.view} | facts.addresses
    facts.lent = {local for local, regions in facts.regions.items()
                  if local not in named and any(not region.spine for region in regions)}
    known = -1
    while len(facts.lent) != known:
        known = len(facts.lent)
        facts.lent.update(local for local, writes in facts.writes.items()
                          if local not in named and any(_lends(facts, stmt) for stmt in writes))
    facts.views = named | facts.lent
    facts.passed = slots | {local for local, writes in facts.writes.items()
                                  if any(_steps(facts, stmt) for stmt in writes)}
    return facts


def _given(facts: _Loans, stmt: _Write) -> Optional[LocalId]:
    """The local that `stmt` gives a value. A write through an address local gives it none."""
    place = st.written_place(stmt)
    if not isinstance(place, p.Local) or (
            place.id in facts.addresses and not makes_an_address(stmt)):
        return None
    return place.id


def _lends(facts: _Loans, stmt: _Write) -> bool:
    """Whether the value of `stmt` is a lent iterator, or holds one: a producer or a clone of
    one, or a value that takes one. A method of a `Result` or a `Maybe` that takes one gives
    it back in an answer whose type holds an iterator (`map_err`)."""
    if isinstance(stmt, st.Call):
        view = _given(facts, stmt)
        return (view is not None and isinstance(stmt.callee, st.Builtin)
                and isinstance(stmt.callee.method, BuiltinMethod)
                and maps_a_wrapper(stmt.callee.method) and holds_an_iterator(facts.check.type_of(view))
                and any(isinstance(part, p.Move) and _root(part.place) in facts.lent
                        for part, _ in stmt.args))
    value = stmt.rvalue
    if _lent_producer(value):
        return True
    if isinstance(value, r.Clone):
        return isinstance(value.operand, p.Copy) and _root(value.operand.place) in facts.lent
    return any(isinstance(part, p.Move) and _root(part.place) in facts.lent
               for part in r.operands_of(value))


def _lent_producer(value: r.Rvalue) -> bool:
    return (isinstance(value, r.Aggregate) and isinstance(value.kind, r.AggIterator)
            and getattr(value.kind.source, "lent", False)
            and any(isinstance(part, p.Copy) for part in value.parts))


def _root(place: p.Place) -> Optional[LocalId]:
    root = p.root_of(place)
    return root.id if isinstance(root, p.Local) else None


# -- one path ---------------------------------------------------------------------------------


def _read(facts: _Loans, values: _Values, node: st.SlirStatement | tm.SlirTerminator) -> None:
    through = written_through_address(node, facts.addresses)
    for local in (*uses(node), *(() if through is None else (through,))):
        for value in values.get(local, ()):
            if value.lost is not None:
                stmt = facts.nodes[value.lost]
                facts.check.fail(VIEW_LOAN, f"{show(stmt)} gives a view a value, no region "
                                            f"names its owner, and a later statement reads it",
                                 stmt.span)


def _writes(facts: _Loans, values: _Values, stmt: _Write) -> None:
    view = _given(facts, stmt)
    if view is None or view not in facts.views:
        return
    if (view in facts.lent and not _lends(facts, stmt) or _steps(facts, stmt)
            or all(_has_no_owner(facts, view, source) for source in sources(facts, stmt))):
        values[view] = _KNOWN
        return
    after = set()
    for value in values.get(view, _KNOWN):
        if value.region is None:
            after.add(_Value(lost=facts.number(stmt)))
        else:
            _names_each_source(facts, values, stmt, value.region)
            after.add(_Value(held=value.region))
    values[view] = frozenset(after)


def _begins(facts: _Loans, values: _Values, region: st.BeginBorrow) -> None:
    if region.view not in facts.views:
        return
    at = facts.number(region)
    after = set()
    for value in values.get(region.view, _KNOWN):
        if value.lost is None:
            after.add(_Value(region=at))
            continue
        stmt = facts.nodes[value.lost]
        assert isinstance(stmt, (st.Assign, st.Call))
        _names_each_source(facts, values, stmt, at)
        after.add(_Value(held=at))
    values[region.view] = frozenset(after)


def _ends(_facts: _Loans, values: _Values, marker: st.StorageLive | st.StorageDead) -> None:
    values.pop(marker.local, None)


#: The row of each class in the dataflow of the rule: what it does to the value of a view.
LOANS: Mapping[type, Callable[..., None]] = {
    st.Assign: _writes, st.Call: _writes, st.BeginBorrow: _begins,
    st.StorageLive: _ends, st.StorageDead: _ends, st.Drop: none, st.DropIfSet: none,
    tm.Goto: none, tm.SwitchInt: none, tm.Choice: none, tm.Return: none, tm.Trap: none,
    tm.Unreachable: none,
}


def _names_each_source(facts: _Loans, values: _Values, stmt: _Write, at: int) -> None:
    """The region at `at` names an owner of each source of `stmt`, and covers each loan that
    a source which is a view local has on a path to here. The loan rows of `borrow`
    name no temporary, so a temporary beside the owner that the region names has no loan."""
    region = facts.nodes[at]
    assert isinstance(region, st.BeginBorrow)
    loans = {_key(p.root_of(loan)) for loan in region.loans}
    for source in sources(facts, stmt):
        if not loans & _behind(facts, source).keys() and not _has_no_owner(facts, None, source):
            facts.check.fail(VIEW_LOAN, f"{show(region)} names no owner of {show(source)}, "
                                        f"which {show(stmt)} reads", stmt.span)
        named = _with_views(facts, values, region.loans)
        for loan in _loans_of(facts, values, p.root_of(source)):
            if not _covered(facts, values, loan, named):
                facts.check.fail(VIEW_LOAN, f"{show(region)} does not name {show(loan)}, a loan "
                                            f"of {show(source)} on a path to {show(stmt)}",
                                 stmt.span)


def _loans_of(facts: _Loans, values: _Values, root: p.Place) -> list[p.Place]:
    """The loans of each region that reaches here for the view local or the address local
    `root`; none for any other root."""
    if not isinstance(root, p.Local) or not (
            facts.check.function.locals[root.id.index].view or root.id in facts.addresses):
        return []
    regions = (facts.nodes[at] for value in values.get(root.id, ())
               for at in (value.held, value.region) if at is not None)
    return list(dict.fromkeys(loan for region in regions if isinstance(region, st.BeginBorrow)
                              for loan in region.loans))


def _with_views(facts: _Loans, values: _Values, loans: Iterable[p.Place]) -> set[p.Place]:
    """`loans`, and the loans of each view that they name, as the check of a view reads them."""
    found: set[p.Place] = set()
    work = list(loans)
    while work:
        loan = work.pop()
        if loan not in found:
            found.add(loan)
            work += _loans_of(facts, values, p.root_of(loan))
    return found


def _covered(facts: _Loans, values: _Values, loan: p.Place, named: set[p.Place]) -> bool:
    """Whether `named` holds `loan`, a place that `loan` is a part of, or each loan of the
    view that `loan` names. An owner with a row of `NO_OWNER` needs no loan."""
    seen: set[p.Place] = set()
    work = [loan]
    while work:
        each = work.pop()
        if each in seen or not named.isdisjoint(p.with_bases(each)):
            continue
        seen.add(each)
        behind = _loans_of(facts, values, p.root_of(each))
        if not behind and not _has_no_owner(facts, None, each):
            return False
        work += behind
    return True


# -- the sources of a value -------------------------------------------------------------------


def sources(facts: _Loans, stmt: _Write) -> list[p.Place]:
    """The places that the value of a view reads after `stmt`."""
    node = stmt.rvalue if isinstance(stmt, st.Assign) else stmt.callee
    return list(row_of(SOURCES, node, "sources")(facts, node, stmt))


def _of_operand(facts: _Loans, node: r.Use | r.Clone, _: _Write) -> Iterable[p.Place]:
    return _taken_or_read(facts, (node.operand,))


def _of_an_aggregate(facts: _Loans, node: r.Aggregate, _: _Write) -> Iterable[p.Place]:
    """Each part that a lent producer reads, and each lent iterator that the value takes."""
    lent = _lent_producer(node)
    return _taken_or_read(facts, [part for part in node.parts
                                  if lent or not isinstance(part, p.Copy)])


def _of_a_place(_facts: _Loans, node: r.Slice | r.Ref, _: _Write) -> Iterable[p.Place]:
    return (node.place,)


def _of_a_direct_call(facts: _Loans, _: st.Direct, call: st.Call) -> Iterable[p.Place]:
    """The answer of a `peek` return is a view of each argument that owns
    (docs/design/borrow-model.md, S10h)."""
    return _taken_or_read(facts, [
        operand for operand, _ in call.args
        if not isinstance(operand, p.Copy) or facts.check.owns(operand.place, call.span)])


def _of_a_builtin(facts: _Loans, _: st.Builtin, call: st.Call) -> Iterable[p.Place]:
    """The answer of a built-in method is a view of its receiver."""
    return _taken_or_read(facts, [operand for operand, _ in call.args[:1]])


def _of_a_value(facts: _Loans, callee: st.Indirect, _: st.Call) -> Iterable[p.Place]:
    return _taken_or_read(facts, (callee.operand,))


def _taken_or_read(facts: _Loans, operands: Iterable[p.Operand]) -> list[p.Place]:
    """The place of each `Copy`, and of each `Move` of a lent iterator. A `Move` of another
    value gives it to the reader, and an iterator that a parameter brings in walks storage
    of the caller."""
    return [operand.place for operand in operands
            if isinstance(operand, p.Copy)
            or isinstance(operand, p.Move) and _root(operand.place) in facts.lent]


#: The row of each class of a value in `sources`: an rvalue, or the callee of a call.
SOURCES: Mapping[type, Callable[..., Iterable[p.Place]]] = {
    r.Use: _of_operand, r.Clone: _of_operand, r.Aggregate: _of_an_aggregate,
    r.Slice: _of_a_place, r.Ref: _of_a_place,
    r.Binary: nothing, r.Unary: nothing, r.Cast: nothing, r.Discriminant: nothing,
    r.Len: nothing, r.CharRange: nothing, r.CharDecode: nothing,
    st.Direct: _of_a_direct_call, st.Builtin: _of_a_builtin, st.Indirect: _of_a_value,
}


def _steps(facts: _Loans, stmt: _Write) -> bool:
    """Whether `stmt` is the step of a walk (`foreach`)."""
    if not isinstance(stmt, st.Call):
        return False
    if isinstance(stmt.callee, st.Indirect):
        held = facts.check.operand_type(stmt.callee.operand, stmt.span)
        return held is not None and isinstance(deref_type(held), IteratorType)
    return (isinstance(stmt.callee, st.Builtin)
            and isinstance(stmt.callee.method, BuiltinMethod)
            and steps_a_cursor(stmt.callee.method))


# -- the owners behind a source ----------------------------------------------------------------


def _key(root: p.Place) -> p.Place | str:
    return root.symbol if isinstance(root, p.Global) else root


def _behind(facts: _Loans, source: p.Place) -> dict[p.Place | str, bool]:
    """The root of `source`, and each root behind a view, the address of a slot or the answer
    of a step, on the way to its owners. True for an owner."""
    found: dict[p.Place | str, bool] = {}
    work = [p.root_of(source)]
    while work:
        root = work.pop()
        if _key(root) in found:
            continue
        reads = isinstance(root, p.Local) and (root.id in facts.views or root.id in facts.passed)
        found[_key(root)] = not reads
        if isinstance(root, p.Local) and reads:
            work += [p.root_of(place) for stmt in facts.writes.get(root.id, ())
                     for place in sources(facts, stmt)]
            work += [p.root_of(loan) for region in facts.regions.get(root.id, ())
                     for loan in region.loans]
    return found


@dataclass(frozen=True, slots=True)
class NoOwner:
    """A reason why an owner behind a view needs no loan. `holds` gets the view, or None for
    one that has a region over another owner, and the owner."""
    name: str
    reason: str
    holds: Callable[[_Loans, Optional[LocalId], p.Place | str], bool]


def _nameless(facts: _Loans, owner: p.Place | str) -> Optional[LocalId]:
    """The local of `owner` when it has no source name."""
    if isinstance(owner, p.Local) and facts.check.function.locals[owner.id.index].name is None:
        return owner.id
    return None


def _constant(facts: _Loans, _: Optional[LocalId], owner: p.Place | str) -> bool:
    if isinstance(owner, p.Static):
        return True
    local = _nameless(facts, owner)
    writes = facts.writes.get(local, []) if local is not None else []
    return bool(writes) and all(
        isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Use)
        and isinstance(stmt.rvalue.operand, p.Const) for stmt in writes)


def _temporary(facts: _Loans, view: Optional[LocalId], owner: p.Place | str) -> bool:
    """A view local with a source name keeps its temporary in a hidden owner local of the
    block, and its region names that local."""
    return _nameless(facts, owner) is not None and (
        view is None or view in facts.lent
        or facts.check.function.locals[view.index].name is None)


def _answered_iterator(facts: _Loans, _: Optional[LocalId], owner: p.Place | str) -> bool:
    if not isinstance(owner, p.Local) or owner.id in facts.check.conventions:
        return False
    writes = facts.writes.get(owner.id, [])
    return (bool(writes) and isinstance(facts.check.type_of(owner.id), IteratorType)
            and all(isinstance(stmt, st.Call) and isinstance(stmt.callee, st.Direct)
                    and not sources(facts, stmt) for stmt in writes))


#: Each reason why an owner behind a view has no loan.
NO_OWNER: tuple[NoOwner, ...] = (
    NoOwner("constant", "the storage of a constant lives for the whole program, and no "
                        "statement changes it", _constant),
    NoOwner("temporary", "no source name reaches a temporary, so no statement changes it "
                         "while a view reads it", _temporary),
    NoOwner("answered iterator", "the iterator that a call with no owner argument answers "
                                 "walks a constant, or storage of its own that SLIR does not "
                                 "tell apart", _answered_iterator),
)


def _has_no_owner(facts: _Loans, view: Optional[LocalId], source: p.Place) -> bool:
    """Whether each owner behind `source` has a row of `NO_OWNER`."""
    return all(any(row.holds(facts, view, owner) for row in NO_OWNER)
               for owner, owns in _behind(facts, source).items() if owns)
