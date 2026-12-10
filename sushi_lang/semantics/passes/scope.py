from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
from typing import (TYPE_CHECKING, Any, Callable, Dict, Iterator, List, Mapping,
                    Optional, Set, Tuple)

from sushi_lang.internals.report import Reporter, Span
from sushi_lang.internals import errors as er
from sushi_lang.semantics.error_reporter import PassErrorReporter
from sushi_lang.semantics.ast import (
    Program, BoundedTypeParam, FuncDef, ConstDef, ExtendDef, ExtendWithDef, Block, Stmt, Let, ExprStmt, Return, Print, PrintLn, Assert, While, Foreach, Expand, Match, MatchArm, Break,
    If, Expr, Name, IntLit, FloatLit, BoolLit, CharLit, BlankLit, StringLit, InterpolatedString, ArrayLiteral, IndexAccess, UnaryOp, BinaryOp, Call, MethodCall, DotCall,
    DynamicArrayNew, DynamicArrayFrom, Rebind, Continue, CastExpr, MemberAccess, EnumConstructor, TryExpr, Borrow, RangeExpr, Spread, Lambda, TupleLiteral, destructure_binders, pattern_bindings,
)
from sushi_lang.semantics.passes.collect import ConstantTable, StructTable, EnumTable, GenericEnumTable, GenericStructTable, ExternalTable
from sushi_lang.semantics.ast_walk import is_template_copy
from sushi_lang.semantics.constant_borrow import reject_borrow_of_constant
from sushi_lang.semantics.generics.monomorphize.unroll import (
    WrittenLet, written_binder, written_let,
)
from sushi_lang.semantics.name_ladder import BareName, classify
from sushi_lang.semantics.param_modes import ParamMode, receiver_mode
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.receiver import RECEIVER_NAME
from sushi_lang.semantics.passes.scope_bindings import DECLARED_ANSWERS, BindingsWriter
from sushi_lang.semantics.shir.bindings import (
    Bindings, Capture, Const, Local, Resolution, Storage,
)
from sushi_lang.semantics.shir.ids import LocalId

if TYPE_CHECKING:
    from sushi_lang.semantics.namespaces import NamespaceTable
    from sushi_lang.semantics.visibility import VisibilityTable

# The rungs a `poke` element binding cannot write through: each is a name with no frame
# slot of its own, so a store through it is undefined behaviour and not a diagnostic
# (#330). A TYPE is deliberately absent -- the iterable walk answers CE2105 first.
_NOT_A_POKE_CONTAINER: frozenset[BareName] = frozenset({
    BareName.CONSTANT, BareName.FUNCTION,
})


# The rungs of a name that SHIR keeps as a `ConstRef` or a `StorageRef`. The borrow pass
# asks the gate at a `ConstRef`, bare or behind an alias, and a `var` takes both modes.
_RECORDS_THE_BORROW_PASS_READS: frozenset[BareName] = frozenset({
    BareName.CONSTANT,
})


def _declared_as(scope: Dict[str, 'VariableInfo'], name: str) -> Optional['VariableInfo']:
    """The variable of ``scope`` whose written name is ``name``, or None."""
    found = scope.get(name)
    if found is not None:
        return found
    return next((info for info in scope.values()
                 if info.written is not None and info.written.name == name), None)


@dataclass
class VariableInfo:
    name: str
    declared_at: Optional[Span]
    local: LocalId
    used: bool = False
    # The binder as written in an `expand` body, when this is one of its copies
    # (#1019, #1031).
    written: Optional[WrittenLet] = None
    # What CW1001 calls the name: a "variable" or a "parameter".
    kind: str = "variable"


