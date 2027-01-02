"""SHIR to SLIR: the SLIR stage and the lowering of one body (docs/design/ir.md 8.2, 8.9, 8.10).

`SlirStage` is the stage of one unit, after `borrow`. The borrow pass gives it each body
that it finished with no error, with the tables that typecheck read the body in; a template
check lowers to a check-only function, with its name as its symbol, and its lambdas are
check-only too (ir.md 4.3, 8.2). The stage lowers no initializer body of a constant or a
`var`: the global takes the value of the constant evaluator (ir.md 8.2). `lower_function`
makes the `SlirFunction` of the body from the body and its side tables. A construct that the
lowering does not handle is an internal error. The verifier (`verify.py`, ir.md 8.13)
checks a body that the lowering finished, and `SlirProgram` keeps it for the emitter
(`backend/slir/`).

The lowering handles the parameters, a `let`, a rebind (`lower_rebind.py`, the concat
peephole included), a call statement, a `return`, an `if`, a `match`, a `while`, a counted
loop over a range and a direct walk (`lower_iterators.py`) with their `break` and
`continue`, an `assert`, over literals, names of constants, locals, the operators, `and` and
`or` as control flow, the construction of an enum variant, of a struct, of a tuple and of an
array, a field read and write, an element read and write with its bounds check, a slice, a
destructure, a call, a function value and its call and a lambda (`lower_closures.py`), an
interpolation, a `??`, a cast and the call of a conversion (`lower_conversions.py`),
`clone`, `expect`, `realise` and `err` (`lower_copies.py`), a borrowed view in a view local
with its region, and a take of an owning value (`lower_takes.py`). The operand of a value is
the answer of `borrow` and the shape of the value alone (ir.md 7.9): a `move` row gives
`Move`; an `adopt` row gives `Copy` of a place, a constant for a literal or a name of a
constant, and `Move` of the temporary of a new value. A value with no row is read with
`Copy`. A literal and a name of a constant take the value that typecheck wrote for them
(ir.md 8.5). A new value goes into the place that takes it (the local of a `let`, `_0`),
else into a temporary of its statement. The store that consumes a `move` operand marks its
local moved, not the place where the operand is built. A `var` is a `Global` place
(`lower_globals.py`). A read of a plain `var` by value goes into a temporary of the
statement first, because any call of the statement can change a `var`; a by-address
argument, a receiver, a value that its statement stores at once and a borrowed read of a
`var` that owns read it where it is. Drop placement (`drops.py`) places every drop, every
flag write and every `StorageDead`, and joins the state of the locals at a join.

A local whose state differs between the paths of a join gets a drop flag right after it
(ir.md 8.10, rule 4), and so does a local whose state at a loop header is not the state
that a back edge brings. The walk finds such a local only at the join, after the point
that must make the flag. In the same way, the region of a view that a loop rebinds has at
the header the loans of each back edge. So a walk records what it finds (`Learned`) and goes
on, and the body is lowered again with what the walks found, until a walk finds nothing new.

The symbol, the unit and the return type of the function are facts of its declaration (ir.md
6.4); the body of an extension method or of a static takes the symbol of the method
(`extension_decl_symbol`), the body of a perk method the perk symbol, and its receiver is
`_1`. The unit is the declaring unit; a function that has none (a lifted lambda) goes into
the module of the unit that holds its body.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Callable, Iterator, Literal, Optional, Sequence, TypeAlias

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Reporter, Span
from sushi_lang.semantics.borrowed_return import answers_address
from sushi_lang.semantics.drop_set import drop_type_names
from sushi_lang.semantics.generics.extension_targets import called_as, copy_name
from sushi_lang.semantics.ownership import Ownership
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.places import NAMED_PLACES, Step, walk_place
from sushi_lang.semantics.generics.iterators import answers_an_iterator, holds_an_iterator
from sushi_lang.semantics.generics.list import TypeTables
from sushi_lang.semantics.overflow_mode import OverflowMode
from sushi_lang.semantics.shir import dispatch
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.nodes import ShirBlock
from sushi_lang.semantics.shir.paths import reached_statements, terminates
from sushi_lang.semantics.shir.body import Initializer, ShirBody, ShirLocal, TemplateCheck
from sushi_lang.semantics.shir.ids import LocalId as ShirLocalId
from sushi_lang.semantics.shir.ids import ShirId
from sushi_lang.semantics.shir.literals import negated_int_literal
from sushi_lang.semantics.shir.typeck import TypeckResults
from sushi_lang.semantics.shir.walk import walk
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import lower_aggregate as agg
from sushi_lang.semantics.slir import lower_arrays as arrays
from sushi_lang.semantics.slir import lower_calls as calls
from sushi_lang.semantics.slir import lower_closures as closures
from sushi_lang.semantics.slir import lower_control as ctl
from sushi_lang.semantics.slir import lower_conversions as conversions
from sushi_lang.semantics.slir import lower_division as division
from sushi_lang.semantics.slir import lower_iterators as iterators
from sushi_lang.semantics.slir import lower_match
from sushi_lang.semantics.slir import lower_globals as globals_
from sushi_lang.semantics.operators import DIVISION_OPS, SHORT_CIRCUIT_OPS
from sushi_lang.semantics.slir import lower_rebind as rebinds
from sushi_lang.semantics.slir import lower_takes as takes
from sushi_lang.semantics.slir import lower_try as tries
from sushi_lang.semantics.slir import lower_views as views
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir import terminators as tm
from sushi_lang.semantics.slir.drops import DropPlacement, FlowState, with_origin
from sushi_lang.semantics.unit_reuse import object_label
from sushi_lang.semantics.slir.function import (
    STAGE, SlirBlock, SlirFunction, SlirLocal, SlirProgram, Walk,
)
from sushi_lang.semantics.slir.ids import BlockId, LocalId
from sushi_lang.semantics.slir.lower_control import LoopFrame
from sushi_lang.semantics.slir.lower_signature import return_type_of, symbol_of
from sushi_lang.semantics.slir.lower_values import (
    BackEdgeLoan, CallValue, Learned, ShortCircuit, Value, ViewValue, holds, moves_of, root_of_move,
    until_stable)
from sushi_lang.semantics.slir.borrowck.destroys import check_destroys
from sushi_lang.semantics.slir.borrowck.moves import check_moves, one_error_per_move
from sushi_lang.semantics.slir.borrowck.report import (
    Asked, by_source_name, of_a_walk, report, report_destroys, report_moves)
from sushi_lang.semantics.slir.borrowck.summary import DestroySummary, Written
from sushi_lang.semantics.slir.borrowck.views import check_views
from sushi_lang.semantics.slir.place_types import runs_a_drop, type_of_place
from sushi_lang.semantics.slir.verify import SlirVerifier
from sushi_lang.semantics.generics.types import TypeParameter
from sushi_lang.semantics.passes.var_changes import VarChangeSummary
from sushi_lang.semantics.typesys import (
    BorrowMode, BuiltinType, ReferenceType, Type, UnknownType, deref_type,
    owns_resource)
from sushi_lang.semantics.unit_symbols import declaring_unit

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.decls import DeclNames
    from sushi_lang.semantics.shir.lowering import BodyTables, LoweredProgram
    from sushi_lang.semantics.tables import SymbolTables

#: The return slot of every function (ir.md 8.2).
RETURN_SLOT = LocalId(0)


@dataclass(frozen=True, slots=True)
class SlirJob:
    """A body that the borrow pass finished, with what its lowering needs: the stage of its
    unit, the tables that typecheck read it in, its file, and the state of the reporter
    of the unit at the body (`Reporter.body_state`)."""
    stage: SlirStage
    decl: object
    body: ShirBody
    tables: SymbolTables
    filename: Optional[str]
    state: tuple


@dataclass(slots=True)
class SlirStage:
    """The SLIR stage of one unit. The borrow pass gives it each body that it finished with
    no error, and the stage queues the body (`queue_body`). The analysis lowers each body
    of the queue after the body passes of the whole program, when the gate lets it
    (`slir/gate.py`)."""
    shir: LoweredProgram
    slir: SlirProgram
    unit: str
    overflow: OverflowMode
    #: The queue of the whole program, which every stage shares.
    queue: list[SlirJob]
    reporter: Optional[Reporter] = None
    verifier: SlirVerifier = field(default_factory=SlirVerifier)
    var_changes: Optional[VarChangeSummary] = None
    #: The changes that the check of a view told, for all the units of the program.
    told: set[tuple[object, ...]] = field(default_factory=set)
    #: The functions whose values the initializers of the program take: the type of the
    #: value, the symbol and the unit, for the destroy summary.
    initial_values: list[tuple[Optional[Type], str, str]] = field(default_factory=list)
    #: The notes of a fault that only a copy has, by its key (`Monomorphizer.asked_by`).
    asked_by: Optional[Callable[[tuple], Sequence[Asked]]] = None

    def queue_body(self, decl: object, body: ShirBody, *, tables: SymbolTables,
                   filename: Optional[str]) -> None:
        """Queue the SHIR body of `decl` for the lowering. An initializer body of a
        constant or a `var` never lowers: the global takes the value of the constant
        evaluator (ir.md 8.2)."""
        if isinstance(body.origin, Initializer):
            self.initial_values.extend((ty, symbol, self.unit)
                                       for ty, symbol in initializer_values(body, self.shir))
            return
        state = self.reporter.body_state() if self.reporter is not None else ()
        self.queue.append(SlirJob(self, decl, body, tables, filename, state))

    def lower_body(self, job: SlirJob) -> SlirFunction:
        """The SLIR of the body of `job`, with the functions cut from its lambdas."""
        return lower_function(job.decl, self.shir.tables_of(job.body), decls=self.shir.decls,
                              name=self.shir.decls.name_of(job.body.fn_id), unit=self.unit,
                              tables=job.tables, drops=drop_type_names(job.tables.perk_impls),
                              label=object_label(job.filename or "<input>"),
                              overflow=self.overflow)

    def check_body(self, job: SlirJob, function: SlirFunction, summary: DestroySummary
                   ) -> None:
        """Check the views and the moves of `function`, the SLIR of `job`, and record it.

        The checks (`borrowck/`) run on the function and on each function cut from its
        lambdas, and report each fault. `summary` holds the whole program, so each body is
        lowered before the first one is checked. A function with a fault is not recorded. The
        verifier checks any other function (ir.md 8.13), and the program keeps it for the
        emitter.
        """
        tables = job.tables
        drops = drop_type_names(tables.perk_impls)
        faulty = False
        for each in (function, *function.lifted):
            destroys = summary.destroys_in(each)
            refused = check_destroys(each, destroys)
            moves = check_moves(each, destroys, runs_a_drop(each, drops))
            faults = by_source_name(each, check_views(
                each, var_changes=_var_rows(each, self.var_changes),
                owns=_owns_place(each, drops),
                type_of=partial(type_of_place, each, tables=TypeTables.of(tables))))
            moves, reads = one_error_per_move(moves, [
                (root.id, fault.change.span,
                 fault.loan_span if of_a_walk(each, fault) else None)
                for fault in faults
                if isinstance(root := p.root_of(fault.change.place), p.Local)])
            if self.reporter is not None:
                asked = self._asked(job) if moves or refused else ()
                report_destroys(self.reporter, each, refused, self.told, asked)
                report_moves(self.reporter, each, moves, self.told, asked,
                             partial(_drop_site, tables), summary.destroyers_in(each))
                report(self.reporter, each, faults, self.told, drops, reads)
            faulty = faulty or bool(faults or moves or refused)
        if faulty:
            return
        for each in (function, *function.lifted):
            self.verifier.verify(each, tables=tables, drops=drops, filename=job.filename)
        self.slir.record(job.body.fn_id, function)

    def _asked(self, job: SlirJob) -> Sequence[Asked]:
        """The notes of a fault in the body of `job`, when it is a copy of a template."""
        key = getattr(job.decl, "instance_key", None)
        return () if key is None or self.asked_by is None else self.asked_by(key)


def _drop_site(tables: SymbolTables, ty: Type) -> tuple[Optional[Span], Optional[str]]:
    """The place and the file of the `drop()` that the program declares for `ty`."""
    name = getattr(ty, "name", "")
    held = next(tables.perk_impls.methods_of(name, name="drop", perk="Drop"), None)
    return (None if held is None else held.method.name_span,
            tables.perk_impls.file_of(name, "Drop"))


def display_name(job: SlirJob) -> Optional[str]:
    """The name of the body of `job` in a diagnostic, when it is a copy: `gen@(i32)`."""
    key = getattr(job.decl, "instance_key", None)
    return None if key is None else copy_name(key)


def written_as(job: SlirJob) -> Optional[Written]:
    """What a call in a template has for the body of `job`, when it is a template."""
    origin = job.body.origin
    return (called_as(origin.template, getattr(job.decl, "name", ""))
            if isinstance(origin, TemplateCheck) else None)


def initializer_values(job_body: ShirBody, shir: LoweredProgram
                       ) -> Iterator[tuple[Optional[Type], str]]:
    """Each function whose value the initializer of a constant or a `var` takes."""
    typeck = shir.typeck_of(job_body)
    for _path, node in walk(job_body.block, "block"):
        if isinstance(node, e.GlobalRef) and typeck.callee_of(node.shir_id) is not None:
            yield typeck.type_of(node.shir_id), closures.value_symbol(node, typeck, shir.decls)


VarRows: TypeAlias = Callable[[st.SlirStatement], tuple[tuple[p.Place, bool], ...]]


def _var_rows(function: SlirFunction, summary: Optional[VarChangeSummary]) -> VarRows:
    """The unit `var`s that a statement of `function` can change: the row of `borrow` that
    the lowering wrote on a call or a user operator, and each `var` that a `Drop` body in the
    type of a dropped value changes (`passes/var_changes.py`). A `var` that no view of the
    function reads has no row: its change is no fault."""
    homes = _viewed_vars(function)

    def rows(node: st.SlirStatement) -> tuple[tuple[p.Place, bool], ...]:
        if isinstance(node, st.Call):
            return node.vars_changed
        if isinstance(node, st.Assign):
            return node.rvalue.vars_changed if isinstance(node.rvalue, r.Binary) else ()
        if (not isinstance(node, (st.Drop, st.DropIfSet)) or summary is None
                or summary.is_empty or not homes):
            return ()
        ty = type_of_place(function, node.place)
        if ty is None:
            return tuple((home, True) for home in homes.values())
        changes = summary.of(summary.drops_of(deref_type(ty)))
        return tuple(dict.fromkeys(
            (views.place_of_steps(homes[change.symbol], homes[change.symbol].ty,
                                  change.steps, elements=True), change.moves_storage)
            for change in changes if change.symbol in homes))
    return rows


def _viewed_vars(function: SlirFunction) -> dict[str, p.Global]:
    """The `Global` of each `var` that a loan of a view, or the place of a `Ref`, names."""
    found: dict[str, p.Global] = {}
    for block in function.blocks:
        for stmt in block.statements:
            places: tuple[p.Place, ...] = ()
            if isinstance(stmt, st.BeginBorrow):
                places = stmt.loans
            elif isinstance(stmt, st.Assign) and isinstance(stmt.rvalue, r.Ref):
                places = (stmt.rvalue.place,)
            for place in places:
                root = p.root_of(place)
                if isinstance(root, p.Global):
                    found.setdefault(root.symbol, root)
    return found


def _owns_place(function: SlirFunction, drops: frozenset[str]) -> Callable[[p.Place], bool]:
    """Whether the value of a place of `function` owns storage: a place whose type SLIR does
    not hold owns it (the worst case)."""
    def owns(place: p.Place) -> bool:
        ty = type_of_place(function, place)
        return ty is None or owns_resource(deref_type(ty), drops)
    return owns


@dataclass(slots=True)
class Block:
    """A block while lowering fills it: its statements, and its terminator at the end."""
    id: BlockId
    statements: list[st.SlirStatement] = field(default_factory=list)
    terminator: Optional[tm.SlirTerminator] = None

    def closed(self) -> SlirBlock:
        if self.terminator is None:
            er.raise_internal_error("CE0000", detail=f"the SLIR block bb{self.id.index} has no "
                                                     f"terminator")
        return SlirBlock(self.id, tuple(self.statements), self.terminator)


#: An edge into a join: the block that jumps to it (None when its terminator names the
#: join already), and the state of the locals on that path.
Arrival: TypeAlias = tuple[Optional[Block], FlowState]


def lower_function(decl: object, answers: BodyTables, *, decls: DeclNames, name: str,
                   unit: str, tables: SymbolTables, drops: frozenset[str],
                   label: str, overflow: OverflowMode = OverflowMode.DEFAULT) -> SlirFunction:
    """The `SlirFunction` of one body that `borrow` finished, from the body and its tables.
    `label` names the file of the body in the position of a trap, and `overflow` is the
    mode of the build.
    """
    body = answers.body
    check_only = isinstance(body.origin, TemplateCheck)
    home = declaring_unit(decl, unit)
    symbol = name if check_only else symbol_of(decl, home, body, tables.perk_impls)
    ret = return_type_of(decl, tables, body)
    borrows = getattr(decl, "borrowed_return", None) is not None
    shir_locals = {local.id: local for local in body.locals}

    def lower_once(learned: Learned) -> tuple[Lowering, tuple[tuple[LocalId, Convention], ...]]:
        lowering = Lowering(answers, decls, drops, shir_locals, learned, label, tables,
                            unit=unit if home is None else home, overflow=overflow)
        lowering.new_local(ret, None, None, view=(borrows and lowering.owns(ret)
                                                  and not answers_an_iterator(ret)),
                           by_address=answers_address(borrows, ret))
        params = lowering.parameters()
        lowering.lower_block(ret)
        return lowering, params

    lowering, params = until_stable(lower_once)
    blocks = tuple(block.closed() for block in lowering.blocks)
    lifted = sorted(lowering.lifted, key=lambda each: each.symbol)
    return SlirFunction(symbol, name, unit if home is None else home, params,
                        tuple(lowering.locals), blocks, blocks[0].id,
                        lifted=tuple(replace(each, check_only=check_only) for each in lifted),
                        check_only=check_only, walks=tuple(lowering.walks),
                        loc=getattr(decl, "name_span", None) or getattr(decl, "loc", None))


@dataclass(slots=True)
class Lowering:
    """The lowering of one body: its SLIR locals, its block and its drop placement."""
    answers: BodyTables
    decls: DeclNames
    drops: frozenset[str]
    shir_locals: dict[ShirLocalId, ShirLocal]
    learned: Learned
    label: str
    tables: SymbolTables
    locals: list[SlirLocal] = field(default_factory=list)
    ids: dict[ShirLocalId, LocalId] = field(default_factory=dict)
    shir_of: dict[LocalId, ShirLocalId] = field(default_factory=dict)
    blocks: list[Block] = field(default_factory=lambda: [Block(BlockId(0))])
    block: Block = field(init=False)
    placement: DropPlacement = field(default_factory=DropPlacement)
    loops: list[LoopFrame] = field(default_factory=list)
    declared: Optional[LocalId] = None
    holder: Optional[ShirId] = None
    # The view local that lowering rebinds now: the storage that its new value reads lives in
    # the block of the local.
    rebound: Optional[LocalId] = None
    # How long the lent iterator that lowering makes now lives: the iterable of a `foreach`, or
    # the value of a `let`. None for an iterator that ends in its own expression.
    iterator_life: Optional[Literal["loop", "block"]] = None
    # The nodes whose temporary a view can hold an address of (`lower_calls.viewed_answer`).
    viewed: set[ShirId] = field(default_factory=set)
    found_flags: set[ShirLocalId] = field(default_factory=set)
    found_unknown: set[tuple[ShirId, ShirLocalId]] = field(default_factory=set)
    found_loans: set[BackEdgeLoan] = field(default_factory=set)
    takes: dict[p.Place, dict[p.Field, Span]] = field(default_factory=dict)
    calls: dict[ShirId, bool] = field(default_factory=dict)
    walk_owners: dict[LocalId, p.Place] = field(default_factory=dict)
    walks: list[Walk] = field(default_factory=list)
    captures: dict[ShirLocalId, p.Capture] = field(default_factory=dict)
    lifted: list[SlirFunction] = field(default_factory=list)
    expression_return: Optional[ShirId] = None
    channel_expression: bool = False
    unit: str = ""
    walked: Optional[ShirBlock] = None
    overflow: OverflowMode = OverflowMode.DEFAULT
    packs: dict[str, ShirLocalId] = field(default_factory=dict)
    # The source form of the store that lowering writes now (`lower_rebind.store_over`).
    store_origin: Optional[st.ChangeOrigin] = None
    # The span of the SHIR statement that lowering is in, for the text of a diagnostic.
    at_statement: Optional[Span] = None

    def __post_init__(self) -> None:
        self.block = self.blocks[0]

    @property
    def typeck(self) -> TypeckResults:
        return self.answers.typeck

    # -- locals --------------------------------------------------------------------------

    def new_local(self, ty: Type, name: Optional[str], loc: Optional[Span],
                  view: bool = False, by_address: bool = False) -> LocalId:
        """The next SLIR local (L4): ids in the order that lowering makes the locals."""
        ident = LocalId(len(self.locals))
        self.locals.append(SlirLocal(ident, ty, name, loc, view, by_address))
        return ident

    def owns(self, ty: Type) -> bool:
        return owns_resource(ty, self.drops)

    def bind(self, local: ShirLocalId, span: Span, view: bool = False) -> tuple[LocalId, Type]:
        """The SLIR local of a parameter or of a `let`, with its type. A value pack of a
        template is no value and has no type in typecheck: its local is a `peek` reference
        to the pack, which owns nothing, because the caller keeps the values."""
        ty = self.typeck.local_type(local)
        if ty is None and local in self.packs.values():
            ty = self.pack_type(local)
        if ty is None:
            er.raise_internal_error("CE0000", span=span, detail="a local with no type reached SLIR")
        shir_local = self.shir_locals.get(local)
        ident = self.new_local(ty, None if shir_local is None else shir_local.name,
                               None if shir_local is None else shir_local.loc, view)
        self.ids[local] = ident
        self.shir_of[ident] = local
        return ident, ty

    def pack_type(self, local: ShirLocalId) -> Type:
        """`peek Ts` for the value pack `...Ts args`: the pack as written. Each `expand`
        binds its own opaque element type, so the pack is no opaque parameter."""
        body = self.answers.body
        written = next(param.ty for param in body.params if param.local == local)
        if not isinstance(body.origin, TemplateCheck) or not isinstance(written, UnknownType):
            er.raise_internal_error("CE0000", detail="a value pack outside a template reached SLIR")
        return ReferenceType(TypeParameter(written.name), BorrowMode.PEEK)

    def give_flag(self, ident: LocalId) -> None:
        """The drop flag of `ident` as the next local, if a walk found that it needs one."""
        if self.shir_of[ident] in self.learned.flags:
            self.placement.flag(ident, self.new_local(BuiltinType.BOOL, None, None))

    def declare_binder(self, local: ShirLocalId, span: Span) -> LocalId:
        """A new local of the block for `local`, with its drop flag when a walk found that it
        needs one and its drop when it owns. The caller writes it."""
        ident, ty = self.bind(local, span)
        owning = self.owns(ty)
        if owning:
            self.give_flag(ident)
        self.placement.declare(ident, owning)
        return ident

    def local_place(self, local: ShirLocalId, span: Span) -> p.Place:
        """The place of a local: a capture in the function of a lambda is `Field(_1, k)`."""
        capture = self.captures.get(local)
        return capture if capture is not None else p.Local(self.local_of(local, span))

    def sibling(self, learned: Learned, block: ShirBlock) -> Lowering:
        """The lowering of the function of a lambda of this body, over the tables of this body."""
        return Lowering(self.answers, self.decls, self.drops, self.shir_locals, learned,
                        self.label, self.tables, unit=self.unit, walked=block)

    def all_learned(self) -> Learned:
        return Learned(self.learned.flags | self.found_flags,
                        self.learned.unknown_at | self.found_unknown,
                        self.learned.loans | self.found_loans)

    def local_of(self, local: ShirLocalId, span: Span) -> LocalId:
        ident = self.ids.get(local)
        if ident is None:
            er.raise_internal_error("CE0000", span=span,
                                    detail="SLIR lowering reads a local before its declaration")
        return ident

    def type_of(self, node: e.ShirExpr) -> Type:
        ty = self.typeck.type_of(node.shir_id)
        if ty is None:
            er.raise_internal_error("CE0000", span=node.loc,
                                    detail=f"a {type(node).__name__} with no type reached SLIR")
        return ty

    def parameters(self) -> tuple[tuple[LocalId, Convention], ...]:
        """`_1` to `_n`, each with its convention (L2, L4); an `Owned` one owns (L15). Only
        a template body has a value pack parameter."""
        template = isinstance(self.answers.body.origin, TemplateCheck)
        for param in self.answers.body.params:
            if param.pack and not template:
                dispatch.unhandled(STAGE, param)
            if param.pack:
                self.packs[self.shir_locals[param.local].name or ""] = param.local
        return self.bound_parameters([(param.local, param.convention, param.loc)
                                      for param in self.answers.body.params])

    def bound_parameters(self, declared: list[tuple[ShirLocalId, Convention, Span]]
                         ) -> tuple[tuple[LocalId, Convention], ...]:
        params = []
        for local, convention, span in declared:
            ident, ty = self.bind(local, span)
            self.placement.parameter(ident, convention, self.owns(ty))
            params.append((ident, convention))
        for (_, _, span), (ident, _) in zip(declared, params, strict=True):
            self.give_flag(ident)
            self.emit(self.placement.flag_declared(ident, span))
        return tuple(params)

    # -- statements ----------------------------------------------------------------------

    def emit(self, statements: list[st.SlirStatement]) -> None:
        for statement in statements:
            self.block.statements.append(statement)

    @property
    def alive(self) -> bool:
        """Whether the path that lowering is on goes on: its block has no terminator."""
        return self.block.terminator is None

    def new_block(self) -> Block:
        """The next block: ids in the order that lowering makes the blocks (L5)."""
        block = Block(BlockId(len(self.blocks)))
        self.blocks.append(block)
        return block

    def jump(self, terminator: tm.SlirTerminator) -> None:
        """End the block with a terminator that goes on to other blocks. A flag of a local
        that the path moved is written first, because a join can read it (L13)."""
        self.emit(self.placement.flush())
        self.block.terminator = terminator

    def lower_block(self, ret: Type) -> None:
        """The body block, then the end of a bare `~` body that reaches it."""
        block = self.answers.body.block if self.walked is None else self.walked
        self.placement.open_scope()
        self.statements_of(block)
        if self.alive:
            if ret != BuiltinType.BLANK:
                er.raise_internal_error("CE0000", span=block.loc,
                                        detail="a body that answers a value reaches its end")
            self.finish(r.Use(p.Const(k.Blank())), block.loc)

    def statements_of(self, block: ShirBlock) -> None:
        """Each statement of `block` that a path reaches."""
        for _index, stmt in reached_statements(block, self.answers.body, self.typeck):
            self.statement(stmt)

    def statement(self, stmt: s.ShirStmt) -> None:
        """One statement, in a scope of its own that holds its temporaries (L12). The flags
        of the locals that it moved are written before its temporaries die, and the flag of
        the local that it declares after them (L13)."""
        if not self.alive:
            er.raise_internal_error("CE0000", span=stmt.loc,
                                    detail="a SHIR statement after the end of its block")
        arm = _STATEMENTS.get(type(stmt))
        if arm is None:
            dispatch.unhandled(STAGE, stmt)
        self.placement.open_statement()
        outer, self.at_statement = self.at_statement, stmt.loc
        try:
            arm(self, stmt)
        finally:
            self.at_statement = outer
        if self.alive:
            self.emit(self.placement.flush())
            self.emit(self.placement.close_scope(stmt.loc))
            if self.declared is not None:
                self.emit(self.placement.flag_declared(self.declared, stmt.loc))
        else:
            self.placement.leave_scope()
        self.declared = None

    def assign(self, stmt: s.Assign) -> None:
        target = stmt.target
        if isinstance(target, (e.Field, e.Index)) and not stmt.is_init:
            agg.field_write(self, stmt, target)
            return
        if isinstance(target, e.StorageRef) and not stmt.is_init:
            globals_.rebind_global(self, stmt, target)
            return
        if not isinstance(target, e.LocalRef):
            dispatch.unhandled(STAGE, target)
        if stmt.is_init and isinstance(stmt.value, e.Borrow):
            views.let_reference(self, stmt, target)
        elif stmt.is_init and self.answers.ownership.ownership_of(
                stmt.value.shir_id) is Ownership.REJECT:
            views.let_view(self, stmt, target)
        elif self.answers.ownership.ownership_of(stmt.value.shir_id) is Ownership.REJECT:
            views.rebind_view(self, stmt, target)
        elif stmt.is_init:
            value, owners = iterators.let_value(self, stmt.value, target.local)
            ident = self.declare_binder(target.local, stmt.loc)
            self.emit([st.StorageLive(ident, stmt.loc)])
            self.write(p.Local(ident), value, stmt.loc)
            self.emit(self.placement.begin_region(ident, owners, stmt.loc))
            self.declared = ident
        else:
            rebinds.rebind(self, stmt, target)

    def expr_stmt(self, stmt: s.ExprStmt) -> None:
        """A value that nobody reads still writes a destination local (L16). A statement
        that is a call of a `!` function (the one position of such a call) ends the path:
        its block ends in `Unreachable`, so no drop runs after it
        (docs/design/never-return.md)."""
        self.temporary(self.value(stmt.value), self.type_of(stmt.value), stmt.value.loc)
        if terminates(stmt, calls=self.typeck):
            self.block.terminator = tm.Unreachable(stmt.loc)

    def ret(self, stmt: s.Return) -> None:
        if stmt.shir_id == self.expression_return:
            closures.expression_return(self, stmt)
        elif self.locals[RETURN_SLOT.index].by_address:
            self.finish(views.answer_in_place(self, stmt.value), stmt.loc)
        else:
            self.finish(self.value(stmt.value), stmt.loc)

    def finish(self, value: Value, span: Span) -> None:
        """`_0` first, then the drops of the exit, then the `return` (L14)."""
        self.write(p.Local(RETURN_SLOT), value, span)
        self.emit(self.placement.exit_function(span))
        self.block.terminator = tm.Return(span)

    def write(self, place: p.Place, value: Value, span: Span) -> None:
        """Store `value` into `place`. The store is the statement that consumes each `move`
        operand of the value, so it marks the local of each one moved (ir.md 8.10, rule 3),
        and the parts that a field take leaves (`takes`) drop right before it (ir.md 8.9).
        Two takes of one root move the root one time, and a part that a take of the value
        moves does not drop."""
        if isinstance(value, ShortCircuit):
            ctl.short_circuit(self, place, value)
            return
        if isinstance(value, ViewValue):
            if not (isinstance(place, p.Local) and self.locals[place.id.index].view):
                er.raise_internal_error("CE0000", span=span,
                                        detail="a view into an owning place reached SLIR")
            value = value.value
        moves = moves_of(value)
        left: dict[p.Field, Span] = {}
        for moved in moves:
            for part, taken_at in self.takes.pop(moved, {}).items():
                left.setdefault(part, taken_at)
        for part, taken_at in left.items():
            if part not in moves:
                self.emit(with_origin(self.placement.drop_part(part, taken_at),
                                      st.ChangeOrigin.MOVE))
        origin = self.store_origin
        if isinstance(value, CallValue):
            if any(convention is Convention.INOUT for _, convention in value.args):
                origin = (st.ChangeOrigin.METHOD if isinstance(value.callee, st.Builtin)
                          else st.ChangeOrigin.POKE_ARGUMENT)
            self.emit([st.Call(place, value.callee, value.args, span, origin,
                               value.vars_changed, value.destroys_receiver)])
        else:
            self.emit([st.Assign(place, value, span, origin)])
        for root in dict.fromkeys(root_of_move(moved) for moved in moves):
            self.placement.move(root, span)

    def temporary(self, value: Value, ty: Type, span: Span, held: bool = False,
                  beside: Optional[LocalId] = None) -> LocalId:
        """A new temporary of the statement that holds `value`, or with `held` a hidden
        owner local of the block (of the block that holds `beside`). A view goes into a view
        local, in a region over its owners; the region of the view of a call that changes a
        source starts after the call."""
        view = isinstance(value, ViewValue)
        ident = self.new_local(ty, None, None, view,
                               isinstance(value, ViewValue) and value.by_address)
        owning = self.owns(ty) and not view
        if held:
            self.placement.declare(ident, owning, beside)
        else:
            self.placement.temporary(ident, owning)
        self.emit([st.StorageLive(ident, span)])
        if isinstance(value, ViewValue) and views.changes_a_source(value.value):
            self.write(p.Local(ident), value, span)
            self.emit(self.placement.begin_region(ident, value.owners, span))
            return ident
        if isinstance(value, ViewValue):
            self.emit(self.placement.begin_region(ident, value.owners, span))
        else:
            self.emit(self.placement.begin_region(ident, self.lent_owners(value), span))
        self.write(p.Local(ident), value, span)
        return ident

    def lent_owners(self, value: Value) -> list[p.Place]:
        """The owners of the container of a lent producer, and of the delimiter that a lent
        `split` reads on each step: its temporary reads their storage after the statement
        goes on, so it has a region over them. The clone of a lent
        iterator, or of a `Result` or a `Maybe` that holds one, walks the same storage: its
        region is over the owners of the iterator. A
        call that answers a lent iterator names the owners that it walks (`lent_owners`). An
        adapter, and a move into a temporary, walk the owners of each iterator that they
        move."""
        if isinstance(value, r.Clone) and isinstance(value.operand, p.Copy):
            root = p.root_of(value.operand.place)
            holds = isinstance(root, p.Local) and holds_an_iterator(self.locals[root.id.index].ty)
            return self.taken_owners(root) if holds else []
        if isinstance(value, CallValue):
            return list(value.lent_owners)
        if isinstance(value, r.Use) and isinstance(value.operand, p.Move):
            return self.taken_owners(value.operand.place)
        if not (isinstance(value, r.Aggregate) and isinstance(value.kind, r.AggIterator)):
            return []
        if not (getattr(value.kind.source, "lent", False) and value.parts
                and isinstance(value.parts[0], p.Copy)):
            return list(dict.fromkeys(
                owner for part in value.parts
                if isinstance(part, p.Move) and isinstance(part.place, p.Local)
                for owner in self.owners_of_a_lent(part.place.id)))
        return list(dict.fromkeys(owner for part in value.parts if isinstance(part, p.Copy)
                                  for owner in views.owners_of_items(self, part.place)))

    def taken_owners(self, place: p.Place) -> list[p.Place]:
        """The owners that a value moved out of `place` keeps: the owners of the open regions
        of its root local. A payload that a `??` or a `nom` binder takes out of a lent
        wrapper reads the same storage as the wrapper."""
        root = p.root_of(place)
        return self.owners_of_a_lent(root.id) if isinstance(root, p.Local) else []

    def owners_of_a_lent(self, local: LocalId) -> list[p.Place]:
        """The owners that a lent iterator in `local` walks: the owners of the open regions
        of the local (a view of it, or an owning lent iterator in a region of its own). The
        iterator that a view local or an address local views is read through: a clone has a cursor and a copy
        of the storage of its own, so a change of that iterator does not reach it (#1646,
        #1647). An owning lent iterator walks its owners: they stay."""
        found: list[p.Place] = []
        seen: set[LocalId] = set()
        work = [local]
        while work:
            each = work.pop()
            if each in seen:
                continue
            seen.add(each)
            for region in self.placement.open_regions():
                if region.view != each:
                    continue
                for owner in region.owners:
                    root = p.root_of(owner)
                    viewing = (self.locals[each.index].view
                               or self.placement.is_address(each))
                    if (viewing and isinstance(root, p.Local)
                            and answers_an_iterator(deref_type(self.locals[root.id.index].ty))):
                        work.append(root.id)
                    elif owner not in found:
                        found.append(owner)
        return found

    # -- values and operands -------------------------------------------------------------

    def value(self, expr: e.ShirExpr) -> Value:
        arm = _VALUES.get(type(expr))
        if arm is None:
            dispatch.unhandled(STAGE, expr)
        return arm(self, expr)

    def new_value(self, expr: e.ShirExpr) -> Value:
        """The value of `expr` for a temporary of its own."""
        return calls.viewed_answer(self, expr) if expr.shir_id in self.viewed else self.value(expr)

    def operand(self, expr: e.ShirExpr, *, in_place: bool = False) -> p.Operand:
        """The operand of `expr`, from its `Ownership` row and its shape (ir.md 7.9). A
        literal and a name of a constant are a constant with any other row: an `adopt` of a
        string constant takes a literal, which owns no heap. A read of a `var` goes into a
        temporary of the statement, unless `in_place` reads it where it is. A slice of a
        `var` is a view, which owns nothing, and a value that owns would own a second copy
        in a temporary: neither gets one (ir.md 8.4)."""
        row = self.answers.ownership.ownership_of(expr.shir_id)
        if row is Ownership.REJECT:
            er.raise_internal_error("CE0000", span=expr.loc,
                                    detail="a reject row out of a borrowed let reached SLIR")
        if isinstance(expr, (e.LocalRef, e.StorageRef)) or (
                isinstance(expr, (*NAMED_PLACES, e.Slice)) and row is not Ownership.MOVE):
            place = agg.place_of(self, expr)
            if row is Ownership.MOVE:
                return p.Move(place, expr.loc, self.at_statement)
            root = walk_place(expr, Step.MEMBER | Step.INDEX).node
            if in_place or isinstance(expr, e.Slice) or not isinstance(root, e.StorageRef) \
                    or self.owns(self.type_of(expr)):
                return p.Copy(place, expr.loc)
            return p.Copy(p.Local(self.temporary(r.Use(p.Copy(place)), self.type_of(expr),
                                                 expr.loc)))
        if row is Ownership.MOVE and isinstance(expr, e.Field):
            return takes.take_field(self, expr)
        if row is Ownership.MOVE:
            er.raise_internal_error("CE0000", span=expr.loc,
                                    detail=f"a move row on a {type(expr).__name__}, which is no place")
        if isinstance(expr, e.Lit):
            return p.Const(k.of_literal(expr, self.typeck))
        literal = negated_int_literal(expr)
        if literal is not None:
            return p.Const(k.of_literal(literal, self.typeck, expr))
        if isinstance(expr, e.ConstRef):
            return p.Const(self.constant(expr))
        temp = self.temporary(self.new_value(expr), self.type_of(expr), expr.loc,
                              held=expr.shir_id == self.holder)
        moves = row is Ownership.ADOPT and not self.locals[temp.index].view
        return p.Move(p.Local(temp)) if moves else p.Copy(p.Local(temp))

    def constant(self, ref: e.ConstRef) -> k.Constant:
        """The value of the constant that `ref` names, from its typecheck row. A value that its
        type cannot hold is an internal error (the R14 guard, ir.md 8.5): the constant
        evaluator does not wrap a bit pattern, and it gives a value to an initializer with a
        range error or with a count of elements that its `T[N]` does not hold."""
        value = self.typeck.value_of(ref.shir_id)
        if value is None:
            er.raise_internal_error("CE0000", span=ref.loc,
                                    detail="a constant with no value reached SLIR")
        constant = k.of_value(value)
        if not holds(constant):
            er.raise_internal_error("CE0000", span=ref.loc,
                                    detail="a constant value that its type cannot hold")
        return constant

    def constant_place(self, ref: e.ConstRef, *, held: bool = False) -> p.Place:
        """The place of a constant whose part a statement reads (ir.md 8.9): the one
        read-only home of an aggregate constant in the module (`Static`), which every read
        indexes in place. Any other constant goes into a temporary of the statement, or with
        `held` a hidden owner local of the block."""
        constant = self.constant(ref)
        if isinstance(constant, k.Aggregate):
            return p.Static(constant, self.type_of(ref))
        return p.Local(self.temporary(r.Use(p.Const(constant)), self.type_of(ref), ref.loc,
                                      held=held))

    def leaf(self, expr: e.Lit | e.LocalRef | e.ConstRef | e.StorageRef) -> Value:
        """A value that its statement stores at once, so a `var` is read where it is."""
        return r.Use(self.operand(expr, in_place=True))

    def binary(self, node: e.Binary) -> Value:
        if node.op in SHORT_CIRCUIT_OPS:
            return ShortCircuit(node.op, self.operand(node.lhs), node.rhs, node.loc)
        lhs = agg.settled(self, node.lhs, self.operand(node.lhs), (node.rhs,))
        rhs = self.operand(node.rhs)
        if node.op in DIVISION_OPS:
            division.check_division(self, lhs, rhs, self.type_of(node), node.loc)
        return r.Binary(node.op, lhs, rhs, user=True, vars_changed=views.var_change_places(
            self, self.answers.ownership.var_changes_of(node.shir_id), node.loc))

    def unary(self, node: e.Unary) -> Value:
        if negated_int_literal(node) is not None:
            return r.Use(self.operand(node))
        return r.Unary(node.op, self.operand(node.operand), user=True)

    def enum_init(self, node: e.EnumInit) -> Value:
        """An enum variant as an aggregate of its instance type (L10)."""
        ty = self.typeck.instance_of(node.shir_id)
        if ty is None:
            er.raise_internal_error("CE0000", span=node.loc,
                                    detail="an enum construction with no type reached SLIR")
        values = [arg.value for arg in node.payload]
        return r.Aggregate(r.AggVariant(ty, node.variant),
                           agg.in_written_order(self, values, range(len(values))))

_STATEMENTS: dict[type, Callable[..., None]] = {
    s.Assign: Lowering.assign,
    s.Destructure: agg.destructure,
    s.ExprStmt: Lowering.expr_stmt,
    s.Return: Lowering.ret,
    s.If: ctl.if_,
    s.Match: lower_match.match,
    s.Loop: iterators.loop,
    s.Break: ctl.break_,
    s.Continue: ctl.continue_,
    s.Assert: ctl.assert_,
    s.Expand: ctl.expand,
}

_VALUES: dict[type, Callable[..., Value]] = {
    e.Lit: Lowering.leaf,
    e.LocalRef: Lowering.leaf,
    e.ConstRef: Lowering.leaf,
    e.StorageRef: Lowering.leaf,
    e.GlobalRef: globals_.global_ref,
    e.Lambda: closures.lambda_value,
    e.Binary: Lowering.binary,
    e.Unary: Lowering.unary,
    e.Cast: conversions.cast,
    e.EnumInit: Lowering.enum_init,
    e.StructInit: agg.struct_init,
    e.TupleInit: agg.tuple_init,
    e.Field: agg.field,
    e.Index: agg.field,
    e.Slice: agg.field,
    e.ArrayInit: arrays.array_init,
    e.Call: calls.call,
    e.Interp: calls.interp,
    e.Range: iterators.range_value,
    e.Try: tries.try_,
    e.Take: takes.take_value,
}
