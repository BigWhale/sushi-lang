"""Compile-time constant expression evaluator.

A helper and not a pass: the typecheck pass, the AST builder and the backend each call
it (`docs/design/compile-time-evaluation.md`). `evaluate` decides every `Expr` kind
through one table, `HANDLERS`, and the kinds that are not a constant are named in
`NOT_CONSTANT`; `tests/unit/test_const_eval_dispatch_is_total.py` keeps the two sets
and the `Expr` union in step.
"""
from __future__ import annotations
import math
import operator
from dataclasses import dataclass
from contextlib import contextmanager
from typing import (Callable, Iterator, List, Mapping, Optional, Tuple, TypeGuard,
                    Union)


from sushi_lang.internals.report import Reporter, Span
from sushi_lang.internals import errors as er
from sushi_lang.semantics.ast import (
    BlankLit, Borrow, Call, DotCall, DynamicArrayFrom, DynamicArrayNew, EnumConstructor,
    Expr, IntLit, FloatLit, BoolLit, CharLit, StringLit, ArrayLiteral, BinaryOp, UnaryOp, Name,
    CastExpr, IndexAccess, InterpolatedString, Lambda, MemberAccess, MethodCall, RangeExpr,
    Spread, TryExpr, TupleLiteral
)
from sushi_lang.semantics import integer_ops
from sushi_lang.semantics.typesys import (
    Type, BuiltinType, FunctionType, StructType, EnumType, UnknownType)
from sushi_lang.semantics.unit_symbols import emitted_symbol
from sushi_lang.semantics.statics import INTEGER_BOUNDS
from sushi_lang.semantics.type_predicates import is_error_type, is_float_type, is_integer_type
from sushi_lang.semantics import array_runs
from sushi_lang.semantics.namespaces import NamespaceRef, NamespaceTable, UnitScope
from sushi_lang.semantics.visibility import fields_sealed
from sushi_lang.semantics.passes.collect import ConstantTable
from sushi_lang.semantics.passes.collect.constants import ConstSig
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.operators import (
    ADD_OP, COMPLEMENT_OP, DIVISION_OPS, NEG_OP, NOT_OP, SHIFT_OPS)

# Which unit's namespace table answers for a unit name. None for a unit the reader does
# not know, which means an unrestricted scope and no alias -- the scratch reader's view.
NamespacesOf = Callable[[Optional[str]], Optional[NamespaceTable]]

# The float arithmetic of the overflow-checked operators. A float has no width to leave.
# The integer semantics are the kernel's (`integer_ops.py`).
_FLOAT_ARITHMETIC: Mapping[str, Callable[[float, float], float]] = {
    "+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv,
    "%": math.fmod,
}

# What CE0110 names when an operand of an overflow-checked operator is no number.
_NOT_NUMERIC: Mapping[str, str] = {
    "+": "arithmetic", "-": "arithmetic", "*": "arithmetic", "/": "division", "%": "modulo",
}

# The readable fold of the typecheck pass reads this table too (`passes/types/fold.py`).
LOGICAL: Mapping[str, Callable[[bool, bool], bool]] = {
    "and": lambda left, right: left and right,
    "or": lambda left, right: left or right,
    "xor": operator.ne,
}

# The expression kinds that are never a constant. Each answers CE0108 through the one
# backstop in `evaluate`; naming them here is what lets the gate tell a decision from a
# fall-through. A `MethodCall` and an `EnumConstructor` never arrive from the parser in
# an initializer (both are spelled as a `DotCall` there) and a `Spread` is an argument,
# but the union holds them, so the table says what they would be. A `TupleLiteral` is no
# constant by design: there is no tuple `const` and no tuple `var` (docs/design/tuples.md).
# The value is the phrase CE0108 prints, as the source writes the expression (#1137).
NOT_CONSTANT: Mapping[type, str] = {
    MethodCall: "a method call",
    EnumConstructor: "an enum variant construction",
    DynamicArrayNew: "a `new()` call",
    DynamicArrayFrom: "a `from(...)` call",
    Borrow: "a borrow",
    TryExpr: "a `??` expression",
    RangeExpr: "a range",
    Spread: "a bloom argument",
    Lambda: "a lambda",
    BlankLit: "the blank value `~`",
    TupleLiteral: "a tuple",
}


def emit_overflow(reporter: Reporter, op: str, value: int, semantic_type: Type,
                  span: Optional[Span]) -> None:
    """CE2077 for an operation whose result `value` its type cannot hold, in a constant and
    in a body alike."""
    er.emit_with(reporter, er.ERR.CE2077, span, op=op, value=value,
                 type=display_type(semantic_type)) \
        .help("use a wider type, or compute in one and cast the result with 'as'").emit()


def emit_string_plus(reporter: Reporter, span: Optional[Span]) -> None:
    """CE2509 with its help, for a constant and for a body alike.

    Sushi has no concatenation operator anywhere, so a constant reports the language
    rule and not a constant-only one (#441), and it renders the rule as the body's
    validator does (#682).
    """
    er.emit_with(reporter, er.ERR.CE2509, span) \
        .help("use string interpolation: \"{a}{b}\"").emit()


@dataclass
class ScalarConstant:
    """One compile-time value with its type: a number, a bool, a char (its code point) or
    a string."""
    value: Union[int, float, bool, str]
    semantic_type: Type  # Sushi type (i32, f64, bool, string)