class ScopeAnalyzer:
    """The scope pass: scope and variable usage analysis."""

    def __init__(self, reporter: Reporter, constants: Optional[ConstantTable] = None, structs: Optional[StructTable] = None, enums: Optional[EnumTable] = None, generic_enums: Optional[GenericEnumTable] = None, generic_structs: Optional['GenericStructTable'] = None, external_table: Optional['ExternalTable'] = None, namespaces: Optional['NamespaceTable'] = None, visibility: Optional['VisibilityTable'] = None, function_tables: tuple[Any, ...] = (), unit_namespaces: Optional[Mapping[str, 'NamespaceTable']] = None) -> None:
        self.reporter = reporter
        self.err = PassErrorReporter(reporter)
        self.constants = constants or ConstantTable()
        self.structs = structs or StructTable()
        self.enums = enums or EnumTable()
        self.generic_enums = generic_enums or GenericEnumTable()
        self.generic_structs = generic_structs or GenericStructTable()
        self.external_table = external_table or ExternalTable()
        # What this unit may write behind a dot. One seam for an FFI namespace and a
        # `use ... as` alias alike (`docs/design/unit-namespaces.md` section 3): the
        # local-wins rule below used to be written here a second time.
        from sushi_lang.semantics.namespaces import externals_only
        self.namespaces = (namespaces if namespaces is not None
                           else externals_only(self.external_table))
        # Every unit's table, for the help line that names an import.
        self.unit_namespaces = unit_namespaces
        self.visibility = visibility
        self.scopes: List[Dict[str, VariableInfo]] = []
        # The copies of each written `expand`-body `let` in this body, collected until
        # the body ends: CW1001 is about the written declaration, so it is told once.
        self._copies: Dict[WrittenLet, List[VariableInfo]] = {}
        # The written `expand`-body `let`s that CW1002 has named in this body (#1022).
        self._shadows_told: Set[WrittenLet] = set()
        # Loop-nesting depth for the current function. break/continue are only
        # legal when this is > 0 (CE1003); reset to 0 for each function and lambda body.
        self._loop_depth: int = 0
        # The written type-pack names of the instance being checked; the typecheck pass
        # says CE0144 at a use of one (#1109).
        self._pack_names: Tuple[str, ...] = ()
        # The type parameters that the body in progress may write before a dot
        # (`T.default()`, #1475): those of a generic function, of a generic extension and
        # of a generic perk implementation, as written. A local of the name wins.
        self._type_params: frozenset[str] = frozenset()
        # The collected function tables, concrete and generic. The function rung reads
        # them through this unit's scope, as the typecheck pass does (#1013).
        self.function_tables = function_tables
        # One per enclosing lambda, innermost last. A use resolving to a scope BELOW a
        # collector's boundary is captured by that lambda and every enclosing one.
        self._capture_collectors: List[dict] = []
        # True while checking a `poke self` method body (#327): `self := v` is then
        # the store-through write, not the forbidden receiver rebind.
        self._self_is_poke: bool = False
        # The binding table of each body, in the order of the walk (ir.md 7.1, S3), and
        # the writer of the body in progress. Outside a body, a direct call of one arm
        # writes into a table that nothing reads.
        self.bindings: List[Bindings] = []
        self._out = BindingsWriter(None)

    def run(self, program: Program) -> None:
        """Entry point for scope analysis.

        A template is walked AS WRITTEN, whether a call instantiates it or not: a
        generic function, a generic extension and a perk implementation on a generic
        target (#1070). A copy of a template is walked for its stamps and reports
        nothing, because the template reported each finding once (`_reports_of`).
        """
        for const in program.constants:
            self._check_constant(const)

        for func in program.functions:
            self._check_function(func)

        self.reporter.leave_body()

        for ext in program.extensions:
            self._check_extension_method(ext)

        for ext in program.generic_extensions:
            self._check_extension_method(ext)

        for perk_impl in [*program.perk_impls, *program.generic_perk_impls]:
            self._check_perk_implementation(perk_impl)

        # A default body of a perk is walked as written, as a template is (#1476).
        for perk in program.perks:
            for method in perk.methods:
                if method.default is not None:
                    with self._reports_of(method.default), \
                            self._bindings_of(method.default, receiver=True):
                        self._check_perk_method(method.default,
                                                type_names=frozenset({RECEIVER_NAME}))
        self.reporter.leave_body()

    @contextmanager
    def _reports_of(self, body) -> Iterator[None]:
        """Report the findings of one body, unless it is a copy of a template (#1070)."""
        muted = self.err.suppressed
        self.err.suppressed = muted or is_template_copy(body)
        try:
            yield
        finally:
            self.err.suppressed = muted

    @contextmanager
    def _bindings_of(self, body, receiver: bool = False) -> Iterator[None]:
        """Write the `Bindings` of one body, and keep it once the backstop finds no gap."""
        outer = self._out
        self._out = BindingsWriter(body, receiver)
        try:
            yield
            self.bindings.append(self._out.finish())
        finally:
            self._out = outer

    @contextmanager
    def _fresh_loop_context(self) -> Iterator[None]:
        """Check a function or lambda body with no enclosing loop (#1272)."""
        saved = self._loop_depth
        self._loop_depth = 0
        try:
            yield
        finally:
            self._loop_depth = saved

    def _push_scope(self) -> None:
        """Enter a new scope."""
        self.scopes.append({})

    def _pop_scope(self) -> None:
        """Exit current scope and emit warnings for unused variables."""
        if not self.scopes:
            return

        current_scope = self.scopes.pop()
        for var_info in current_scope.values():
            if var_info.written is not None:
                self._copies.setdefault(var_info.written, []).append(var_info)
            elif not var_info.used and var_info.declared_at is not None:
                self.err.emit(er.ERR.CW1001, var_info.declared_at,
                              kind=var_info.kind, name=var_info.name)
        if not self.scopes:
            self._report_unused_copies()

    def _report_unused_copies(self) -> None:
        """One CW1001 per written `expand`-body `let` that no copy reads (#1019)."""
        for written, copies in self._copies.items():
            if any(info.used for info in copies) or copies[0].declared_at is None:
                continue
            self.err.emit(er.ERR.CW1001, copies[0].declared_at,
                          kind=copies[0].kind, name=written.name)
        self._copies = {}
        self._shadows_told = set()

    def _declare_variable(self, owner: object, name: str, span: Optional[Span],
                          written: Optional[WrittenLet] = None,
                          kind: str = "variable", told: bool = False) -> None:
        """Declare a variable in the current scope. `owner` is the node of the binder.

        The shadow check compares WRITTEN names, and names a written `expand`-body `let`
        once for all its copies (#1022). `kind` is what CW1001 calls the name.

        A second declaration of one name in one scope is CE1006, or CE0102 for a second
        parameter (#1197). The first keeps the name. A declaration with no span is
        synthesized and is not checked. `told` is a parameter list that the collect pass
        checked already.
        """
        if not self.scopes:
            return

        local = self._out.binder(owner, name)
        shown = written.name if written is not None else name
        current_scope = self.scopes[-1]
        earlier = _declared_as(current_scope, shown)
        if earlier is not None and span is not None and not told:
            self._reject_redeclaration(shown, span, earlier, kind)
            current_scope.setdefault(name, VariableInfo(
                name=name, declared_at=span, local=local, written=written, kind=kind))
            return
        for outer_scope in self.scopes[:-1]:
            outer_var = _declared_as(outer_scope, shown)
            if outer_var is None:
                continue
            if written not in self._shadows_told:
                diag = self.err.emit_with(er.ERR.CW1002, span, name=shown)
                if outer_var.declared_at is not None:
                    diag.note_at("first declared here", outer_var.declared_at)
                diag.emit()
                if written is not None:
                    self._shadows_told.add(written)
            break

        current_scope[name] = VariableInfo(name=name, declared_at=span, local=local,
                                           written=written, kind=kind)

    def _reject_redeclaration(self, name: str, span: Span, earlier: VariableInfo,
                              kind: str) -> None:
        """CE1006, or CE0102 for two parameters: one name, two declarations, one scope."""
        code = (er.ERR.CE0102 if kind == earlier.kind == "parameter"
                else er.ERR.CE1006)
        diag = self.err.emit_with(code, span, name=name)
        if earlier.declared_at is not None:
            diag.note_at("first declared here", earlier.declared_at)
        diag.emit()

    def _is_bound_local(self, name: str) -> bool:
        """True if `name` is currently a variable in any active scope."""
        return any(name in scope for scope in self.scopes)

    def _is_namespace(self, name: str) -> bool:
        """True if `name` names a namespace here and is not shadowed by a local."""
        return self.is_namespace(name) and not self._is_bound_local(name)

    def _const_sig(self, name: str):
        """What a constant or a unit `var` of this name means INSIDE this unit."""
        return self.constants.lookup(name, self.namespaces.scope.unit,
                                     self.namespaces.scope)

    def _is_unit_variable(self, name: str) -> bool:
        """True if `name` is a `var` this unit can write, and no local shadows it."""
        if self._is_bound_local(name):
            return False
        sig = self._const_sig(name)
        return sig is not None and sig.is_var

    def _names_a_type(self, name: str) -> bool:
        """True if `name` denotes a type here, and no local shadows it (#296)."""
        return self.is_type(name) and not self._is_bound_local(name)

    def _names_an_enum(self, name: str) -> bool:
        """True if `name` denotes an ENUM here -- the one type whose dot holds a value.

        A payload-less variant is written `Color.Red` with no call, so an enum name is
        the only type name a MEMBER position may carry.
        """
        if self._is_bound_local(name):
            return False
        return (name in self.enums.by_name or name in self.generic_enums.by_name
                or self._lost_here(name))

    def _lost_here(self, name: str) -> bool:
        """True if this unit declared the type `name` and lost it to another unit (#863).

        The table then holds the winner's type, and the loser already heard CE0004 or
        CE0006 at its declaration. Its own `Name.Variant` is a written name, not a value.
        """
        return (self.visibility is not None
                and self.visibility.contested_by("enum", name, self.namespaces.scope.unit))

    # --- The rungs of section 8's ladder, as `name_ladder.Rungs` asks them. The ORDER
    # lives in `semantics/name_ladder.py` and the lookups are this pass's own.

    def is_local(self, name: str) -> bool:
        """Row 1. It wins over every rung below, which is #296's rule."""
        return self._is_bound_local(name)

    def is_constant(self, name: str) -> bool:
        """A `const` or a unit `var` this unit may write.

        Section 6: a constant of a unit this one did NOT import is not a name here, so
        the walk that would have called it a global says CE1001 instead.
        """
        return self.constants.lookup(name, self.namespaces.scope.unit,
                                     self.namespaces.scope) is not None

    def is_function(self, name: str) -> bool:
        """A function this unit may name, referenced as a value.

        The unit's own, a flat import's, a `public use` re-export's: the same lookup the
        typecheck pass reads for this rung (#1013). A private function of an imported
        unit is in the scope, so the typecheck pass says CE3005; a generic is here too,
        and the typecheck pass decides CE2093.
        """
        scope = self.namespaces.scope
        return any(table.lookup(name, scope.unit, scope) is not None
                   for table in self.function_tables)

    def is_namespace(self, name: str) -> bool:
        """A `use ... as` alias or an `unsafe external` block's namespace."""
        return self.namespaces.is_namespace(name)

    def is_type(self, name: str) -> bool:
        """A type name, of every kind `statics.names_a_type` knows, and a type parameter
        of the body in progress (#1475).

        A compiler type that a built-in static is called on (`Iterator.new`) is a type
        name too, though no table declares it (#1259).
        """
        from sushi_lang.semantics import statics
        if name in self._type_params or name in statics.BUILTIN_STATICS:
            return True
        return statics.names_a_type(
            name,
            structs=self.structs.by_name.keys(),
            enums=self.enums.by_name.keys(),
            generic_structs=self.generic_structs.by_name.keys(),
            generic_enums=self.generic_enums.by_name.keys())

    def _rung_of(self, name: str) -> BareName:
        """Which rung of section 8's ladder `name` reaches here."""
        return classify(name, self)

    def _callee_rung(self, name: str) -> BareName:
        """The rung of the name of a callee.

        A call asks the function rung before the constant rung, as
        `name_ladder.call_constructs_struct` does: a `fn` and a `const` of one name can
        both be in scope. A callee that no rung claims is a function that the typecheck
        pass resolves, a stdlib function included.
        """
        if self.is_local(name):
            return BareName.LOCAL
        if self.is_function(name):
            return BareName.FUNCTION
        rung = self._rung_of(name)
        return BareName.FUNCTION if rung is BareName.NOTHING else rung

    def _answer(self, name: str, rung: BareName) -> Resolution:
        """What `name` denotes at the rung that it reaches (ir.md 7.1)."""
        if rung is BareName.LOCAL:
            return Local(next(scope[name] for scope in reversed(self.scopes)
                              if name in scope).local)
        if rung is BareName.CONSTANT:
            sig = self._const_sig(name)
            return Storage(name) if sig is not None and sig.is_var else Const(name)
        return DECLARED_ANSWERS[rung](name)

    def _resolve(self, node: Any, name: str, rung: Optional[BareName] = None) -> None:
        """Record in `Bindings` what the name occurrence `node` denotes."""
        self._out.resolve(node, self._answer(name, self._rung_of(name) if rung is None
                                             else rung))

    def _reject_type_as_value(self, name: str, span: Optional[Span]) -> None:
        """CE2105: a type name where a value belongs, with the spelling that IS one.

        This is the rung that used to answer nothing at all. An enum name reached the
        emitter and read CE0055, which blames the compiler for the user's typo; a struct
        name read CE1001, which calls a declared type undeclared (#600).
        """
        diagnostic = self.err.emit_with(er.ERR.CE2105, span, name=name)
        help_line = self._value_of_type_help(name)
        if help_line is not None:
            diagnostic = diagnostic.help(help_line)
        diagnostic.emit()

    def _value_of_type_help(self, name: str) -> Optional[str]:
        """How a value of this type IS written, or None when nothing useful can be said."""
        enum_type = self.enums.by_name.get(name) or self.generic_enums.by_name.get(name)
        if enum_type is not None:
            variants = getattr(enum_type, "variants", ())
            if variants:
                return (f"a value of an enum is one of its variants: "
                        f"`{name}.{variants[0].name}`")
            return "a value of an enum is one of its variants"
        if name in self.structs.by_name or name in self.generic_structs.by_name:
            return (f"a value of a struct is a construction or a static: "
                    f"`{name}(...)`")
        return None

    def _use_variable(self, name: str, usage_span: Optional[Span] = None, is_rebind: bool = False) -> None:
        """Mark a variable as used, searching through scope stack."""
        for i in range(len(self.scopes) - 1, -1, -1):
            if name in self.scopes[i]:
                self.scopes[i][name].used = True
                self._record_capture(name, i, usage_span)
                return

        if is_rebind:
            # A unit variable is storage a rebind reaches; the typecheck pass types it.
            if not self._is_unit_variable(name):
                self.err.emit(er.ERR.CE1002, usage_span, name=name)
            return
        if name in self._pack_names:
            return
        diagnostic = self.err.emit_with(er.ERR.CE1001, usage_span, name=name)
        help_line = self._declared_elsewhere(name)
        if help_line is not None:
            diagnostic = diagnostic.help(help_line)
        diagnostic.emit()

    def _declared_elsewhere(self, name: str) -> Optional[str]:
        """Where a name that reaches nothing here IS declared, or None (section 6).

        Two producers can hold a name a unit cannot write: another unit's constant,
        which an import would bring, and another unit's `unsafe external` block, which
        nothing can bring -- a block binds its namespace where it is written.
        """
        from sushi_lang.semantics.namespaces import import_help
        scope = self.namespaces.scope
        owner = next(iter(scope.declaring_units(name, self.constants.by_unit)), None)
        if owner is not None:
            return import_help(owner, tables=self.unit_namespaces)
        elsewhere = self._namespace_bound_elsewhere(name)
        if elsewhere is None:
            return None
        return (f"unit '{elsewhere}' binds the namespace '{name}'; an `unsafe external` "
                f"block binds its namespace in the unit that writes it")

    def _namespace_bound_elsewhere(self, name: str) -> Optional[str]:
        """The unit whose `unsafe external` block binds this namespace, if another does.

        A namespace is a name of the unit whose block binds it (#503, #1314), so a
        name that reaches nothing here can still be a namespace next door -- and saying
        so is the difference between "undeclared" and "declared, elsewhere".
        """
        if not self.external_table.is_namespace(name):
            return None
        return next((sig.unit_name for sig in self.external_table.records(name)
                     if sig.unit_name is not None), None)

    def _borrow_variable(self, name: str, mode: str,
                         usage_span: Optional[Span] = None) -> None:
        """A borrow needs storage. Mark it used, or say which way this name is none."""
        for i in range(len(self.scopes) - 1, -1, -1):
            if name in self.scopes[i]:
                self.scopes[i][name].used = True
                self._record_capture(name, i, usage_span)
                return

        rung = self._rung_of(name)
        if rung is BareName.TYPE:
            # The same ladder the value position walks (#600). A type name reached
            # CE2400 for an enum and CE1001 for a struct, and neither is the fault:
            # nothing about a type name would be borrowable if it were a local.
            self._reject_type_as_value(name, usage_span)
        elif rung is BareName.NOTHING:
            self.err.emit(er.ERR.CE1001, usage_span, name=name)
        elif rung not in _RECORDS_THE_BORROW_PASS_READS:
            # A function value and a namespace are storage of no kind.
            reject_borrow_of_constant(self.err, name, None, usage_span, mode=mode,
                                      no_frame_slot=True)

    def _record_capture(self, name: str, resolved_index: int, span: Optional[Span]) -> None:
        """Record `name` as a capture for every enclosing lambda it is free in."""
        for col in self._capture_collectors:
            if resolved_index < col['boundary'] and name not in col['captures']:
                col['captures'][name] = Capture(name, self.scopes[resolved_index][name].local)

    def _check_lambda(self, lam: Lambda) -> None:
        """Scope-check a lambda body and record its captured free names."""
        boundary = len(self.scopes)
        collector: dict = {'boundary': boundary, 'captures': {}}
        self._capture_collectors.append(collector)
        self._push_scope()
        for p in lam.params:
            self._declare_variable(p, p.name, p.name_span, written_binder(lam, p.name),
                                   kind="parameter")
        with self._fresh_loop_context():
            if isinstance(lam.body, Block):
                self._check_block(lam.body)
            else:
                self._check_expression(lam.body)
        self._pop_scope()
        self._capture_collectors.pop()
        self._out.captures(lam, tuple(collector['captures'].values()))

    def _check_constant(self, const: ConstDef) -> None:
        """Check a constant definition - validate the value expression."""
        with self._bindings_of(const):
            self._check_expression(const.value)

    def _check_function(self, func: FuncDef) -> None:
        """Check a function definition."""
        with self._reports_of(func), self._bindings_of(func):
            self._check_function_body(func)

    def _check_function_body(self, func: FuncDef) -> None:
        # Whether this body is one of many copies of one source (#648). One seam, set
        # on every entry, so an ordinary body clears what a copied one set.
        self.reporter.enter_body(func)
        self._push_scope()
        self._pack_names = func.pack_names
        self._type_params = _written_type_params(func.type_params)

        # A plain function has no receiver; a stale flag from a previously checked
        # `poke self` method must not make `self := v` legal here (#327).
        self._self_is_poke = False

        for param in func.params:
            # Synthesized pack fan-out params carry user-invisible names, so they are
            # declared with no span and the implicit-variable exemption suppresses CW1001.
            span = None if param.is_pack else param.name_span
            self._declare_variable(param, param.name, span, kind="parameter",
                                   told=True)

        with self._fresh_loop_context():
            self._check_block(func.body)
        self._pop_scope()

    def _check_extension_method(self, ext: ExtendDef) -> None:
        """Check an extension method definition."""
        with self._reports_of(ext), self._bindings_of(ext, receiver=True):
            self._check_extension_body(ext)

    def _check_extension_body(self, ext: ExtendDef) -> None:
        self._push_scope()
        self._pack_names = ()
        self._type_params = _written_type_params(ext.type_params, ext.target_params)

        # Add implicit 'self' parameter first - this is the receiver of the method
        # It should not be declared explicitly by the user. A `poke self` receiver
        # (#327) is rebindable (`self := 0` writes the caller's primitive).
        self._self_is_poke = receiver_mode(ext.self_mode) is ParamMode.POKE
        self._declare_variable(ext, "self", None)

        for param in ext.params:
            self._declare_variable(param, param.name, param.name_span, kind="parameter",
                                   told=True)

        self._check_block(ext.body)
        self._pop_scope()

    def _check_perk_implementation(self, perk_impl: ExtendWithDef) -> None:
        """Check all methods in a perk implementation."""
        for method in perk_impl.methods:
            with self._reports_of(method), self._bindings_of(method, receiver=True):
                self._check_perk_method(method, perk_impl.target_params)

    def _check_perk_method(self, method: FuncDef,
                           target_params: Tuple[Optional[BoundedTypeParam], ...] = (),
                           type_names: frozenset[str] = frozenset()) -> None:
        """One method body of a perk implementation, or one default body of a perk.
        `type_names` holds `Self` for a default body: there it is a type parameter."""
        # Whether this body is one of many copies of one source (#800).
        self.reporter.enter_body(method)
        self._push_scope()
        self._pack_names = ()
        self._type_params = (_written_type_params(method.type_params, target_params)
                             | type_names)

        # The implicit 'self' parameter: the target type instance. `poke self` (#327)
        # makes it rebindable, as in extension methods. A static method has no receiver;
        # `self` is declared for it only so that a `self` in its body is the one error
        # CE0134 of the collect pass, and not CE1001 too (as for an extension static).
        self._self_is_poke = receiver_mode(method.self_mode) is ParamMode.POKE
        self._declare_variable(method, "self", None)

        for param in method.params:
            self._declare_variable(param, param.name, param.name_span, kind="parameter")

        self._check_block(method.body)
        self._pop_scope()

    def _check_block(self, block: Block) -> None:
        """Check a block of statements.

        The copies of an `expand` body stand in this block after the unroll, and each
        copy is the written body's inner scope: it gets a scope of its own (#1022).
        """
        copies: Tuple[int, ...] = ()
        for stmt in block.statements:
            copies = self._enter_copies(copies, stmt.expand_copies)
            self._check_statement(stmt)
        self._enter_copies(copies, ())

    def _enter_copies(self, open_copies: Tuple[int, ...],
                      copies: Tuple[int, ...]) -> Tuple[int, ...]:
        """Close the copy scopes ``copies`` leaves and open the ones it enters."""
        common = 0
        for opened, entered in zip(open_copies, copies, strict=False):
            if opened != entered:
                break
            common += 1
        for _ in open_copies[common:]:
            self._pop_scope()
        for _ in copies[common:]:
            self._push_scope()
        return copies

    def _check_statement(self, stmt: Stmt) -> None:
        """Check a statement. The table below says which arm, and it is keyed on the TYPE.

        The dispatch read `_check_` plus the lowercased class name off `self` until #686.
        A node class RENAME then silently moved every statement of that kind to the
        backstop, and a class whose lowercased name collided with another arm's ran the
        WRONG arm with no signal at all -- `Lambda` and `_check_lambda` are one pair that
        is already written. A table keyed on the class object answers both at import time.
        """
        handler = _STATEMENT_HANDLERS.get(type(stmt))
        if handler is not None:
            handler(self, stmt)
            return
        # NOT a silent fall-through (#245): a statement with no handler got NO scope
        # analysis, the class the backstop of the borrow pass closes. The CI gate is
        # tests/unit/test_scope_dispatch_is_total.py; this is the backstop.
        er.raise_internal_error("CE0130", span=getattr(stmt, "loc", None),
                                node=type(stmt).__name__)

    def _check_let(self, stmt: Let) -> None:
        """Check a let statement. A synthesized `Let` with no written name is never CW1001."""
        self._declare_variable(stmt, stmt.name,
                               stmt.loc if stmt.name_span is not None else None,
                               written_let(stmt))
        self._check_expression(stmt.value)
        for binder in destructure_binders(stmt.targets):
            self._declare_variable(binder, binder.name,
                                   binder.loc if binder.name_span is not None else None)

    def _check_rebind(self, stmt: Rebind) -> None:
        """Check a rebind statement."""
        from sushi_lang.semantics.ast import Name, MemberAccess

        # Extract the variable name from the target
        # For simple rebind (x := value), target is a Name
        # For field rebind (obj.field := value), target is a MemberAccess
        if isinstance(stmt.target, Name):
            var_name = stmt.target.id
            # Not allowed for the read-only receiver, but a `poke self` method writes its
            # primitive receiver exactly this way (#327).
            if var_name == "self" and not self._self_is_poke:
                self.err.emit(er.ERR.CE1002, stmt.loc, name=var_name)
            else:
                self._use_variable(var_name, stmt.loc, is_rebind=True)
            self._resolve(stmt.target, var_name)
        elif isinstance(stmt.target, MemberAccess):
            self._check_expression(stmt.target)
        else:
            self._check_expression(stmt.target)

        self._check_expression(stmt.value)

    def _check_return(self, stmt: Return) -> None:
        """Check a return statement."""
        self._check_expression(stmt.value)

    def _check_print(self, stmt: Print) -> None:
        """Check a print statement."""
        self._check_expression(stmt.value)

    def _check_println(self, stmt: PrintLn) -> None:
        """Check a print statement."""
        self._check_expression(stmt.value)

    def _check_assert(self, stmt: Assert) -> None:
        """Check an assert statement: the condition, then the message."""
        self._check_expression(stmt.cond)
        if stmt.message is not None:
            self._check_expression(stmt.message)

    def _check_exprstmt(self, stmt: ExprStmt) -> None:
        """Check an expression statement."""
        self._check_expression(stmt.expr)

    def _check_if(self, stmt: If) -> None:
        """Check an if statement."""
        for condition, block in stmt.arms:
            self._check_expression(condition)
            self._check_scoped_block(block)

        if stmt.else_block:
            self._check_scoped_block(stmt.else_block)

    def _check_while(self, stmt: While) -> None:
        """Check a while statement."""
        self._check_expression(stmt.cond)
        self._loop_depth += 1
        self._check_scoped_block(stmt.body)
        self._loop_depth -= 1

    def _check_foreach(self, stmt: Foreach) -> None:
        """Check a foreach statement."""
        self._check_expression(stmt.iterable)

        # A `poke` element binding writes through a pointer into the container's storage,
        # so the container must be a LOCAL: a constant lives in `.rodata`, where a store is
        # undefined behaviour rather than a diagnostic. This pass owns "what kind of name is
        # this" (#330), so the rejection is CE2400. A TYPE name is not in the set: the
        # walk above already read the iterable and said CE2105 about it, and one fault
        # gets one diagnostic.
        if receiver_mode(stmt.item_borrow) is ParamMode.POKE:
            root = walk_place(stmt.iterable, Step.CALL).name
            if (root is not None
                    and self._rung_of(root.id) in _NOT_A_POKE_CONTAINER):
                reject_borrow_of_constant(
                    self.err, root.id, self._const_sig(root.id),
                    stmt.item_borrow_span or stmt.loc, mode=stmt.item_borrow,
                    no_frame_slot=True)

        self._push_scope()
        self._declare_variable(stmt, stmt.item_name, stmt.item_name_span,
                               written_binder(stmt, stmt.item_name))
        self._loop_depth += 1
        self._check_block(stmt.body)
        self._loop_depth -= 1
        self._pop_scope()

    def _check_expand(self, stmt: Expand) -> None:
        """Check an expand statement (compile-time pack expansion)."""
        self._check_expression(stmt.iterable)
        self._push_scope()
        self._declare_variable(stmt, stmt.var, stmt.var_span)
        self._check_block(stmt.body)
        self._pop_scope()

    def _check_match(self, stmt: Match) -> None:
        """Check a match statement."""
        self._check_expression(stmt.scrutinee)

        for arm in stmt.arms:
            self._check_match_arm(arm)

    def _check_match_arm(self, arm: MatchArm) -> None:
        """Check a match arm with pattern bindings (supports nested patterns)."""
        self._push_scope()

        for name, owner, span in pattern_bindings(arm.pattern):
            self._declare_variable(owner, name, span, written_binder(owner, name))
        # A name that only a later `|` alternative binds is the fault CE2126 reports. It
        # is declared here as read, so that one fault gives one diagnostic. A name that
        # the first alternative binds is the same local in each alternative.
        for name, owner, span in pattern_bindings(arm.pattern, every_alternative=True):
            if name not in self.scopes[-1]:
                self._declare_variable(owner, name, span, written_binder(owner, name))
                self.scopes[-1][name].used = True
            else:
                self._out.same_local(owner, name, self.scopes[-1][name].local)

        if isinstance(arm.body, Block):
            self._check_block(arm.body)
        elif isinstance(arm.body, Expr):
            self._check_expression(arm.body)

        self._pop_scope()

    def _check_break(self, stmt: Break) -> None:
        """Check a break statement (only legal inside a loop)."""
        if self._loop_depth == 0:
            self.err.emit(er.ERR.CE1003, stmt.loc)

    def _check_continue(self, stmt: Continue) -> None:
        """Check a continue statement (only legal inside a loop)."""
        if self._loop_depth == 0:
            self.err.emit(er.ERR.CE1003, stmt.loc)

    def _check_scoped_block(self, block: Block) -> None:
        """Check a block with its own scope."""
        self._push_scope()
        self._check_block(block)
        self._pop_scope()

    def _check_expression(self, expr: Expr) -> None:
        """Check an expression. The table below says which arm, and it is keyed on the TYPE.

        The statement dispatch above and this one read the same shape, for the same
        reason (#686): a table keyed on the class object answers a rename at import
        time, and the backstop below is the one answer for a kind with no row.
        """
        handler = _EXPRESSION_HANDLERS.get(type(expr))
        if handler is not None:
            handler(self, expr)
            return
        # NOT a silent fall-through (#245): an expression node with no row got no usage
        # tracking, invisibly. The CI gate is
        # tests/unit/test_scope_dispatch_is_total.py; this is the backstop.
        er.raise_internal_error("CE0130", span=getattr(expr, "loc", None),
                                node=type(expr).__name__)

    def _check_leaf_expression(self, expr: Expr) -> None:
        """A kind with no sub-expression and no name to resolve: nothing to walk.

        `_LEAF_EXPRS` names every row that points here, and the gate holds each of them
        to it: a field that can hold an expression makes the node a subtree, not a leaf.
        """

    def _check_name(self, expr: Name) -> None:
        """A bare name in a VALUE position.

        The receiver arms below take the written-name positions, so section 8's ladder
        answers here (#600). A constant, a function value and a namespace are all names
        with no frame slot: not a variable, and not undeclared. The typecheck pass types
        the two that are values.
        """
        rung = self._rung_of(expr.id)
        if rung is BareName.LOCAL or rung is BareName.NOTHING:
            self._use_variable(expr.id, expr.loc)   # CE1001 when it is NOTHING
        elif rung is BareName.TYPE:
            self._reject_type_as_value(expr.id, expr.loc)
        self._resolve(expr, expr.id, rung)

    def _check_interpolated_string(self, expr: InterpolatedString) -> None:
        """Walk every hole; the literal parts between them are plain strings."""
        for part in expr.parts:
            if not isinstance(part, str):  # part is an Expr
                self._check_expression(part)

    def _check_array_literal(self, expr: ArrayLiteral) -> None:
        """Walk every element, and the repeat count an element may carry."""
        for element in expr.elements:
            self._check_expression(element.value)
            if element.count is not None:
                self._check_expression(element.count)

    def _check_tuple_literal(self, expr: TupleLiteral) -> None:
        for element in expr.elements:
            self._check_expression(element)

    def _check_index_access(self, expr: IndexAccess) -> None:
        self._check_expression(expr.array)
        self._check_expression(expr.index)

    def _check_unary_op(self, expr: UnaryOp) -> None:
        self._check_expression(expr.expr)

    def _check_binary_op(self, expr: BinaryOp) -> None:
        self._check_expression(expr.left)
        self._check_expression(expr.right)

    def _check_call(self, expr: Call) -> None:
        """A callee that is a bound local is a function VALUE, so it is a use.

        A NAME that is not a bound local names a function, which is no variable use. Every
        other callee is an expression like any other (#1067): a lambda there records its
        captures, and each name in a call result is resolved and used.
        """
        if isinstance(expr.callee, Name):
            if self._is_bound_local(expr.callee.id):
                self._use_variable(expr.callee.id, expr.callee.loc)
            self._resolve(expr.callee, expr.callee.id, self._callee_rung(expr.callee.id))
        else:
            self._check_expression(expr.callee)
        for arg in expr.args:
            self._check_expression(arg)

    def _check_method_call(self, expr: MethodCall) -> None:
        """A TYPE name as receiver is a written-name position, not a value.

        The call is then a variant construction (`Result.Ok()`) or a static. The same
        test the `DotCall` arm applies, and for the same reason.
        """
        if isinstance(expr.receiver, Name) and self._names_a_type(expr.receiver.id):
            self._resolve(expr.receiver, expr.receiver.id, BareName.TYPE)
        else:
            self._check_expression(expr.receiver)

        for arg in expr.args:
            self._check_expression(arg)

    def _check_dot_call(self, expr: DotCall) -> None:
        """The unified `X.Y(args)` node: a constructor, a static, or a method call."""
        if isinstance(expr.receiver, Name):
            receiver_name = expr.receiver.id
            # Local-wins (#296): a bound local shadows an enum or generic-struct
            # name, so the receiver is a variable use.
            if self._is_bound_local(receiver_name):
                self._check_expression(expr.receiver)
            elif expr.receiver_type is not None or receiver_name in self._type_params:
                # A type parameter, or `Self` (#1475). In a copy of a template the field
                # holds the type; in the template the name is a type parameter of the
                # body. The type parameter is the nearer binding, so it wins over a
                # namespace alias of the name too, in the template and in the copy alike.
                self._resolve(expr.receiver, receiver_name, BareName.TYPE)
            elif self._is_namespace(receiver_name):
                self._resolve(expr.receiver, receiver_name, BareName.NAMESPACE)
            elif self._names_a_type(receiver_name):
                # A TYPE name in a receiver position: the call is a variant
                # construction or a static method (#542, ruling Q1). Whether
                # this type has one is the typecheck pass's answer (CE2102 /
                # CE2045) -- "undeclared identifier" was wrong about the one
                # thing it named, because the fault is the POSITION.
                self._resolve(expr.receiver, receiver_name, BareName.TYPE)
            else:
                self._check_expression(expr.receiver)
        else:
            self._check_expression(expr.receiver)

        for arg in expr.args:
            self._check_expression(arg)

    def _check_dynamic_array_from(self, expr: DynamicArrayFrom) -> None:
        self._check_expression(expr.elements)

    def _check_cast(self, expr: CastExpr) -> None:
        self._check_expression(expr.expr)

    def _check_member_access(self, expr: MemberAccess) -> None:
        """Two written-name receivers, and neither is a value.

        `geo.MAX_DEPTH` reads a namespace; `Color.Red` names a payload-less VARIANT,
        which is the position CE2105 must not reach. A local named `geo` or `Color`
        wins, which is what both tests ask.

        Only an ENUM name, and not every type name: a struct's dot in a MEMBER position
        reaches nothing at all -- a field needs an instance and a static needs a call --
        so `Point.x` is a value position after all, and letting it through reached the
        emitter as CE0056.
        """
        receiver = expr.receiver
        if (isinstance(receiver, Name) and expr.receiver_type is not None
                and not self._is_bound_local(receiver.id)):
            # `Self.Nothing` in a perk implementation (#1475): `Self` is the target, so
            # the member is a variant when the target is an enum, as `Opt.Nothing` is.
            # Any other target is a type where a value belongs, as `Point.x` is.
            from sushi_lang.semantics.receiver import written_name_of
            name = written_name_of(expr.receiver_type)
            if name is None or not self._names_an_enum(name):
                self._reject_type_as_value(receiver.id, receiver.loc)
            self._resolve(receiver, receiver.id, BareName.TYPE)
        elif isinstance(receiver, Name) and self._is_namespace(receiver.id):
            self._resolve(receiver, receiver.id, BareName.NAMESPACE)
        elif isinstance(receiver, Name) and self._names_an_enum(receiver.id):
            self._resolve(receiver, receiver.id, BareName.TYPE)
        else:
            self._check_expression(receiver)

    def _check_enum_constructor(self, expr: EnumConstructor) -> None:
        """The AST builder spells `Result.Ok(42)` and `x.realise(0)` with one node.

        So a receiver naming a VARIABLE is really a method call. The AST cannot be
        rewritten mid-walk, so the receiver is marked used and the arguments are walked.
        """
        if self._is_bound_local(expr.enum_name):
            self._use_variable(expr.enum_name, expr.enum_name_span)
            self._resolve(expr, expr.enum_name, BareName.LOCAL)
        else:
            self._resolve(expr, expr.enum_name, BareName.TYPE)

        for arg in expr.args:
            self._check_expression(arg)

    def _check_try(self, expr: TryExpr) -> None:
        self._check_expression(expr.expr)

    def _check_borrow(self, expr: Borrow) -> None:
        """What is borrowed is the ROOT of the place.

        `peek cfg.port` borrows out of `cfg`, so the whole chain resolves through this
        one arm. That is what gives `peek nope.x` a single diagnostic instead of two.
        """
        walked = walk_place(expr.expr, Step.MEMBER)
        base = walked.name
        if base is not None and not (walked.path and self._is_namespace(base.id)):
            self._borrow_variable(base.id, expr.mutability, base.loc)
            self._resolve(base, base.id)
        else:
            # `poke geo.count` reads a namespace: the MemberAccess arm resolves
            # it, and the typecheck pass says whether the member has an address.
            # Not a place at all (a call result, a literal). The borrow pass rejects it as
            # CE2404; here it is just an ordinary expression to walk.
            self._check_expression(expr.expr)

    def _check_range(self, expr: RangeExpr) -> None:
        self._check_expression(expr.start)
        if expr.end is not None:
            self._check_expression(expr.end)

    def _check_spread(self, expr: Spread) -> None:
        self._check_expression(expr.value)


