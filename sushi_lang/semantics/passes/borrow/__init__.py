"""The borrow pass over SHIR (docs/design/ir.md 7.9). The pass object holds the state of one
body, keyed by `LocalId`; the sibling modules hold the rules, and `arms.py` the table of arms.
The DECLARATION half reads the mode of each parameter, the receiver and a borrowed return. The
BODY half walks the body and writes each answer as a row of its `OwnershipResults`."""

from __future__ import annotations
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Set

from sushi_lang.internals import errors as er
from sushi_lang.internals.diagnostics import AfterAnError
from sushi_lang.internals.report import Reporter
from sushi_lang.semantics.error_reporter import PassErrorReporter
from sushi_lang.semantics.lent_iterator_params import holds_lent_iterator
from sushi_lang.semantics.namespaces import NamespaceTable
from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.passes.collect.functions import GenericFuncDef
from sushi_lang.semantics.shir.body import TemplateCheck
from sushi_lang.semantics.shir.ownership_check import check_ownership
from sushi_lang.semantics.typesys import BuiltinType, DynamicArrayType, ReferenceType, Type

# The table of arms first: the arm modules import it, and it imports them.
from . import arms  # noqa: F401
from .borrowed_returns import BodyReturn, body_return
from .borrows import BY_ADDRESS
from .consume import binds_a_bare_literal_string
from .flow import FlowFacts, LoopFrame
from .methods import MUTATING_METHODS
from .iterators import declare_lent_iterator_param, write_heap_decisions
from .state import BorrowState
from .statements import check_block
from .types import TypeQueries
from .view_rows import View, write_loans
from .kinds import READONLY_RECEIVERS, BindingKind

if TYPE_CHECKING:
    from sushi_lang.semantics.shir import exprs as e
    from sushi_lang.semantics.passes.var_changes import VarChangeSummary
    from sushi_lang.semantics.shir.body import ShirBody, ShirLocal, ShirParam
    from sushi_lang.semantics.shir.ids import DeclId, LocalId, ShirId
    from sushi_lang.semantics.shir.lowering import LoweredProgram
    from sushi_lang.semantics.shir.ownership import OwnershipResults
    from sushi_lang.semantics.shir.typeck import TypeckResults
    from sushi_lang.semantics.tables import SymbolTables
    from .state import Owner

