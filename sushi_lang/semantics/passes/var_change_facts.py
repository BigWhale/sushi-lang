"""What one body does to the unit `var`s: the changes that it writes and the calls that it
makes, for the summary of `var_changes.py`.

The mechanism is in docs/internals/semantic-passes.md.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, NamedTuple, Optional

from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics import ast as a
from sushi_lang.semantics.ast_walk import children
from sushi_lang.semantics.conversions import CONVERSION_METHOD
from sushi_lang.semantics.generics.iterators import (
    CONSUMERS, CONTAINER_ITERATORS, ITERATOR_BASE, NEXT, TEXT_ITERATORS)
from sushi_lang.semantics.generics.contracts import DISPLAY
from sushi_lang.semantics.generics.types import GenericTypeRef, TypeParameter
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
    METHOD_CONTRACTS, OPERATOR_CONTRACTS, BodyFacts, Declaration, FunctionCall, LambdaBody,
    MethodCall, ProgramTypes, Target, UnitFacts, ValueCall, VarChange, VarChangeSummary,
    contracts_of_method, parameters_of, with_parameters)

if TYPE_CHECKING:
    from sushi_lang.semantics.tables import SymbolTables

# The built-in calls that answer storage of their receiver, so a write through one is a
# write of the receiver.
_GET_OUTS = frozenset({"get", "first", "last", "get_or_insert", "or_err"})
# The built-in methods of an iterator that call what the iterator holds while they run.
_CALLS_A_FUNCTION = CONSUMERS | {NEXT}
_PRINTS = frozenset({"print", "println"})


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
    reader = _BodyReader(summary, tables, unit, facts, parameters_of(decl, owner))
    receiver = decl.target_type if isinstance(decl, a.ExtendDef) else getattr(
        owner, "target_type", None)
    reader.enter_callable(decl, receiver)
    reader.visit(decl.body)
    summary.units.setdefault(unit, UnitFacts()).calls.update(facts.calls)


def read_initializer(summary: VarChangeSummary, tables: SymbolTables, unit: str,
                     value: Any) -> None:
    """The functions and the lambdas that the initializer of a constant or a `var` takes the
    value of. The compiler folds the initializer, so it runs nothing itself."""
    _BodyReader(summary, tables, unit, BodyFacts(), frozenset()).visit(value)


class _BodyReader:
    """The walk of one body. A lambda in it is a body of its own."""

    def __init__(self, summary: VarChangeSummary, tables: SymbolTables, unit: str,
                 facts: BodyFacts, parameters: frozenset[str]) -> None:
        assert summary.types is not None
        self.summary, self.types = summary, summary.types
        self.tables, self.unit, self.facts = tables, unit, facts
        self.namespaces = tables.namespaces.get(unit)
        self.parameters = parameters
        self.named = summary.units.setdefault(unit, UnitFacts()).named
        self.scopes: list[dict[str, Optional[Type]]] = [{}]
        # The nodes whose value goes to an owner, so the statement does not drop it.
        self.kept: set[int] = set()

    # -- names ----------------------------------------------------------------------------

    def enter_callable(self, decl: Any, receiver: Optional[Type]) -> None:
        receiver = self.written(receiver)
        self.scopes[-1]["self"] = receiver
        for param in decl.params:
            ty = self.scopes[-1][param.name] = self.written(param.ty)
            if param.is_nom:
                self.drop(ty)
        if receiver_mode(decl.self_mode) is ParamMode.NOM:
            self.drop(receiver)

    def written(self, ty: Optional[Type]) -> Optional[Type]:
        """A type as this body writes it, with its type parameters."""
        return with_parameters(ty, self.parameters)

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

    def functions(self, name: str) -> list[Any]:
        """The records of the free functions that a bare name can reach: a concrete one and a
        generic one."""
        scope = None if self.namespaces is None else self.namespaces.scope
        return [found for table in (self.tables.funcs, self.tables.generic_funcs)
                if (found := table.lookup(name, self.unit, scope)) is not None]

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
        if record is None or not record.is_var:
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
        """The type of an expression when the source states it, else None. A wrong answer
        makes the set too small, so each row answers a declared type and guesses nothing. A
        borrow has the type of its place."""
        return deref_type(self._stated_type(expr))

    def _stated_type(self, expr: Any) -> Optional[Type]:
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
            case a.BoolLit():
                return BuiltinType.BOOL
            case a.CharLit():
                return BuiltinType.CHAR
            case a.StringLit() | a.InterpolatedString():
                return BuiltinType.STRING
            case a.CastExpr():
                return self.written(expr.target_type)
            case a.Call() if isinstance(expr.callee, a.Name):
                return self.answer_of_a_name(expr.callee.id)
            case a.DotCall() | a.MethodCall():
                binding = self.member(expr.receiver, expr.method)
                if binding is not None:
                    return self.answer_of_a_binding(binding)
                if expr.method == "clone" and self.type_before_dot(expr) is None:
                    return self.type_of(expr.receiver)
        return None

    def possible_types(self, expr: Any) -> tuple[Optional[Type], ...]:
        """The stated type, or each primitive type for a number and for the answer of an
        operator: the context gives a number its type, and an operator answers a primitive."""
        ty = self.type_of(expr)
        if ty is None and isinstance(expr, (a.IntLit, a.FloatLit, a.BinaryOp, a.UnaryOp)):
            return tuple(BuiltinType)
        return (ty,)

    def answer_of_a_name(self, name: str) -> Optional[Type]:
        """What the call `name(...)` answers. A local can hold a function value, and a name
        with two meanings states nothing."""
        functions = self.functions(name)
        constructs = self.types.names_a_type(name)
        if self.is_local(name) or self.constant(name) is not None:
            return None
        if constructs:
            return None if functions else self.types.resolve(UnknownType(name))
        return self.declared_answer(functions[0]) if len(functions) == 1 else None

    def answer_of_a_binding(self, binding: Any) -> Optional[Type]:
        if binding.kind == "function":
            return self.declared_answer(binding.record)
        return (self.types.resolve(UnknownType(binding.name)) if binding.kind == "struct"
                else None)

    @staticmethod
    def declared_answer(sig: Any) -> Optional[Type]:
        """The return type of a concrete function with no channel."""
        if getattr(sig, "type_params", None) or sig.err_type is not None:
            return None
        return sig.ret_type

    def type_before_dot(self, node: Any) -> Optional[Type]:
        """The type that the receiver names, also behind an alias, or None for a value. A type
        parameter hides a type of its name."""
        receiver = node.receiver
        if getattr(node, "receiver_type", None) is not None:
            return self.written(node.receiver_type)
        if isinstance(receiver, a.MemberAccess):
            binding = self.member(receiver.receiver, receiver.member)
            return (UnknownType(receiver.member)
                    if binding is not None and binding.kind in ("struct", "enum", "type")
                    else None)
        if not isinstance(receiver, a.Name) or self.is_local(receiver.id):
            return None
        if receiver.id in self.parameters:
            return TypeParameter(receiver.id)
        if self.constant(receiver.id) is None and self.types.names_a_type(receiver.id):
            return UnknownType(receiver.id)
        return None

    def payload_type(self, ty: Optional[Type]) -> Optional[Type]:
        found = self.types.resolve(deref_type(ty))
        if isinstance(found, EnumType) and is_instance_of(found, "Result", "Maybe"):
            return (found.generic_args or (None,))[0]
        if isinstance(found, GenericTypeRef) and found.base_name in ("Result", "Maybe"):
            return found.type_args[0]
        return None

    # -- what a node adds ------------------------------------------------------------------

    def change(self, expr: Any, *, moves_storage: bool = True) -> None:
        """A write of the place of `expr`."""
        if isinstance(expr, a.TupleLiteral):
            for each in expr.elements:
                self.change(each)
            return
        found = self.place_of(expr)
        if found is not None:
            self.change_place(found, moves_storage)

    def change_place(self, found: VarPlace, moves_storage: bool = True) -> None:
        """A change of a part that owns nothing frees nothing, and has each step of its place."""
        owns = self.types.owns(found.ty)
        self.facts.changes.add(VarChange(
            found.symbol, found.place.fields if owns else found.place.steps,
            moves_storage and owns))

    def change_receiver(self, expr: Any, method: str, writes: bool) -> None:
        """A method that changes its receiver: by the declaration of the method (`writes`), or
        by its name. On a value that owns nothing, only a fixed array has such built-in methods,
        and each one writes the elements."""
        effect = effect_of(method)
        found = self.place_of(expr)
        if found is None:
            return
        if writes or method == NEXT or self.types.owns(found.ty):
            self.change_place(found, effect.moves_storage or not effect.mutates)
        elif isinstance(self.types.resolve(deref_type(found.ty)), ArrayType):
            self.change_place(self.element_of(found))

    def element_of(self, container: VarPlace) -> VarPlace:
        """Any element of `container`."""
        place = container.place
        if place.exact:
            place = Place((*place.steps, ANY_SLOT), exact=True)
        return VarPlace(container.symbol, place, self.element_type(container.ty))

    def change_items(self, iterable: Any) -> None:
        """A walk with a `poke` item writes the elements of its container."""
        container = (iterable.receiver if isinstance(iterable, (a.DotCall, a.MethodCall))
                     and iterable.method in CONTAINER_ITERATORS else iterable)
        found = self.place_of(container)
        if found is not None:
            self.change_place(self.element_of(found))

    def call(self, *targets: Target) -> None:
        self.facts.calls.update(targets)

    def drop(self, ty: Optional[Type]) -> None:
        self.facts.calls.update(self.summary.drops_of(ty, unknown_drops=False))

    def hand_over(self, targets: list[Target], args: Any,
                  types: tuple[Optional[Type], ...] = ()) -> None:
        """A call of `targets` with the arguments `args`. `types` are the other types that
        give a type argument: the receiver, and the written type arguments."""
        for arg in args:
            if getattr(arg, "nom_marked", False):
                self.keep(arg)
            types += self.possible_types(arg)
        self.facts.calls.update(self.summary.with_type_arguments(
            targets, types, unknown_drops=False))

    def drop_held(self, expr: Any) -> None:
        """A drop of what the place `expr` holds. The walk can lose the type of the place, and
        then each `Drop` body counts."""
        ty = self.type_of(expr)
        if ty is None:
            self.call(MethodCall("drop"))
        self.drop(ty)

    def contracts(self, perks: frozenset[str], *exprs: Any) -> None:
        for expr in exprs:
            for ty in self.possible_types(expr):
                self.facts.calls.update(self.summary.contracts_of(
                    ty, perks, unknown_drops=False))

    def run_iterator(self, ty: Optional[Type]) -> None:
        """A walk of a value, or a method of the language that calls what the value holds."""
        base = self.types.base_of(ty)
        if base in (None, ITERATOR_BASE):
            ty, base = None, None
            self.call(ValueCall())
        step = MethodCall(NEXT, base)
        self.hand_over([step], (), (ty,))
        for declared in self.summary.declarations_of(step):
            for answer in self.summary.answers.get(declared, ()):
                self.drop(answer)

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
        if node.targets is None:
            reader.drop(reader.written(node.ty))
            reader.keep(node.value)
        else:
            reader.drop_held(node.value)
    reader.visit(node.value)
    written = {node.name: reader.written(node.ty)}
    for target in a.destructure_binders(node.targets):
        written[target.name] = reader.written(target.ty)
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
    elif isinstance(node.iterable, (a.Name, a.MemberAccess, a.IndexAccess)):
        # The walk of a place of a plain type steps a copy.
        found = reader.place_of(node.iterable)
        if found is not None and reader.types.owns(found.ty):
            reader.change_place(found)
    if not _walks_a_builtin(reader, node.iterable):
        reader.run_iterator(reader.type_of(node.iterable))
        reader.drop_held(node.iterable)
    reader.visit(node.iterable)
    reader.scopes.append({})
    # The written type of a `??` binder is the type of what the `??` answers.
    stated = None if node.item_try_let is not None else reader.written(node.item_type)
    _bind(reader, node, {node.item_name: stated})
    reader.visit(node.body)
    reader.scopes.pop()


def _walks_a_builtin(reader: _BodyReader, iterable: Any) -> bool:
    """A range, or a producer of the language over a container or a text: no body of the
    program runs for the walk."""
    if isinstance(iterable, a.RangeExpr):
        return True
    return (isinstance(iterable, (a.DotCall, a.MethodCall))
            and reader.member(iterable.receiver, iterable.method) is None
            and iterable.method not in reader.summary.function_fields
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
    written = {param.name: reader.written(param.ty) for param in node.params}
    for param in node.params:
        # A bare parameter takes its mode and its type from the type of its position.
        if param.ty is None:
            reader.call(MethodCall("drop"))
        elif param.is_nom:
            reader.drop(written[param.name])
    _bind(reader, node, written)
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
    found = reader.place_of(node)
    if found is None or not reader.types.owns(found.ty):
        for sig in reader.functions(node.id):
            _take_function(reader, node.id, sig)


def _take_function(reader: _BodyReader, name: str, sig: Any) -> None:
    """The program takes the value of a function. No call of the value names a type argument
    of a generic one, so its body counts each `Drop` body."""
    if sig is None or not hasattr(sig, "params"):
        return
    declaration = FunctionCall(sig.unit_name, name)
    reader.take_value(declaration, len(sig.params))
    if getattr(sig, "type_params", None):
        reader.summary.add(declaration).calls.add(MethodCall("drop"))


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
        _call_value(reader, node, reader.type_of(callee))
        reader.visit(callee)
    else:
        _call_name(reader, node, callee.id)
    for arg in node.args:
        reader.visit(arg)


def _call_name(reader: _BodyReader, node: a.Call, name: str) -> None:
    """A local that holds no function does not hide the function of its name, so both count."""
    functions = reader.functions(name)
    for sig in functions:
        _call_function(reader, node, name, sig)
    held = reader.is_local(name) or reader.constant(name) is not None
    if held:
        _call_value(reader, node, reader.type_of(node.callee))
    if reader.types.names_a_type(name) or not functions and not held:
        _construct_or_print(reader, node, name)


def _construct_or_print(reader: _BodyReader, node: Any, name: str) -> None:
    reader.pass_on(node, node.args)
    if not reader.types.names_a_type(name):
        reader.contracts(contracts_of_method(name) if name not in _PRINTS else
                         frozenset({DISPLAY}), *node.args)
    elif id(node) not in reader.kept:
        reader.keep(*node.args)
        reader.drop(reader.types.resolve(UnknownType(name)))


def _call_function(reader: _BodyReader, node: Any, name: str, sig: Any) -> None:
    parameters = frozenset(param.name for param in getattr(sig, "type_params", None) or ())
    answer = sig.ret if parameters else sig.ret_type
    _take_answer(reader, node, *(with_parameters(ty, parameters) for ty in (answer, sig.err_type)))
    reader.hand_over([FunctionCall(sig.unit_name, name)], node.args,
                     tuple(map(reader.written, getattr(node, "type_args", None) or ())))


def _take_answer(reader: _BodyReader, node: Any, *answers: Optional[Type]) -> None:
    """The statement drops an answer that goes to no owner."""
    if id(node) not in reader.kept:
        for ty in answers:
            reader.drop(ty)


def _method_call(reader: _BodyReader, node: Any) -> None:
    """`x.m(...)`: behind an alias a function or a construction, on a type name a static or a
    variant, and on a value a method of its type, a function field or a built-in method."""
    binding = reader.member(node.receiver, node.method)
    if binding is not None:
        sig = binding.record
        if binding.kind in ("function", "generic function"):
            _call_function(reader, node, node.method, sig)
        elif binding.kind == "constant":
            _call_value(reader, node, sig.const_type)
        elif binding.kind != "extern":
            _construct_or_print(reader, node, node.method)
    else:
        _dotted(reader, node)
        reader.visit(node.receiver)
    for arg in node.args:
        reader.visit(arg)


def _dotted(reader: _BodyReader, node: Any) -> None:
    types, method = reader.types, node.method
    static = reader.type_before_dot(node)
    receivers = (static,) if static is not None else reader.possible_types(node.receiver)
    targets: list[Target] = [MethodCall(method, base) for base in dict.fromkeys(
        map(types.base_of, receivers))]
    declared = [each for target in targets for each in reader.summary.declarations_of(target)]
    reader.hand_over(targets, node.args, receivers)
    for each in declared:
        _take_answer(reader, node, *reader.summary.answers.get(each, ()))
    if static is not None:
        reader.pass_on(node, node.args)
        return
    _field_call(reader, node, reader.type_of(node.receiver))
    effect = effect_of(method)
    writes = any(each in reader.summary.writers for each in declared)
    if effect.mutates or method == NEXT or writes:
        reader.change_receiver(node.receiver, method, writes)
    answers_held = effect.gives_held or method == NEXT
    if effect.drops_held or method in CONSUMERS or answers_held and id(node) not in reader.kept:
        reader.drop_held(node.receiver)
    if effect.consumes_args and not declared:
        reader.keep(*node.args)
    if method == "map_err":
        reader.call(ValueCall())
    elif method in _CALLS_A_FUNCTION and any(
            types.base_of(ty) in (None, ITERATOR_BASE) for ty in receivers):
        reader.run_iterator(None)
    # A method that the type declares is no built-in method, except a contract of one instance.
    known = all(ty is not None and MethodCall(method, types.base_of(ty)) in reader.summary.bodies
                for ty in receivers)
    if not known or METHOD_CONTRACTS.get(method):
        reader.contracts(contracts_of_method(method), node.receiver, *node.args)


def _field_call(reader: _BodyReader, node: Any, ty: Optional[Type]) -> None:
    """`x.f(...)` through a field of a function type. A type with no such field has none."""
    found = reader.types.resolve(ty)
    if isinstance(found, StructType):
        field = found.get_field_type(node.method)
        if isinstance(field, FunctionType):
            _call_value(reader, node, field)
    elif node.method in reader.summary.function_fields and (
            ty is None or isinstance(found, (UnknownType, GenericTypeRef, TypeParameter))):
        _call_value(reader, node, None)


def _call_value(reader: _BodyReader, node: Any, ty: Optional[Type]) -> None:
    """A call through a function value of the type `ty`. The type states what it answers, and
    an answer of an unknown type can hold each type."""
    reader.call(ValueCall(len(node.args)))
    if id(node) in reader.kept:
        return
    if isinstance(ty, FunctionType):
        _take_answer(reader, node, ty.ok_type, ty.err_type)
    else:
        reader.call(MethodCall("drop"))


def _binary(reader: _BodyReader, node: a.BinaryOp) -> None:
    if node.op in OPERATOR_CONTRACTS:
        reader.contracts(OPERATOR_CONTRACTS[node.op], node.left)
    reader.visit_parts(node)


def _interpolation(reader: _BodyReader, node: Any) -> None:
    reader.contracts(frozenset({DISPLAY}),
                     *(part for part in node.parts if not isinstance(part, str)))
    reader.visit_parts(node)


def _print(reader: _BodyReader, node: Any) -> None:
    reader.contracts(frozenset({DISPLAY}), node.value)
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