@dataclass
class AggregateConstant:
    """Compile-time elements with their type, and `semantic_type` says which kind.

    A `StructType` makes them the fields in declaration order, an `EnumType` makes them
    the payload of `variant` in declaration order (empty for a payload-free variant),
    and anything else makes them array elements. Every reader of an aggregate asks the
    type first, never the shape of the list.
    """
    elements: List['ConstantValue']
    semantic_type: Type  # a struct, an enum, a fixed array
    variant: Optional[str] = None  # the variant an EnumType value constructs


ConstantValue = Union[ScalarConstant, AggregateConstant]


def is_integer_constant(value: ConstantValue) -> TypeGuard[ScalarConstant]:
    """A scalar of an integer type."""
    return isinstance(value, ScalarConstant) and is_integer_type(value.semantic_type)


def is_numeric_constant(value: ConstantValue) -> TypeGuard[ScalarConstant]:
    """A scalar of an integer or a float type."""
    return isinstance(value, ScalarConstant) and (
        is_integer_type(value.semantic_type) or is_float_type(value.semantic_type))


def is_bool_constant(value: ConstantValue) -> TypeGuard[ScalarConstant]:
    return isinstance(value, ScalarConstant) and value.semantic_type == BuiltinType.BOOL


def is_string_constant(value: ConstantValue) -> TypeGuard[ScalarConstant]:
    return isinstance(value, ScalarConstant) and value.semantic_type == BuiltinType.STRING


def hole_text(value: ConstantValue) -> Optional[str]:
    """One hole, as the run-time formatter prints it, or None for a value that it cannot print.

    The runtime prints an integer with printf %d/%u at its width, a float with %g, and a
    bool as true/false (#514). A constant must not drift, or it prints differently than
    the same expression written in a body. An integer needs no truncation here: every
    constant operation is range-checked (CE2070/CE2077), so the held value is the printed
    value.
    """
    if not isinstance(value, ScalarConstant):
        return None
    t = value.semantic_type
    if t == BuiltinType.STRING:
        return str(value.value)
    if t == BuiltinType.BOOL:
        return "true" if value.value else "false"
    if t == BuiltinType.CHAR:
        return chr(int(value.value))
    if t == BuiltinType.F32:
        import struct
        return "%g" % struct.unpack("f", struct.pack("f", value.value))[0]
    if t == BuiltinType.F64:
        return "%g" % value.value
    if is_integer_type(t):
        return str(value.value)
    return None


def cast_constant(value: ConstantValue, to_type: Type) -> Optional[ScalarConstant]:
    """`value as to_type`, or None for a cast that has no constant rule.

    A cast asks for the bit pattern, so it truncates and never reports: it is the escape
    from the overflow rule and cannot be subject to it.
    """
    if not isinstance(value, ScalarConstant):
        return None
    from_type = value.semantic_type
    if is_integer_constant(value) and is_integer_type(to_type):
        return ScalarConstant(integer_ops.cast(value.value, to_type), to_type)  # type: ignore[arg-type]
    if is_integer_constant(value) and is_float_type(to_type):
        return ScalarConstant(float(value.value), to_type)
    if is_float_type(from_type) and is_integer_type(to_type):
        return ScalarConstant(integer_ops.cast(int(value.value), to_type), to_type)
    if is_integer_constant(value) and to_type == BuiltinType.BOOL:
        return ScalarConstant(value.value != 0, BuiltinType.BOOL)
    if is_bool_constant(value) and is_integer_type(to_type):
        return ScalarConstant(1 if value.value else 0, to_type)
    if is_float_type(from_type) and is_float_type(to_type):
        return ScalarConstant(value.value, to_type)
    if from_type == BuiltinType.CHAR and to_type in (BuiltinType.U32, BuiltinType.CHAR):
        return ScalarConstant(value.value, to_type)
    return None


def negate_constant(operand: ScalarConstant,
                    leaf: bool) -> Union[ScalarConstant, integer_ops.Folded, None]:
    """`-operand`, or None for a value that is no number.

    An integer negation that leaves its type answers the kernel's `Folded`, for the caller
    to record at its node. A negated literal (`leaf`) is ONE leaf, and its range is the
    question of CE2073: that is what makes -128 an i8 while 128 is not.
    """
    if not is_numeric_constant(operand):
        return None
    if not is_integer_constant(operand):
        return ScalarConstant(-operand.value, operand.semantic_type)
    negated = integer_ops.negate(int(operand.value), operand.semantic_type)
    if leaf or not negated.overflows:
        return ScalarConstant(negated.value, operand.semantic_type)
    return negated


def float_arithmetic(op: str, left: ScalarConstant,
                     right: ScalarConstant) -> Optional[ScalarConstant]:
    """`left op right` for `+ - * / %` where an operand is a float, or None for a division
    by zero. The value has the type of the left operand; a pair of two kinds is CE2510's
    to report."""
    if op in DIVISION_OPS and right.value == 0:
        return None
    return ScalarConstant(_FLOAT_ARITHMETIC[op](float(left.value), float(right.value)),
                          left.semantic_type)