# The statement dispatch, keyed on the node CLASS (#686). One row per direct subclass of
# `Stmt`, and `tests/unit/test_scope_dispatch_is_total.py` is the gate that keeps it
# complete in both directions. A `FuncDef` has no row on purpose: `function_def` at
# statement position is refused while the AST is built (CE6101), so one never arrives.
_STATEMENT_HANDLERS: Dict[type, Callable[[ScopeAnalyzer, Any], None]] = {
    Let: ScopeAnalyzer._check_let,
    Rebind: ScopeAnalyzer._check_rebind,
    ExprStmt: ScopeAnalyzer._check_exprstmt,
    Return: ScopeAnalyzer._check_return,
    Print: ScopeAnalyzer._check_print,
    PrintLn: ScopeAnalyzer._check_println,
    Assert: ScopeAnalyzer._check_assert,
    If: ScopeAnalyzer._check_if,
    While: ScopeAnalyzer._check_while,
    Foreach: ScopeAnalyzer._check_foreach,
    Expand: ScopeAnalyzer._check_expand,
    Match: ScopeAnalyzer._check_match,
    Break: ScopeAnalyzer._check_break,
    Continue: ScopeAnalyzer._check_continue,
}

# The expression kinds with nothing to walk: no sub-expression field, and no name this
# pass resolves. They share one arm, and the gate holds each of them to being a leaf --
# a field added to one that can hold an expression is a subtree this walk would skip.
_LEAF_EXPRS: frozenset[type] = frozenset({
    IntLit, FloatLit, BoolLit, CharLit, StringLit, BlankLit, DynamicArrayNew,
})

