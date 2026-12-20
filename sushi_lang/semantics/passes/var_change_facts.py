"""What one body does to the unit `var`s: the changes that it writes and the calls that it
makes, for the summary of `var_changes.py`.

The walk is the structural walk of the AST (`ast_walk.children`), so it enters each node. A
node with a row in `READERS` adds what it does itself. The walk knows the written types only.
A receiver whose type it does not know is an unknown target, and a call of one counts as a
call of each method of the name.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, NamedTuple, Optional

from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics import ast as a
from sushi_lang.semantics.ast_walk import children
from sushi_lang.semantics.conversions import CONVERSION_METHOD
from sushi_lang.semantics.generics.iterators import (
    CONSUMERS, CONTAINER_ITERATORS, ITERATOR_BASE, NEXT, TEXT_ITERATORS)
from sushi_lang.semantics.generics.types import GenericTypeRef
from sushi_lang.semantics.method_effects import effect_of
from sushi_lang.semantics.passes.borrow.state import ANY_SLOT, Place
from sushi_lang.semantics.param_modes import ParamMode, receiver_mode
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.type_predicates import is_instance_of
from sushi_lang.semantics.typesys import (
    ArrayType, BuiltinType, DynamicArrayType, EnumType, FunctionType, ReferenceType,
    StructType, Type, UnknownType, deref_type)
from sushi_lang.semantics.unit_symbols import emitted_symbol

from .scope_bindings import binders_of
from .var_changes import (
    CALLS_NO_CONTRACT, COMPARISONS, BodyFacts, Declaration, FunctionCall, LambdaBody,
    MethodCall, ProgramTypes, Target, UnitFacts, ValueCall, VarChange, VarChangeSummary,
    has_type_arguments)

if TYPE_CHECKING:
    from sushi_lang.semantics.tables import SymbolTables

# The built-in calls that answer storage of their receiver, so a write through one is a
# write of the receiver.
_GET_OUTS = frozenset({"get", "first", "last", "get_or_insert", "or_err"})
# The built-in methods of an iterator that call what the iterator holds while they run.
_CALLS_A_FUNCTION = CONSUMERS | {NEXT}


class VarPlace(NamedTuple):
    """A place under a `var`, with its type (None when the walk does not know it)."""
    symbol: str
    place: Place
    ty: Optional[Type]


def target_of_declaration(types: ProgramTypes, unit: str, decl: Any, owner: Any) -> Declaration:
    """The name that a call of a declaration has in the summary. A default body of a perk has
    no target type, so it answers for every type."""
    if isinstance(decl, a.ExtendDef):
        return MethodCall(decl.name, types.base_of(decl.target_type))
    if owner is None:
        return FunctionCall(unit, decl.name)
    return MethodCall(decl.name, types.base_of(getattr(owner, "target_type", None)))


def read_body(summary: VarChangeSummary, tables: SymbolTables, unit: str, decl: Any, owner: Any,
              facts: BodyFacts) -> None:
    """Fill `facts` from the body of one declaration."""
    reader = _BodyReader(summary, tables, unit, facts)
    receiver = decl.target_type if isinstance(decl, a.ExtendDef) else getattr(
        owner, "target_type", None)
    reader.enter_callable(decl, receiver)
    reader.visit(decl.body)
    summary.units.setdefault(unit, UnitFacts()).calls.update(facts.calls)


class _BodyReader:
    """The walk of one body. A lambda in it is a body of its own."""

    def __init__(self, summary: VarChangeSummary, tables: SymbolTables, unit: str,
                 facts: BodyFacts) -> None:
        assert summary.types is not None
        self.summary, self.types = summary, summary.types
        self.tables, self.unit, self.facts = tables, unit, facts
        self.namespaces = tables.namespaces.get(unit)
        self.named = summary.units.setdefault(unit, UnitFacts()).named
        self.scopes: list[dict[str, Optional[Type]]] = [{}]
        # The nodes whose value goes to an owner, so the statement does not drop it.
        self.kept: set[int] = set()

    # -- names ----------------------------------------------------------------------------

    def enter_callable(self, decl: Any, receiver: Optional[Type]) -> None:
        self.scopes[-1]["self"] = receiver
        for param in decl.params:
            self.scopes[-1][param.name] = param.ty
            if param.is_nom:
                self.drop(param.ty)
        if receiver_mode(decl.self_mode) is ParamMode.NOM:
            self.drop(receiver)

    def is_local(self, name: str) -> bool:
        return any(name in scope for scope in self.scopes)

    def local_type(self, name: str) -> Optional[Type]:
        return next((scope[name] for scope in reversed(self.scopes) if name in scope), None)

    def constant(self, name: str) -> Any:
        """The record of a constant or a `var` that a bare name reaches, or None."""
        if self.is_local(name):
            return None
        if self.namespaces is None:
            return self.tables.constants.lookup(name, self.unit)
        return self.namespaces.constant_record(name, self.tables.constants)

    def member(self, node: Any, name: str) -> Any:
        """The binding of `alias.name`, or None when `node` is no alias of the unit."""
        if (not isinstance(node, a.Name) or self.namespaces is None
                or self.is_local(node.id) or self.constant(node.id) is not None):
            return None
        return self.namespaces.lookup(node.id, name)

    def function(self, name: str) -> Any:
        """The record of the free function that a bare name reaches, or None."""
        scope = None if self.namespaces is None else self.namespaces.scope
        return (self.tables.funcs.lookup(name, self.unit, scope)
                or self.tables.generic_funcs.lookup(name, self.unit, scope))

    # -- places and types -------------------------------------------------------------------

    def place_of(self, expr: Any) -> Optional[VarPlace]:
        """The place under a `var` that `expr` names or reads out of, or None."""
        if isinstance(expr, a.Borrow):
            expr = expr.expr
        walked = walk_place(
            expr, Step.MEMBER | Step.INDEX | Step.CALL | Step.TRY,
            crosses_call=lambda call: call.method in _GET_OUTS | CONTAINER_ITERATORS)
        if walked.name is None:
            return None
        path = list(reversed(walked.path))
        record = self.constant(walked.name.id)
        if record is None and path and isinstance(path[0], a.MemberAccess):
            binding = self.member(walked.name, path[0].member)
            record = binding.record if binding is not None and binding.kind == "constant" else None
            path = path[1:]
        if record is None or not record.is_var or not self.types.owns(record.const_type):
            return None
        symbol = emitted_symbol(record.name, record.unit_name)
        self.named.add(symbol)
        steps: list[str] = []
        ty: Optional[Type] = record.const_type
        for step in path:
            if isinstance(step, a.MemberAccess):
                steps.append(step.member)
                ty = self.field_type(ty, step.member)
            elif isinstance(step, a.IndexAccess):
                if not step.is_slice:
                    steps.append(ANY_SLOT)
                    ty = self.element_type(ty)
            else:
                return VarPlace(symbol, Place(tuple(steps)), None)
        return VarPlace(symbol, Place(tuple(steps), exact=True), ty)

    def field_type(self, ty: Optional[Type], name: str) -> Optional[Type]:
        found = self.types.resolve(deref_type(ty))
        return found.get_field_type(name) if isinstance(found, StructType) else None

    def element_type(self, ty: Optional[Type]) -> Optional[Type]:
        found = self.types.resolve(deref_type(ty))
        if isinstance(found, (ArrayType, DynamicArrayType)):
            return found.base_type
        if is_instance_of(found, "List"):
            return (found.generic_args or (None,))[0]  # type: ignore[union-attr]
        if isinstance(found, GenericTypeRef) and found.base_name == "List":
            return found.type_args[0]
        return BuiltinType.CHAR if found is BuiltinType.STRING else None

    def type_of(self, expr: Any) -> Optional[Type]:
        """The type of an expression when the written types give it, else None."""
        match expr:
            case a.Name():
                if self.is_local(expr.id):
                    return self.local_type(expr.id)
                record = self.constant(expr.id)
                return None if record is None else record.const_type
            case a.MemberAccess():
                binding = self.member(expr.receiver, expr.member)
                if binding is not None:
                    return getattr(binding.record, "const_type", None)
                return self.field_type(self.type_of(expr.receiver), expr.member)
            case a.IndexAccess():
                base = self.type_of(expr.array)
                return base if expr.is_slice else self.element_type(base)
            case a.Borrow():
                return self.type_of(expr.expr)
            case a.TryExpr():
                return self.payload_type(self.type_of(expr.expr))
            case a.IntLit() | a.FloatLit():
                return BuiltinType.I64
            case a.BoolLit():
                return BuiltinType.BOOL
            case a.CharLit():
                return BuiltinType.CHAR
            case a.StringLit() | a.InterpolatedString():
                return BuiltinType.STRING
            case a.BinaryOp():
                return (BuiltinType.BOOL if expr.op in COMPARISONS
                        else self.type_of(expr.left))
            case a.UnaryOp():
                return self.type_of(expr.expr)
            case a.CastExpr():
                return expr.target_type
            case a.Call() if isinstance(expr.callee, a.Name):
                return self.answer_type(expr.callee.id, self.function(expr.callee.id))
            case a.DotCall() | a.MethodCall():
                binding = self.member(expr.receiver, expr.method)
                if binding is not None:
                    return self.answer_type(expr.method, binding.record)
                if expr.method == "clone":
                    return self.type_of(expr.receiver)
        return None

    def answer_type(self, name: str, sig: Any) -> Optional[Type]:
        """What a call of the function `sig` answers, or the struct that `name` constructs. A
        channel and a generic function give no type here."""
        if sig is None:
            return self.types.resolve(UnknownType(name)) if self.types.names_a_type(name) else None
        if getattr(sig, "type_params", None) or getattr(sig, "err_type", None) is not None:
            return None
        return deref_type(getattr(sig, "ret_type", None))

    def payload_type(self, ty: Optional[Type]) -> Optional[Type]:
        found = self.types.resolve(deref_type(ty))
        if isinstance(found, EnumType) and is_instance_of(found, "Result", "Maybe"):
            return (found.generic_args or (None,))[0]
        if isinstance(found, GenericTypeRef) and found.base_name in ("Result", "Maybe"):
            return found.type_args[0]
        return None

    # -- what a node adds ------------------------------------------------------------------

    def change(self, expr: Any, *, moves_storage: bool = True) -> None:
        """A write of the place of `expr`. A part that owns nothing frees nothing."""
        if isinstance(expr, a.TupleLiteral):
            for each in expr.elements:
                self.change(each)
            return
        found = self.place_of(expr)
        if found is None or not self.types.owns(found.ty):
            return
        self.facts.changes.add(VarChange(found.symbol, found.place, moves_storage))

    def change_items(self, iterable: Any) -> None:
        """A walk with a `poke` item writes the elements of its container."""
        container = (iterable.receiver if isinstance(iterable, (a.DotCall, a.MethodCall))
                     and iterable.method in CONTAINER_ITERATORS else iterable)
        found = self.place_of(container)
        if found is None or not self.types.owns(self.element_type(found.ty)):
            return
        place = found.place
        if place.exact:
            place = Place((*place.steps, ANY_SLOT))
        self.facts.changes.add(VarChange(found.symbol, place))

    def call(self, *targets: Target) -> None:
        self.facts.calls.update(targets)

    def drop(self, ty: Optional[Type]) -> None:
        self.facts.calls.update(self.summary.drops_of(ty, unknown_drops=False))

    def drop_held(self, expr: Any) -> None:
        """A drop of what the place `expr` holds. The walk can lose the type of the place, and
        then each `Drop` body counts."""
        ty = self.type_of(expr)
        if ty is None:
            self.call(MethodCall("drop"))
        self.drop(ty)

    def contracts(self, *exprs: Any) -> None:
        for expr in exprs:
            self.facts.calls.update(self.summary.contracts_of(self.type_of(expr)))

    def run_iterator(self, ty: Optional[Type]) -> None:
        """A walk of a value, or a method of the language that calls what the value holds."""
        base = self.types.base_of(ty)
        self.call(MethodCall(NEXT, None if base == ITERATOR_BASE else base))
        if base in (None, ITERATOR_BASE):
            self.call(ValueCall())

    def take_value(self, declaration: Declaration, arity: int) -> None:
        self.summary.values.setdefault(declaration, arity)

    # -- the walk --------------------------------------------------------------------------

    def visit(self, node: Any) -> None:
        reader = READERS.get(type(node))
        if reader is not None:
            reader(self, node)
        elif type(node) in PASSED_THROUGH:
            self.visit_parts(node)
        else:
            raise_internal_error("CE0000", span=node.loc,
                                 detail=f"the `effects` pass has no row for a "
                                        f"{type(node).__name__}")

    def visit_parts(self, node: Any) -> None:
        for child in children(node):
            self.visit(child)

    def keep(self, *exprs: Any) -> None:
        """The value of each expression goes to an owner."""
        for expr in exprs:
            while isinstance(expr, a.TryExpr):
                self.kept.add(id(expr))
                expr = expr.expr
            self.kept.add(id(expr))

    def pass_on(self, node: Any, parts: Any) -> None:
        """A construction that goes to an owner takes its parts with it."""
        if id(node) in self.kept:
            self.keep(*parts)


def _block(reader: _BodyReader, node: Any) -> None:
    reader.scopes.append({})
    reader.visit_parts(node)
    reader.scopes.pop()


def _bind(reader: _BodyReader, node: Any, types: Optional[dict[str, Optional[Type]]] = None
          ) -> None:
    """The binders of `node` are locals from here on (`binders_of`, the one list of them)."""
    for _owner, name in binders_of(node):
        reader.scopes[-1][name] = (types or {}).get(name)


def _let(reader: _BodyReader, node: a.Let) -> None:
    if isinstance(node.ty, ReferenceType):
        if node.ty.is_poke():
            reader.change(node.value)
    else:
        reader.drop(node.ty)
        if node.targets is None:
            reader.keep(node.value)
        else:
            reader.drop(reader.type_of(node.value))
    reader.visit(node.value)
    written = {node.name: node.ty}
    for target in a.destructure_binders(node.targets):
        written[target.name] = target.ty
        reader.drop(target.ty)
    _bind(reader, node, written)


def _rebind(reader: _BodyReader, node: a.Rebind) -> None:
    reader.change(node.target)
    reader.drop_held(node.target)
    reader.keep(node.value)
    reader.visit_parts(node)


def _return(reader: _BodyReader, node: a.Return) -> None:
    reader.keep(node.value)
    reader.visit_parts(node)


def _foreach(reader: _BodyReader, node: a.Foreach) -> None:
    if receiver_mode(node.item_borrow) is ParamMode.POKE:
        reader.change_items(node.iterable)
    elif isinstance(node.iterable, (a.Name, a.MemberAccess)):
        reader.change(node.iterable)
    if not _walks_a_builtin(reader, node.iterable):
        reader.run_iterator(reader.type_of(node.iterable))
    reader.drop(node.item_type)
    reader.visit(node.iterable)
    reader.scopes.append({})
    _bind(reader, node, {node.item_name: node.item_type})
    reader.visit(node.body)
    reader.scopes.pop()


def _walks_a_builtin(reader: _BodyReader, iterable: Any) -> bool:
    """A range, or a producer of the language over a container or a text: no body of the
    program runs for the walk."""
    if isinstance(iterable, a.RangeExpr):
        return True
    return (isinstance(iterable, (a.DotCall, a.MethodCall))
            and (iterable.method in CONTAINER_ITERATORS or iterable.method in TEXT_ITERATORS)
            and not reader.summary.declarations_of(MethodCall(
                iterable.method, reader.types.base_of(reader.type_of(iterable.receiver)))))


def _expand(reader: _BodyReader, node: a.Expand) -> None:
    reader.visit(node.iterable)
    reader.scopes.append({})
    _bind(reader, node)
    reader.visit(node.body)
    reader.scopes.pop()


def _match(reader: _BodyReader, node: a.Match) -> None:
    if any(_binds_poke(arm.pattern) for arm in node.arms):
        reader.change(node.scrutinee)
    reader.visit_parts(node)


def _binds_poke(pattern: Any) -> bool:
    if isinstance(pattern, a.RefBinding):
        return receiver_mode(pattern.mode) is ParamMode.POKE
    if (isinstance(pattern, a.OwnPattern)
            and receiver_mode(pattern.inner_borrow) is ParamMode.POKE):
        return True
    return isinstance(pattern, a.Node) and any(_binds_poke(each) for each in children(pattern))


def _arm(reader: _BodyReader, node: a.MatchArm) -> None:
    reader.scopes.append({})
    _bind(reader, node)
    reader.visit(node.body)
    reader.scopes.pop()


def _lambda(reader: _BodyReader, node: a.Lambda) -> None:
    """The body of a lambda runs at a call of its value, and not where it is written."""
    declaration = LambdaBody(len(reader.summary.bodies))
    outer, reader.facts = reader.facts, reader.summary.add(declaration)
    reader.take_value(declaration, len(node.params))
    reader.scopes.append({})
    for param in node.params:
        if param.is_nom:
            reader.drop(param.ty)
    _bind(reader, node, {param.name: param.ty for param in node.params})
    if not isinstance(node.body, a.Block):
        reader.keep(node.body)
    reader.visit(node.body)
    reader.scopes.pop()
    reader.summary.units[reader.unit].calls.update(reader.facts.calls)
    reader.facts = outer


def _borrow(reader: _BodyReader, node: a.Borrow) -> None:
    if receiver_mode(node.mutability) is ParamMode.POKE:
        reader.change(node.expr)
    reader.visit_parts(node)


def _name(reader: _BodyReader, node: a.Name) -> None:
    """A name in a position that is no callee: a read of a `var`, or a function as a value."""
    if reader.is_local(node.id):
        return
    if reader.place_of(node) is None:
        _take_function(reader, node.id, reader.function(node.id))


def _take_function(reader: _BodyReader, name: str, sig: Any) -> None:
    if sig is not None and hasattr(sig, "params"):
        reader.take_value(FunctionCall(sig.unit_name, name), len(sig.params))


def _member_access(reader: _BodyReader, node: a.MemberAccess) -> None:
    binding = reader.member(node.receiver, node.member)
    if binding is not None:
        reader.place_of(node)
        _take_function(reader, node.member, binding.record)
        return
    reader.visit_parts(node)


def _call(reader: _BodyReader, node: a.Call) -> None:
    callee = node.callee
    if not isinstance(callee, a.Name):
        reader.call(ValueCall(len(node.args)))
        reader.visit(callee)
    else:
        _call_name(reader, node, callee.id)
    for arg in node.args:
        reader.visit(arg)


def _call_name(reader: _BodyReader, node: a.Call, name: str) -> None:
    """A local that holds no function does not hide the function of its name, so both count."""
    sig = reader.function(name)
    if sig is not None:
        _call_function(reader, node, name, sig)
    if reader.is_local(name) or reader.constant(name) is not None:
        reader.call(ValueCall(len(node.args)))
    elif sig is None or reader.types.names_a_type(name):
        _construct_or_print(reader, node, name)


def _construct_or_print(reader: _BodyReader, node: Any, name: str) -> None:
    reader.pass_on(node, node.args)
    if not reader.types.names_a_type(name):
        reader.contracts(*node.args)
    elif id(node) not in reader.kept:
        reader.keep(*node.args)
        reader.drop(reader.types.resolve(UnknownType(name)))


def _call_function(reader: _BodyReader, node: Any, name: str, sig: Any) -> None:
    reader.call(FunctionCall(sig.unit_name, name))
    _take_answer(reader, node, getattr(sig, "ret_type", None) or getattr(sig, "ret", None),
                 getattr(sig, "err_type", None))
    if getattr(sig, "type_params", None):
        _hand_over(reader, node.args)


def _take_answer(reader: _BodyReader, node: Any, *answers: Optional[Type]) -> None:
    """The statement drops an answer that goes to no owner."""
    if id(node) not in reader.kept:
        for ty in answers:
            reader.drop(ty)


def _hand_over(reader: _BodyReader, args: Any) -> None:
    """A template names no type argument, so the type of what a call hands over tells which
    `Drop` body can run in it."""
    for arg in args:
        if isinstance(arg, a.Borrow):
            if receiver_mode(arg.mutability) is ParamMode.POKE:
                reader.drop_held(arg.expr)
        elif arg.nom_marked:
            reader.drop_held(arg)
            reader.keep(arg)


def _method_call(reader: _BodyReader, node: Any) -> None:
    """`x.m(...)`: behind an alias a function or a construction, on a type name a static or a
    variant, and on a value a method of its type, a function field or a built-in method."""
    binding = reader.member(node.receiver, node.method)
    if binding is not None:
        sig = binding.record
        if binding.kind in ("function", "generic function"):
            _call_function(reader, node, node.method, sig)
        elif binding.kind != "extern":
            _construct_or_print(reader, node, node.method)
    else:
        _dotted(reader, node)
        reader.visit(node.receiver)
    for arg in node.args:
        reader.visit(arg)


def _type_before_dot(reader: _BodyReader, node: Any) -> Optional[Type]:
    """The type that the receiver names, also behind an alias, or None for a value."""
    receiver = node.receiver
    if getattr(node, "receiver_type", None) is not None:
        return node.receiver_type
    if isinstance(receiver, a.MemberAccess):
        binding = reader.member(receiver.receiver, receiver.member)
        return (UnknownType(receiver.member)
                if binding is not None and binding.kind in ("struct", "enum", "type") else None)
    if (isinstance(receiver, a.Name) and not reader.is_local(receiver.id)
            and reader.constant(receiver.id) is None
            and reader.types.names_a_type(receiver.id)):
        return UnknownType(receiver.id)
    return None


def _dotted(reader: _BodyReader, node: Any) -> None:
    types, method = reader.types, node.method
    static = _type_before_dot(reader, node)
    ty = static if static is not None else reader.type_of(node.receiver)
    base = types.base_of(ty)
    target = MethodCall(method, base)
    reader.call(target)
    _hand_over(reader, node.args)
    for declared in reader.summary.declarations_of(target):
        _take_answer(reader, node, *reader.summary.answers.get(declared, ()))
    if static is not None:
        reader.pass_on(node, node.args)
        return
    reader.call(*_calls_of_a_field(reader, ty, method, len(node.args)))
    effect = effect_of(method)
    writes = _writes_its_receiver(reader, target)
    if effect.mutates or method == NEXT or writes:
        reader.change(node.receiver, moves_storage=effect.moves_storage or not effect.mutates)
    if (effect.drops_held or effect.gives_held and id(node) not in reader.kept
            or writes and has_type_arguments(types.resolve(deref_type(ty)))):
        reader.drop_held(node.receiver)
    if effect.consumes_args:
        reader.keep(*node.args)
    if method == "map_err":
        reader.call(ValueCall())
    elif method in _CALLS_A_FUNCTION and base in (None, ITERATOR_BASE):
        reader.run_iterator(None)
    if method not in CALLS_NO_CONTRACT or reader.summary.declarations_of(target):
        reader.contracts(node.receiver, *node.args)


def _writes_its_receiver(reader: _BodyReader, target: MethodCall) -> bool:
    return any(each in reader.summary.writers
               for each in reader.summary.declarations_of(target))


def _calls_of_a_field(reader: _BodyReader, ty: Optional[Type], name: str,
                      count: int) -> list[Target]:
    """`x.f(...)` through a field of a function type. A type with no field `f` has none."""
    found = reader.types.resolve(deref_type(ty))
    if isinstance(found, StructType) and not isinstance(
            found.get_field_type(name), FunctionType):
        return []
    if ty is not None and not isinstance(found, (StructType, UnknownType, GenericTypeRef)):
        return []
    return [ValueCall(count)] if name in reader.summary.function_fields else []


def _binary(reader: _BodyReader, node: a.BinaryOp) -> None:
    if node.op in COMPARISONS:
        reader.contracts(node.left)
    reader.visit_parts(node)


def _interpolation(reader: _BodyReader, node: Any) -> None:
    reader.contracts(*(part for part in node.parts if not isinstance(part, str)))
    reader.visit_parts(node)


def _print(reader: _BodyReader, node: Any) -> None:
    reader.contracts(node.value)
    reader.visit_parts(node)


def _convert(reader: _BodyReader, node: Any) -> None:
    reader.call(MethodCall(CONVERSION_METHOD))
    reader.visit_parts(node)


def _construct_parts(reader: _BodyReader, node: Any) -> None:
    reader.pass_on(node, children(node))
    reader.visit_parts(node)


#: What each node adds to the facts of its body. The gate
#: `tests/unit/test_var_change_walk_is_total.py` holds the two sets to every node of a body.
READERS: dict[type, Callable[[_BodyReader, Any], None]] = {
    a.Block: _block,
    a.Let: _let,
    a.Rebind: _rebind,
    a.Return: _return,
    a.Foreach: _foreach,
    a.Expand: _expand,
    a.Match: _match,
    a.MatchArm: _arm,
    a.Lambda: _lambda,
    a.Borrow: _borrow,
    a.Name: _name,
    a.MemberAccess: _member_access,
    a.Call: _call,
    a.DotCall: _method_call,
    a.MethodCall: _method_call,
    a.BinaryOp: _binary,
    a.InterpolatedString: _interpolation,
    a.Print: _print,
    a.PrintLn: _print,
    a.TryExpr: _convert,
    a.CastExpr: _convert,
    a.EnumConstructor: _construct_parts,
    a.TupleLiteral: _construct_parts,
    a.ArrayLiteral: _construct_parts,
    a.ArrayElement: _construct_parts,
    a.DynamicArrayFrom: _construct_parts,
}

#: The nodes of a body that add nothing themselves: the walk only goes into their parts.
PASSED_THROUGH: frozenset[type] = frozenset({
    a.ExprStmt, a.Assert, a.If, a.While, a.Break, a.Continue, a.IntLit, a.FloatLit, a.BoolLit,
    a.CharLit, a.BlankLit, a.StringLit, a.IndexAccess, a.UnaryOp, a.DynamicArrayNew,
    a.RangeExpr, a.Spread})