def compare_constants(op: str, left: ConstantValue,
                      right: ConstantValue) -> Optional[ScalarConstant]:
    """`left op right` for a comparison operator, or None for a pair that does not compare.

    A bool is equatable but not orderable, and a string and a char are both, which is
    exactly what a body gets (#449). A char orders by its code point. A string orders by its UTF-8 bytes, as emit_string_order does at
    run time: Python's str orders by code point and UTF-8 keeps code points in numerical
    order, so the two agree, and encoding first makes them agree by construction.
    """
    if not isinstance(left, ScalarConstant) or not isinstance(right, ScalarConstant):
        return None
    if (op not in integer_ops.ORDERINGS and left.semantic_type == right.semantic_type
            and left.semantic_type in (BuiltinType.BOOL, BuiltinType.STRING)):
        return ScalarConstant(integer_ops.compare(op, left.value, right.value), BuiltinType.BOOL)
    if left.semantic_type == right.semantic_type == BuiltinType.CHAR:
        return ScalarConstant(integer_ops.compare(op, left.value, right.value), BuiltinType.BOOL)
    if op in integer_ops.ORDERINGS and is_string_constant(left) and is_string_constant(right):
        lhs = str(left.value).encode('utf-8')
        rhs = str(right.value).encode('utf-8')
        return ScalarConstant(integer_ops.compare(op, lhs, rhs), BuiltinType.BOOL)
    if not is_numeric_constant(left) or not is_numeric_constant(right):
        return None
    return ScalarConstant(integer_ops.compare(op, left.value, right.value), BuiltinType.BOOL)


def allocates_nothing(expr: Expr) -> bool:
    """Is `expr` an EMPTY container constructor -- `List.new()`, `from([])`, `new()`?

    Each one is the literal descriptor `{0, 0, null}` and touches no heap, which is what
    lets a unit variable start as one (docs/design/unit-storage.md). `HashMap.new()` is
    not here: it mallocs its buckets on the spot. ONE predicate, read by the typecheck
    pass and the declaration table (`decl_table.py`) alike, so the two cannot disagree
    about what qualifies.
    """
    if isinstance(expr, DynamicArrayNew):
        return True
    if isinstance(expr, DynamicArrayFrom):
        return not expr.elements.elements
    return (isinstance(expr, DotCall) and expr.method == "new" and not expr.args
            and isinstance(expr.receiver, Name) and expr.receiver.id == "List")