class BorrowChecker:
    """The borrow pass over the SHIR bodies of one unit, one body at a time."""

    def __init__(self, reporter: Reporter, *,
                 tables: SymbolTables,
                 shir: LoweredProgram,
                 next_stage: Callable[..., None],
                 var_changes: VarChangeSummary,
                 namespaces: Optional[NamespaceTable] = None,
                 program_failed: Callable[[], bool] = lambda: False):
        self.reporter = reporter
        # Whether the program has an error that this unit did not report (`has_an_error`).
        self.program_failed = program_failed
        self.err = PassErrorReporter(reporter)
        # The tables that a type of the body is resolved in: the program's, or the overlay
        # of a template check (`check_body`).
        self.tables = tables
        self.types = TypeQueries(tables)
        self.shir = shir
        self.next_stage = next_stage
        # Which unit `var`s each call can change (#1608); the `effects` pass made it.
        self.var_changes = var_changes
        # The names of the unit, which every body of the unit resolves in.
        self.names = namespaces if namespaces is not None else NamespaceTable()
        # The body that the pass walks, its tables and its locals.
        self.body: Optional[ShirBody] = None
        self.typeck: Optional[TypeckResults] = None
        self.ownership: Optional[OwnershipResults] = None
        self.locals: Dict[LocalId, ShirLocal] = {}
        # The text of the file of the body, for the source text of a node.
        self.source: Optional[str] = None
        # The `peek` return of the body, with its source set (`borrowed_returns.py`).
        self.borrowed_return: Optional[BodyReturn] = None
        # The body of `main`, whose `string[] args` is a view of the process arguments.
        self.is_main = False
        self.borrow_state: Dict[Owner, BorrowState] = {}
        self.active_borrows: Set[Owner] = set()
        # One frame per loop that the walk is in: the paths of its `break` and `continue`.
        self.loop_frames: list[LoopFrame] = []
        # The count of the discovery rounds of loops that the walk is in.
        self.discovery_rounds = 0
        # Each view of the body, with its loans (`view_rows.keep_view`).
        self.views: Dict[LocalId, View] = {}
        # Each lent iterator call of the body, True for a state that is on the heap anyway,
        # and the lent calls that leave through a `peek` return (`iterators.py`).
        self.lent_calls: Dict[ShirId, bool] = {}
        self.leaving_calls: Set[ShirId] = set()
        # The operand of each `??` that the walk entered: a read-through `or_err` stands
        # there and nowhere else (CE2522).
        self.try_operands: Set[ShirId] = set()
        # Each call of a built-in method whose write of its receiver the gate refused: a
        # reference into its answer has that one error.
        self.refused_writes: Set[ShirId] = set()
        # The locals that a consuming use of the open statement moved: a later borrow of one
        # in the statement is no borrow, and a later use is the check of a move on SLIR.
        self.moved_in_statement: Set[Owner] = set()
        # Each call that CE2444 refuses at the call: its answer views storage that it freed.
        self.freed_answers: Set[ShirId] = set()
        # True when the walk of the body in typecheck reported an error.
        self.typecheck_failed = False

    def check_body(self, decl: object, body: ShirBody, *, tables: SymbolTables,
                   filename: Optional[str], typecheck_failed: bool = False) -> None:
        """Walk the SHIR body of `decl`, read in `tables`, the tables of the typecheck pass. A
        walk with no error checks the table of the body and gives the body to the SLIR lowering.
        A body whose walk in typecheck reported an error (`typecheck_failed`) gives only its
        diagnostics: it writes no row, and it never goes to SLIR (docs/design/ir.md 7.9)."""
        self._enter(decl, body, tables)
        self.typecheck_failed = typecheck_failed
        offered = self.reporter.errors_offered.copy()
        has_receiver = bool(body.params) and self.name_of(body.params[0].local) == "self"
        # The template check of a generic free function gives its parameters no span: the note
        # of CE2411 names the type parameter there.
        located = not (isinstance(body.origin, TemplateCheck)
                       and isinstance(decl, GenericFuncDef))
        try:
            params = [param for param in body.params if not param.pack]
            for param in params:
                self._declare_param(param, has_receiver=has_receiver, located=located)
            check_block(self, body.block)
        except AfterAnError:
            return
        finally:
            self._leave()
        new = self.reporter.errors_offered - offered
        if typecheck_failed or new:
            return
        ownership = self.shir.ownership_table_of(body)
        write_loans(self.views, ownership)
        write_heap_decisions(self, ownership)
        check_ownership(body, self.shir.typeck_of(body), self.shir.lift_table_of(body),
                        ownership, self.shir.decls)
        self.next_stage(decl, body, tables=tables, filename=filename)

    def has_an_error(self) -> bool:
        """Whether the body, this unit or the program has an error so far. An error of
        another unit counts too (`program_failed`), so `dispatch.unhandled` then ends the
        walk with no CE0000, and an internal fault of this unit stays hidden."""
        return (self.typecheck_failed or self.reporter.has_offered_errors
                or self.program_failed())

    def _enter(self, decl: object, body: ShirBody, tables: SymbolTables) -> None:
        self.tables, self.types = tables, TypeQueries(tables)
        self.body = body
        self.typeck = self.shir.typeck_of(body)
        self.ownership = self.shir.ownership_table_of(body)
        self.locals = {local.id: local for local in body.locals}
        self.source = self.reporter.body_source()
        self.borrowed_return = body_return(self, decl, body)
        self.is_main = self.shir.decls.name_of(body.fn_id) == "main"
        self.borrow_state = {}
        self.active_borrows = set()
        self.loop_frames = []
        self.discovery_rounds = 0
        self.views = {}
        self.lent_calls = {}
        self.leaving_calls = set()
        self.try_operands = set()
        self.refused_writes = set()
        self.moved_in_statement = set()
        self.freed_answers = set()

    def _leave(self) -> None:
        self.body = self.typeck = self.ownership = None
        self.locals = {}
        self.source = None
        self.borrow_state = {}
        self.typecheck_failed = False

    def answers(self) -> TypeckResults:
        """The `TypeckResults` of the body that the pass walks."""
        if self.typeck is None:
            er.raise_internal_error("CE0000", detail="the borrow pass walks no SHIR body")
        return self.typeck

    def table(self) -> OwnershipResults:
        """The `OwnershipResults` of the body that the pass walks."""
        if self.ownership is None:
            er.raise_internal_error("CE0000", detail="the borrow pass walks no SHIR body")
        return self.ownership

    def name_of(self, local: Owner) -> str:
        """The source name of a local or of a `var`, for a diagnostic."""
        if isinstance(local, str):
            return self.borrow_state[local].name
        shir_local = self.locals.get(local)
        if shir_local is None or shir_local.name is None:
            return f"_{local.index}"
        return shir_local.name

    def decl_name(self, decl: DeclId) -> str:
        """The written name of a declaration that a SHIR node names."""
        return self.shir.decls.name_of(decl)

    def constant_record(self, node: e.ConstRef) -> Any:
        """The `ConstSig` of the constant that `node` names in the scope of the body.
        `typecheck` resolved the name, so a lookup that misses is an internal error."""
        record = self.names.constant_record(self.decl_name(node.const_id),
                                            self.tables.constants)
        if record is None:
            er.raise_internal_error("CE0000", span=node.loc,
                                    detail=f"the constant '{self.decl_name(node.const_id)}' "
                                           f"has no record in the borrow pass")
        return record

    def local_type(self, local: LocalId) -> Optional[Type]:
        return self.answers().local_type(local)

    def declare(self, state: BorrowState) -> None:
        """Give a local of the body its state, at its declaration."""
        self.borrow_state[state.local] = state

    def _declare_param(self, param: ShirParam, *, has_receiver: bool, located: bool) -> None:
        """A parameter: every mode but `nom` is a borrow, in every kind of callable. A `peek` or
        a `poke` parameter keeps the reference type, so the rules of a reference hold for it. A
        `nom self` receiver is no borrow, because the method owns the value."""
        name = self.name_of(param.local)
        ty = self.local_type(param.local)
        mode = BY_ADDRESS.get(param.convention)
        var_type = ReferenceType(ty, mode) if mode is not None and ty is not None else ty
        is_borrow = param.convention is not Convention.OWNED
        receiver = name == "self" and has_receiver
        state = BorrowState(name=name, local=param.local, var_type=var_type,
                            declared_at_span=param.loc if located else None,
                            kind=(BindingKind.OWNED if not is_borrow
                                  else BindingKind.METHOD_RECEIVER if receiver
                                  else BindingKind.BORROW_PARAM),
                            is_method_param=has_receiver and not receiver)
        # main's `string[] args` is a borrowed view of process argv (the runtime owns and
        # frees it): a by-value move of it is CE2410 (N2).
        state.is_argv_view = self.is_main and _is_argv_view(ty)
        # The receiver of an iterator extension has the written target as its type: no
        # other target gives `self` an iterator type.
        written = ty if receiver else self.locals[param.local].declared
        if holds_lent_iterator(written, consumes=not is_borrow):
            declare_lent_iterator_param(state)
        self.declare(state)


def _is_argv_view(ty: Optional[Type]) -> bool:
    """True if `ty` is `string[]` -- the shape of main's borrowed argv parameter."""
    return isinstance(ty, DynamicArrayType) and ty.base_type == BuiltinType.STRING


__all__ = [
    'BorrowChecker',
    'BorrowState',
    'FlowFacts',
    'MUTATING_METHODS',
    'READONLY_RECEIVERS',
    'binds_a_bare_literal_string',
]