# The expression dispatch, the statement table's shape. One row per member of the `Expr`
# union, and `tests/unit/test_scope_dispatch_is_total.py` keeps it complete in both
# directions.
_EXPRESSION_HANDLERS: Dict[type, Callable[[ScopeAnalyzer, Any], None]] = {
    Name: ScopeAnalyzer._check_name,
    InterpolatedString: ScopeAnalyzer._check_interpolated_string,
    ArrayLiteral: ScopeAnalyzer._check_array_literal,
    IndexAccess: ScopeAnalyzer._check_index_access,
    UnaryOp: ScopeAnalyzer._check_unary_op,
    BinaryOp: ScopeAnalyzer._check_binary_op,
    Call: ScopeAnalyzer._check_call,
    MethodCall: ScopeAnalyzer._check_method_call,
    DotCall: ScopeAnalyzer._check_dot_call,
    DynamicArrayFrom: ScopeAnalyzer._check_dynamic_array_from,
    CastExpr: ScopeAnalyzer._check_cast,
    MemberAccess: ScopeAnalyzer._check_member_access,
    EnumConstructor: ScopeAnalyzer._check_enum_constructor,
    TryExpr: ScopeAnalyzer._check_try,
    Borrow: ScopeAnalyzer._check_borrow,
    RangeExpr: ScopeAnalyzer._check_range,
    Spread: ScopeAnalyzer._check_spread,
    Lambda: ScopeAnalyzer._check_lambda,
    TupleLiteral: ScopeAnalyzer._check_tuple_literal,
    **{kind: ScopeAnalyzer._check_leaf_expression for kind in _LEAF_EXPRS},
}


def _written_type_params(*lists) -> frozenset[str]:
    """The names of the type parameters that a body may write before a dot: each list of
    `BoundedTypeParam` (or None entries), with no pack."""
    return frozenset(param.name for written in lists for param in written or ()
                     if param is not None and not param.is_pack)