class ConstantEvaluator:
    """Compile-time constant expression evaluator."""

    def __init__(self, reporter: Reporter, const_table: ConstantTable,
                 unit_name: Optional[str] = None,
                 namespaces_of: Optional[NamespacesOf] = None,
                 struct_table: object = None, enum_table: object = None, *,
                 functions: object = None, visibility: object = None,
                 reported_cycles: Optional[
                     set[frozenset[Tuple[Optional[str], str]]]] = None):
        """Initialize the evaluator.

        `unit_name` is the unit whose constant expression is being evaluated. Two units
        may each declare a private `SCRATCH`, so a name is only an answer once the asking
        unit is known (`docs/design/unit-namespaces.md` section 9). `namespaces_of` is
        the rest of that answer, for EVERY unit and not only this one: what a unit may
        write bare (its scope, section 6) and behind a dot (its aliases, section 5). A
        foreign constant's initializer is read in the scope of the unit that WROTE it,
        so folding one switches unit (#561); a reader that passes None sees every name
        and no alias, which is the scratch reader's view.

        `reported_cycles` is the store CE0109 dedupes against. The table's own store is
        the default, because it is what every evaluator of one compilation shares; a
        SILENT twin takes a store of its own, so a cycle it swallows is still reported to
        the reader that speaks (#710).
        """
        self.reporter = reporter
        self.const_table = const_table
        self.namespaces_of = namespaces_of
        self.unit_name = unit_name
        self.namespaces = self._namespaces_for(unit_name)
        # The authorities for a struct's field ORDER and field TYPES, and for an enum's
        # variants and their payload types. A caller that reads only an integer -- an
        # array size, a run count -- passes neither, and a construction stays CE0108
        # there, which is what those positions want anyway.
        self.struct_table = struct_table
        self.enum_table = enum_table
        # The authority for a function that a function-typed constant names. A reader that
        # passes none gets no value for one.
        self.functions = functions
        # The authority for the `opaque` seal (`fields_sealed`). A reader that passes none
        # sees no seal.
        self.visibility = visibility
        # For cycle detection. Keyed by DECLARATION, not by name: this unit's SIZE may be
        # built from another unit's SIZE, and that is two constants and not a cycle.
        self.evaluation_stack: List[Tuple[Optional[str], str]] = []
        self.reported_cycles = (const_table.reported_cycles if reported_cycles is None
                                else reported_cycles)

    @property
    def scope(self) -> UnitScope:
        """What the unit being read may write bare (section 6)."""
        return (self.namespaces.scope if self.namespaces is not None
                else UnitScope.unrestricted())

    def silent(self) -> "ConstantEvaluator":
        """A twin that reports nothing, for a reader that only wants the answer.

        Its cycle store is its own: what it swallows must still reach the reader that
        speaks, and this twin reads an expression the caller reads again (#710).
        """
        return ConstantEvaluator(Reporter(), self.const_table, self.unit_name,
                                 self.namespaces_of, self.struct_table, self.enum_table,
                                 functions=self.functions, visibility=self.visibility,
                                 reported_cycles=set())

    def _namespaces_for(self, unit_name: Optional[str]) -> Optional[NamespaceTable]:
        return None if self.namespaces_of is None else self.namespaces_of(unit_name)

    @contextmanager
    def _in_unit(self, unit_name: Optional[str]) -> Iterator[None]:
        """Read as `unit_name` would: its scope and its aliases, for one initializer."""
        saved = (self.unit_name, self.namespaces)
        self.unit_name = unit_name
        self.namespaces = self._namespaces_for(unit_name)
        try:
            yield
        finally:
            self.unit_name, self.namespaces = saved

    def evaluate(self, expr: Expr, expected_type: Type, span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate an expression to a compile-time constant.

        A diagnostic is reported at the NODE that failed: `span` is only the fallback
        for a node that carries no location of its own. The caller of a `const` passes
        the declaration's span, and a handler that reported with it put the caret
        under the whole line (#682).

        The kind decides the handler, and a kind with none -- one of `NOT_CONSTANT`,
        or one the table has never met -- is CE0108, the one backstop.
        """
        span = expr.loc or span
        handler = self.HANDLERS.get(type(expr))
        if handler is None:
            er.emit(self.reporter, er.ERR.CE0108, span,
                    what=NOT_CONSTANT.get(type(expr), "this expression"))
            return None
        return handler(self, expr, expected_type, span)

    def _evaluate_member_access(self, expr: MemberAccess, expected_type: Type,
                                span: Optional[Span]) -> Optional[ConstantValue]:
        """`Enum.Variant`, or a constant behind an alias: `sh.SIZE`, `m.PI`.

        The qualifier is read first, the way every written-name position reads it
        (`unit-namespaces.md` section 5): a leading alias on the receiver folds away
        and leaves the bare variant, and an alias on the whole name is a constant of the
        unit or module it names. A member that is not a constant -- a type, a function
        written without its parentheses -- is no value; the body's validator owns that
        diagnostic, so this answers None and says nothing.
        """
        receiver = self._unqualified_receiver(expr)
        ref = self._qualified(expr, receiver)
        if ref is None:
            return self._evaluate_enum_construction(expr, receiver, expected_type, span)
        if ref.kind == "constant":
            return self._evaluate_constant_ref(ref, span)
        if ref.kind == "function" and ref.producer == "unit":
            return self._function_value(ref.name, expected_type, ref.origin, None)
        return None

    def _function_value(self, name: str, expected_type: Type, unit: Optional[str],
                        scope: Optional[UnitScope]) -> Optional[ScalarConstant]:
        """The value of a named function at a position of a function type: its symbol."""
        if self.functions is None or not isinstance(expected_type, FunctionType):
            return None
        sig = self.functions.lookup(name, unit, scope)
        if sig is None:
            return None
        return ScalarConstant(emitted_symbol(sig.name, sig.unit_name),
                              expected_type)

    def _evaluate_dot_call(self, expr: DotCall, expected_type: Type,
                           span: Optional[Span]) -> Optional[ConstantValue]:
        """`Enum.Variant(...)`, a struct constructor behind an alias (`sh.Point(0, 0)`), or a
        bound static of an integer type (`i32.max_value()`).

        A struct behind the dot is read through a stand-in `Call`, the device the
        typecheck pass uses for the same node, so the construction is measured by the
        bare form's rules. Anything else the alias reaches with parentheses is a call,
        and a call is not a constant: CE0108, the code the bare `f()` answers.
        """
        bound = self._integer_bound(expr)
        if bound is not None:
            return bound
        receiver = self._unqualified_receiver(expr)
        ref = self._qualified(expr, receiver)
        if ref is None:
            return self._evaluate_enum_construction(expr, receiver, expected_type, span)
        if ref.kind == "struct":
            stand_in = Call(callee=Name(id=ref.name, loc=expr.loc), args=expr.args,
                            field_names=expr.field_names, loc=expr.loc)
            return self._evaluate_struct_construction(stand_in, expected_type, span)
        er.emit(self.reporter, er.ERR.CE0108, span, what="a function call")
        return None

    @staticmethod
    def _integer_bound(expr: DotCall) -> Optional[ScalarConstant]:
        """`i32.max_value()`: the bound statics of an integer type are constants."""
        if expr.args or not isinstance(expr.receiver, Name):
            return None
        try:
            ty = BuiltinType(expr.receiver.id)
        except ValueError:
            return None
        value = INTEGER_BOUNDS.get((ty, expr.method))
        return None if value is None else ScalarConstant(value, ty)

    def _qualified(self, node: Union[DotCall, MemberAccess],
                   receiver: Optional[Expr] = None) -> Optional[NamespaceRef]:
        """What `alias.name` denotes when the receiver names a namespace, else None.

        The unit's own namespace table answers; the evaluator writes nothing on the node.
        `receiver` is the receiver with a leading alias read away (`_unqualified_receiver`).
        A constant initializer binds no local, so nothing can shadow the alias here.
        """
        if receiver is None:
            receiver = node.receiver
        if (self.namespaces is None or not isinstance(receiver, Name)
                or not self.namespaces.is_namespace(receiver.id)):
            return None
        name = node.member if isinstance(node, MemberAccess) else node.method
        binding = self.namespaces.lookup(receiver.id, name)
        return None if binding is None else binding.ref()

    def _unqualified_receiver(self, node: Union[DotCall, MemberAccess]) -> Expr:
        """The receiver of `sh.Shape.Circle(2)` with the alias read away: the bare `Shape`.

        A type is one per program, so once the alias is gone the bare name is the whole
        address, as in a body (`calls/namespaced.py`). Any other receiver is the written one.
        """
        inner = node.receiver
        if isinstance(inner, MemberAccess):
            ref = self._qualified(inner)
            if ref is not None and ref.kind == "enum":
                return Name(id=ref.name, loc=inner.loc)
        return inner

    def _evaluate_constant_ref(self, ref: NamespaceRef,
                               span: Optional[Span]) -> Optional[ConstantValue]:
        """The constant an alias reaches: a unit's own."""
        sig = self.const_table.lookup(ref.name, ref.origin)
        return None if sig is None else self._fold_constant(sig, span)

    def value_of(self, record: ConstSig,
                 span: Optional[Span]) -> Optional[ConstantValue]:
        """The value of a declared constant: the constant table's answer for a reader of a
        name that is already resolved (docs/design/ir.md 7.4)."""
        return self._fold_constant(record, span)

    def _evaluate_struct_construction(self, expr: Call, expected_type: Type,
                                     span: Optional[Span]) -> Optional[ConstantValue]:
        """A struct built entirely from constants is itself a constant.

        Only a name the struct table knows reaches the aggregate path, so an ordinary
        function call is still CE0108 -- flat, and one level down inside a field
        argument, because each argument goes back through `evaluate`. The declared type
        is consulted for ONE thing, which instance a generic name means; it is never
        consulted for the fields: a named type is looked up and never rebuilt
        (`docs/design/type-identity.md`), and the table is the sole authority for the
        field order and the field types a literal argument is typed against.
        """
        struct_type = self._named_type(expr.callee, expected_type, self.struct_table,
                                       StructType)
        if struct_type is not None and self._sealed(struct_type):
            return None  # CE3025 is the typecheck pass's to give, at the construction
        arguments = None if struct_type is None else self._arguments_in_field_order(
            expr, struct_type.fields)
        if arguments is None:
            what = ("a function call" if struct_type is None
                    else "a struct construction whose arguments do not fit its fields")
            er.emit(self.reporter, er.ERR.CE0108, span, what=what)
            return None

        field_values: List[ConstantValue] = []
        for (_field_name, field_type), argument in zip(struct_type.fields, arguments,
                                                       strict=True):
            value = self.evaluate(argument, field_type, span)
            if value is None:
                return None  # the recursion reported it
            field_values.append(value)
        return AggregateConstant(field_values, struct_type)

    def _sealed(self, struct_type: StructType) -> bool:
        """Are the fields of this struct sealed from the unit being read? Then nothing
        here may compare the arguments with its fields (docs/design/visibility.md 8)."""
        if self.visibility is None:
            return False
        name = struct_type.generic_base or struct_type.name
        return fields_sealed(self.visibility.origin("struct", name), self.unit_name)

    def _evaluate_enum_construction(self, expr: Union[DotCall, MemberAccess],
                                    receiver: Expr, expected_type: Type,
                                    span: Optional[Span]) -> Optional[ConstantValue]:
        """A variant built entirely from constants is itself a constant (#551).

        Both spellings arrive: `Sign.Plus(...)` parses as a `DotCall` on the type NAME
        and the bare `Sign.Plus` as a `MemberAccess` on it. Only a name the enum table
        knows starts the variant path, so a method call or a field read on anything
        else stays CE0108. A GENERIC enum is found through the DECLARED type:
        `Maybe.None` names no table entry, and the interned `Maybe<i32>` the declaration
        resolved to is the one whose tag and payload types apply.

        A variant the enum does not declare, or a payload count that does not fit, is
        the typecheck pass's to name (CE2045, CE2050): this answers None in SILENCE, and
        `validate_constant` runs the body's validator when nothing was reported.
        """
        enum_type = self._named_type(receiver, expected_type, self.enum_table,
                                     EnumType)
        if enum_type is None:
            what = "a method call" if isinstance(expr, DotCall) else "a field read"
            er.emit(self.reporter, er.ERR.CE0108, span, what=what)
            return None

        if isinstance(expr, DotCall):
            variant_name, arguments = expr.method, list(expr.args)
        else:
            variant_name, arguments = expr.member, []
        variant = enum_type.get_variant(variant_name)
        if variant is None or len(arguments) != len(variant.associated_types):
            return None

        payload: List[ConstantValue] = []
        for argument, field_type in zip(arguments, variant.associated_types, strict=True):
            value = self.evaluate(argument, field_type, span)
            if value is None:
                return None  # the recursion reported it
            payload.append(value)
        return AggregateConstant(payload, enum_type, variant=variant_name)

    def _named_type(self, receiver: Expr, expected_type: Type, table: object, kind: type):
        """The `StructType` or `EnumType` a constructor's receiver names, or None.

        A plain type is its table entry. A generic one has no entry under its bare
        name -- the table holds the interned instances -- so the DECLARED type answers
        when its base is the name written: `const Maybe@(i32) X = Maybe.Some(7)` builds
        a `Maybe<i32>`. A qualified receiver (`geo.Vec(...)`, `geo.Sign.Plus`) never
        arrives here: the alias is folded away before this is asked (#561).
        """
        if table is None or not isinstance(receiver, Name):
            return None
        plain = table.by_name.get(receiver.id)
        if isinstance(plain, kind):
            return plain
        if isinstance(expected_type, kind) and expected_type.generic_base == receiver.id:
            return expected_type
        return None

    def _arguments_in_field_order(self, expr: Call, fields) -> Optional[List[Expr]]:
        """The call's arguments in DECLARATION order, or None if they do not fit.

        Named and positional construction are all-or-nothing and the parser keeps them
        apart, so this only has to put a complete named set back in order. A count or a
        name that does not fit is left to answer CE0108: the value is not a constant,
        which is true, and the construction itself is reported where every other
        constructor is.
        """
        if expr.field_names is None:
            return list(expr.args) if len(expr.args) == len(fields) else None

        if len(expr.field_names) != len(expr.args):
            return None
        by_name = dict(zip(expr.field_names, expr.args, strict=True))
        if set(by_name) != {name for name, _ty in fields} or len(by_name) != len(fields):
            return None
        return [by_name[name] for name, _ty in fields]

    def _evaluate_int_lit(self, expr: IntLit, expected_type: Type,
                          span: Optional[Span]) -> ScalarConstant:
        """Evaluate integer literal with type inference."""
        from sushi_lang.semantics.passes.types.inference import int_literal_default
        ty = expected_type if is_integer_type(expected_type) else int_literal_default(expr)
        if expr.radix != 10:
            return ScalarConstant(integer_ops.cast(expr.value, ty), ty)
        return ScalarConstant(expr.value, ty)

    def _evaluate_float_lit(self, expr: FloatLit, expected_type: Type,
                            span: Optional[Span]) -> ScalarConstant:
        """Evaluate float literal with type inference."""
        if is_float_type(expected_type):
            return ScalarConstant(expr.value, expected_type)
        return ScalarConstant(expr.value, BuiltinType.F64)

    def _evaluate_bool_lit(self, expr: BoolLit, expected_type: Type,
                           span: Optional[Span]) -> ScalarConstant:
        return ScalarConstant(expr.value, BuiltinType.BOOL)

    def _evaluate_char_lit(self, expr: CharLit, _expected_type: Type,
                           _span: Optional[Span]) -> ScalarConstant:
        return ScalarConstant(expr.value, BuiltinType.CHAR)

    def _evaluate_string_lit(self, expr: StringLit, expected_type: Type,
                             span: Optional[Span]) -> ScalarConstant:
        return ScalarConstant(expr.value, BuiltinType.STRING)

    def _format_hole(self, value: ConstantValue,
                     span: Optional[Span]) -> Optional[str]:
        """One hole, rendered as the run-time formatter prints it, or CE0108 (`hole_text`)."""
        text = hole_text(value)
        if text is None:
            er.emit(self.reporter, er.ERR.CE0108, span,
                    what=f"an interpolated '{display_type(value.semantic_type)}' value")
        return text

    def _evaluate_interpolation(self, expr: InterpolatedString, expected_type: Type,
                                span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate an interpolated string constant (#447).

        A hole is a constant expression like any other; it carries no declared
        type, so a bare literal in one takes the same default it takes in a
        body.
        """
        rendered: List[str] = []
        for part in expr.parts:
            if isinstance(part, str):
                rendered.append(part)
                continue
            part_span = getattr(part, "loc", None) or span
            value = self.evaluate(part, BuiltinType.STRING, span)
            if value is None:
                return None
            text = self._format_hole(value, part_span)
            if text is None:
                return None
            rendered.append(text)
        return ScalarConstant("".join(rendered), BuiltinType.STRING)

    def _evaluate_binary_op(self, expr: BinaryOp, expected_type: Type, span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate binary operation."""
        left_val = self.evaluate(expr.left, expected_type, span)
        right_val = self.evaluate(expr.right, expected_type, span)

        if left_val is None or right_val is None:
            return None

        if expr.op == ADD_OP and BuiltinType.STRING in (left_val.semantic_type,
                                                     right_val.semantic_type):
            emit_string_plus(self.reporter, span)
            return None

        if expr.op in integer_ops.OVERFLOW_CHECKED:
            return self._eval_arithmetic(expr, left_val, right_val, span)
        elif expr.op in integer_ops.WIDTH_DEFINED:
            return self._eval_width_defined(left_val, right_val, expr.op, span)

        elif expr.op in LOGICAL:
            return self._eval_logical(left_val, right_val, expr.op, span)

        elif expr.op in integer_ops.COMPARISONS:
            return self._eval_comparison(left_val, right_val, expr.op, span)

        else:
            er.emit(self.reporter, er.ERR.CE0110, span, op=expr.op)
            return None

    def _evaluate_unary_op(self, expr: UnaryOp, expected_type: Type, span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate unary operation."""
        operand = self.evaluate(expr.expr, expected_type, span)
        if operand is None:
            return None

        if expr.op == NEG_OP:
            negated = (None if not isinstance(operand, ScalarConstant)
                       else negate_constant(operand, leaf=isinstance(expr.expr, IntLit)))
            if negated is None:
                er.emit(self.reporter, er.ERR.CE0110, span, op='negation on non-numeric type')
                return None
            if isinstance(negated, integer_ops.Folded):
                return self._checked('-', negated, operand.semantic_type, span)
            if isinstance(expr.expr, IntLit) and expr.expr.radix != 10 and negated is not None:
                return ScalarConstant(integer_ops.cast(int(negated.value), negated.semantic_type),
                                      negated.semantic_type)
            return negated

        elif expr.op == COMPLEMENT_OP:
            if is_integer_constant(operand):
                result = integer_ops.complement(operand.value, operand.semantic_type)  # type: ignore[arg-type]
                return ScalarConstant(result, operand.semantic_type)
            else:
                er.emit(self.reporter, er.ERR.CE0110, span, op='bitwise NOT on non-integer type')
                return None

        elif expr.op == NOT_OP:
            if is_bool_constant(operand):
                return ScalarConstant(not operand.value, BuiltinType.BOOL)
            else:
                er.emit(self.reporter, er.ERR.CE0110, span, op='logical NOT on non-boolean type')
                return None

        else:
            er.emit(self.reporter, er.ERR.CE0110, span, op=expr.op)
            return None

    def _evaluate_array_literal(self, expr: ArrayLiteral, expected_type: Type, span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate array literal with constant elements."""
        from sushi_lang.semantics.typesys import ArrayType

        element_type = None
        if isinstance(expected_type, ArrayType):
            element_type = expected_type.base_type

        # A run is evaluated ONCE and its result repeated. This is the speaker for CE2017
        # on a constant: `validate_constant` returns on the error, so the typecheck pass
        # never reaches the same literal twice.
        runs = array_runs.read_runs(
            expr.elements,
            array_runs.const_int_reader(self.silent()),
            self.reporter)
        if runs is None:
            return None

        # A constant's evaluator needs the VALUES and not only the count, so a bound or a
        # count it cannot read is CE2019 or CE2017 here (Ruling 3, #478).
        if array_runs.require_readable_length(runs, self.reporter) is None:
            return None

        element_values: List[ConstantValue] = []
        for run in runs:
            if run.plan is not None:
                # A readable range expands to literals, so the table lands in .rodata with
                # no arithmetic behind it.
                element_values.extend(
                    ScalarConstant(value, element_type) for value in run.plan.values())
                continue
            run_val = self.evaluate(run.value, element_type, span)
            if run_val is None:
                return None  # Non-constant element
            element_values.extend([run_val] * run.count)

        if not element_values:
            er.emit(self.reporter, er.ERR.CE0108, span, what="an empty array")
            return None

        return AggregateConstant(element_values, expected_type)

    def _evaluate_name(self, expr: Name, expected_type: Type,
                       span: Optional[Span]) -> Optional[ConstantValue]:
        """A bare name: a constant this unit may write."""
        const_name = expr.id

        const_sig = self.const_table.lookup(const_name, self.unit_name, self.scope)
        if const_sig is None:
            # Silent. The scope pass walks every initializer and owns "what kind of name
            # is this": a name that reaches nothing is CE1001 and a TYPE name is CE2105,
            # both at this same token. The CE1002 that stood here was the second
            # diagnostic for one fault, and it read "assignment to" about a READ (#710).
            # A name the scope pass lets through -- a function -- is a value of the wrong
            # type, and the assignment rule below says so. At a function type it is a value.
            return self._function_value(const_name, expected_type, self.unit_name, self.scope)
        return self._fold_constant(const_sig, span)

    def _fold_constant(self, sig: ConstSig, span: Optional[Span]) -> Optional[ConstantValue]:
        """The value of a declared constant, read as the unit that declared it.

        The initializer is folded in the DECLARING unit's scope and with its aliases: a
        name inside it means what it meant where it was written, so this unit's own
        `WIDTH` never stands in for one the other unit imported (#561).
        """
        if sig.is_var:
            # Storage has a run-time value, so neither a constant nor another variable
            # can fold it in -- and no initialization order exists to say otherwise.
            er.emit(self.reporter, er.ERR.CE0108, span,
                    what=f"the unit variable '{sig.name}'")
            return None

        key = (sig.unit_name, sig.name)
        cached = self.const_table.folded.get(key)
        if cached is not None:
            return cached

        if key in self.evaluation_stack:
            self._report_cycle(self.evaluation_stack[self.evaluation_stack.index(key):],
                               key, span)
            return None

        if sig.decl is None:
            er.emit(self.reporter, er.ERR.CE1002, span, name=sig.name)
            return None

        said = len(self.reporter.items)
        self.evaluation_stack.append(key)
        with self._in_unit(sig.unit_name):
            result = self.evaluate(sig.decl.value, sig.const_type, sig.loc)
        self.evaluation_stack.pop()

        # Only a CLEAN fold is kept. A fold that had something to say is the one thing a
        # cache would silence, and every failing path here answers None in any case, so
        # the two conditions cost nothing and the diagnostics stay exactly as they were.
        if result is not None and len(self.reporter.items) == said:
            self.const_table.folded[key] = result
        return result

    def _report_cycle(self, cycle: List[Tuple[Optional[str], str]],
                      key: Tuple[Optional[str], str], span: Optional[Span]) -> None:
        """CE0109 for one cycle, once (#710).

        The typecheck pass validates every constant in turn, so each member of a cycle is
        an entry point and each walk meets the same loop from its own side. The set of
        declarations IS the cycle, which is how `finite_types` tells one type cycle from
        the next.
        """
        members = frozenset(cycle)
        if members in self.reported_cycles:
            return
        self.reported_cycles.add(members)
        chain = " -> ".join(name for _unit, name in cycle + [key])
        er.emit(self.reporter, er.ERR.CE0109, span, chain=chain)

    def _evaluate_cast(self, expr: CastExpr, expected_type: Type,
                       span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate type cast."""
        # `as` into an error type is a conversion: it calls a body, so it never folds
        # (docs/design/error-conversion.md section 7).
        if self._names_an_error_type(expr.target_type):
            er.emit(self.reporter, er.ERR.CE0108, span, what="an `as` conversion")
            return None
        value = self.evaluate(expr.expr, expr.target_type, span)
        if value is None:
            return None

        cast = cast_constant(value, expr.target_type)
        if cast is None:
            er.emit(self.reporter, er.ERR.CE0111, span,
                    from_type=display_type(value.semantic_type),
                    to_type=display_type(expr.target_type))
        return cast

    def _names_an_error_type(self, ty: Type) -> bool:
        if isinstance(ty, UnknownType):
            ty = getattr(self.enum_table, "by_name", {}).get(ty.name, ty)
        return is_error_type(ty)

    def _evaluate_index(self, expr: IndexAccess, expected_type: Type,
                        span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate an index into an array constant.

        A constant cannot trap, so the bounds a body leaves to run time (RE2020) are
        compile-time diagnostics here, the same codes a constant index in a body gets.
        """
        base = self.evaluate(expr.array, None, span)
        if base is None:
            return None

        if not isinstance(base, AggregateConstant):
            er.emit(self.reporter, er.ERR.CE0110, span, op='index of a non-array constant')
            return None

        index = self.evaluate(expr.index, BuiltinType.I32, span)
        if index is None:
            return None

        if not is_integer_constant(index) or isinstance(index.value, bool) \
                or not isinstance(index.value, int):
            er.emit(self.reporter, er.ERR.CE0110, span, op='array index that is not an integer')
            return None

        if index.value < 0:
            er.emit(self.reporter, er.ERR.CE2056, expr.index.loc, index=index.value)
            return None

        if index.value >= len(base.elements):
            er.emit(self.reporter, er.ERR.CE2012, expr.index.loc,
                    index=index.value, size=len(base.elements))
            return None

        return base.elements[index.value]

    def _checked(self, op: str, folded: integer_ops.Folded, semantic_type: Type,
                 span: Optional[Span]) -> Optional[ConstantValue]:
        """The value of an overflow-checked operation, or CE2077 when it left its type."""
        if folded.overflows:
            emit_overflow(self.reporter, op, folded.value, semantic_type, span)
            return None
        return ScalarConstant(folded.value, semantic_type)

    def _eval_arithmetic(self, node: BinaryOp, left: ConstantValue, right: ConstantValue,
                         span: Optional[Span]) -> Optional[ConstantValue]:
        """`+ - * / %`: the kernel for an integer pair, the float arithmetic otherwise.

        A pair of two kinds is CE2510's to report, and its value here is the float one.
        """
        if not is_numeric_constant(left) or not is_numeric_constant(right):
            er.emit(self.reporter, er.ERR.CE0110, span,
                    op=f'{_NOT_NUMERIC[node.op]} on non-numeric type')
            return None

        if is_integer_constant(left) and is_integer_constant(right):
            answer = integer_ops.binary(node.op, left.value, right.value,  # type: ignore[arg-type]
                                        left.semantic_type)
            if isinstance(answer, integer_ops.Refusal):
                er.emit(self.reporter, er.ERR.CE0112, span)
                return None
            return self._checked(node.op, answer, left.semantic_type, span)

        value = float_arithmetic(node.op, left, right)
        if value is None:
            er.emit(self.reporter, er.ERR.CE0112, span)
        return value

    def _eval_width_defined(self, left: ConstantValue, right: ConstantValue, op: str,
                            span: Optional[Span]) -> Optional[ConstantValue]:
        """`& | ^ << >>`: the kernel keeps the bits of the type, and none of them reports.

        A count past the width is CE2512 at the shift; the kernel still gives it an
        answer, so the fold never fails on it.
        """
        if not is_integer_constant(left) or not is_integer_constant(right):
            what = 'shift' if op in SHIFT_OPS else f'bitwise {op}'
            er.emit(self.reporter, er.ERR.CE0110, span, op=f'{what} on non-integer type')
            return None

        answer = integer_ops.binary(op, left.value, right.value,  # type: ignore[arg-type]
                                    left.semantic_type)
        if isinstance(answer, integer_ops.Refusal):
            er.emit(self.reporter, er.ERR.CE0110, span, op=answer.value)
            return None
        return ScalarConstant(answer.value, left.semantic_type)

    def _eval_logical(self, left: ConstantValue, right: ConstantValue, op: str, span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate logical operation (and, or, xor)."""
        if not is_bool_constant(left) or not is_bool_constant(right):
            er.emit(self.reporter, er.ERR.CE0110, span, op=f'logical {op} on non-boolean type')
            return None

        return ScalarConstant(LOGICAL[op](bool(left.value), bool(right.value)),
                              BuiltinType.BOOL)

    def _eval_comparison(self, left: ConstantValue, right: ConstantValue, op: str, span: Optional[Span]) -> Optional[ConstantValue]:
        """Evaluate comparison operation (`compare_constants`). The typecheck pass owns the
        rule for a body; this evaluator has to agree with it, or a constant refuses what a
        local accepts."""
        value = compare_constants(op, left, right)
        if value is None:
            er.emit(self.reporter, er.ERR.CE0110, span, op=f'comparison {op} on non-comparable types')
        return value

    # The one dispatch. A kind absent here is CE0108 in `evaluate`; `NOT_CONSTANT` names
    # which kinds that is meant for, and the totality gate holds the two sets against the
    # `Expr` union.
    HANDLERS: Mapping[type, Callable[..., Optional[ConstantValue]]] = {
        IntLit: _evaluate_int_lit,
        FloatLit: _evaluate_float_lit,
        BoolLit: _evaluate_bool_lit,
        CharLit: _evaluate_char_lit,
        StringLit: _evaluate_string_lit,
        BinaryOp: _evaluate_binary_op,
        UnaryOp: _evaluate_unary_op,
        ArrayLiteral: _evaluate_array_literal,
        Name: _evaluate_name,
        CastExpr: _evaluate_cast,
        IndexAccess: _evaluate_index,
        InterpolatedString: _evaluate_interpolation,
        Call: _evaluate_struct_construction,
        MemberAccess: _evaluate_member_access,
        DotCall: _evaluate_dot_call,
    }

