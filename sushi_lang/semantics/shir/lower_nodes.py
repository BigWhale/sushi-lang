"""Body lowering: each AST statement and expression gives one SHIR node (docs/design/ir.md 7.10).

ONE table, `LOWERING`, gives the lowering of each AST body class that lowering handles,
keyed on the class (gate: `tests/unit/test_shir_lowering_is_one_table.py`). A class with
no row is a HOLE: lowering makes a `Hole` that names the AST class, records it, and the
compile goes on. When the variable that `STRICT_VARIABLE` names
is `1`, a hole is an internal error (CE0000) instead, except in a unit whose
scope pass reported an error (`stops_on_hole`). The hole of a name with no declaration,
and of a form that the language always refuses (a named argument outside a struct
construction, type arguments after a dot or on a struct, a slice with a reversed range,
a call of a name that the namespace does not hold), never stops the compile
(`error_hole`). A value that carries
the `nom` marker outside a call argument is a `Take` of it: the AST builder puts the marker
there only in a `let` initializer and in a `return` (ir.md 7.4).

A call argument has a second table, `ARGUMENTS`: the classes that are the FORM of an
argument there, and no value of their own. `nom x`, `peek x` and `poke x` are the written
marker of the `Arg`, and `xs...` is a bloom. The argument of a struct or a variant
construction is an `Arg` too. In any other position, `peek x` and `poke x` are a `Borrow`
(a reference `let` gives one too, from the same function). A pattern has a third table,
`PATTERNS` in `lower_patterns.py`, and the `Match` row lowers each arm through it. The
constructions, the member read, the index, the slice and the range are rows of
`LOWERING`, and `lower_aggregates.py` holds their lowering. A lambda and a destructure
declare locals; they are rows of `LOWERING` too, and `lower_binders.py` holds their
lowering. An `expand` declares its binder, and it is a row of `LOWERING` with its lowering in
`lower_binders.py` too. An `assert` keeps its message as an expression, because the message is
evaluated only when the condition is false (ir.md 7.5).

A name lowers to the answer that the scope pass recorded for it (ir.md 7.1): a local, a
constant, a unit `var` or a function. A name with no declaration (`Unresolved`), and a
type or a namespace written as a value, is a hole: the program has an error, and SHIR has
no node for such a name. A program with an unresolved name always has an error (CE1001,
CE1002, or CE0144 for a type pack name), so its hole never stops the compile. The binder of a `let` gives a `ShirLocal`, with the `LocalId`
that the scope pass recorded for it. A binder with no name span is one that the AST
builder made: its local is hidden, with no name (ir.md 7.2).

Lowering records no value on a node, also where the typecheck pass reads one (a divisor,
a shift count, an operand of the overflow check): the value depends on the type of the
position, and lowering has no types (ir.md 7.4).

Every id comes from the counter of the body in the order of the walk, a node before its
operands, so a body gives the same ids on every run (ir.md 11.3).
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional, Sequence, TypeAlias, TypeVar, cast

from sushi_lang.internals import errors as er
from sushi_lang.internals.report import Span
from sushi_lang.semantics import ast as a
from sushi_lang.semantics.param_modes import Convention, borrow_mode, receiver_mode
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import bindings as bd
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s
from sushi_lang.semantics.shir.body import CopyRange, ExpandCopies, ShirLocal
from sushi_lang.semantics.shir.decls import DeclNames
from sushi_lang.semantics.shir.ids import IdAllocator, LocalId, ShirId
from sushi_lang.semantics.shir.lookup import CALLABLE_KINDS, TYPE_KINDS, DeclLookup
from sushi_lang.semantics.shir.lower_aggregates import (
    enum_init, lower_array, lower_from, lower_index, lower_member, lower_new, lower_range,
    lower_tuple, struct_init,
)
from sushi_lang.semantics.shir.lower_binders import (
    lower_destructure,
    lower_expand,
    lower_lambda,
    lower_tuple_rebind,
)
from sushi_lang.semantics.shir.lower_patterns import lower_match
from sushi_lang.semantics.receiver import RECEIVER_NAME, written_name_of
from sushi_lang.semantics.shir.nodes import Hole, ShirBlock, TypeRef, UnknownMember
from sushi_lang.semantics.typesys import BorrowMode, BuiltinType, ReferenceType, UnknownType

#: The variable that makes a hole stop the compile. One place reads it (gate:
#: `tests/unit/test_shir_strict_is_read_once.py`).
STRICT_VARIABLE = "SUSHI_SHIR_STRICT"

#: The name of this stage in an internal error.
STAGE = "lowering"


def is_strict() -> bool:
    """True when the strict variable is `1`: a SHIR fault is an internal error."""
    return os.environ.get(STRICT_VARIABLE) == "1"


def stops_on_hole(scope_failed: bool) -> bool:
    """True when a hole of a unit stops the compile (docs/compiler-reference.md, Dump SHIR).

    The strict variable must be `1`, and the scope pass of the unit must have reported no
    error. A type name written as a value is a hole, and the scope pass reports CE2105 for
    it, so in a unit with a scope error the error of the scope pass stays the diagnostic
    of the program. A name with no declaration never stops the compile (`error_hole`).
    """
    return not scope_failed and is_strict()


@dataclass(slots=True)
class BodyLowerer:
    """The state of the lowering of one body.

    `holes` is the record of the program, shared by every body. `fallback` is the span of
    a node that has none of its own: the span of its declaration. `lookup` reads the
    declaration tables; with no lookup, a call on a type name or a namespace is a hole.
    `stops` is true when a hole is an internal error (`stops_on_hole`). `template` is true
    in the body of a template check, the one body that may hold an `Expand` (ir.md 4.5).
    `locals` holds the local of each binder that the body declares, in the order of the
    walk. `copies` holds the copy boundaries of each block that holds copies of an
    unrolled `expand` (ir.md 7.2). `loops` counts the loop bodies that the walk is in, as
    the scope pass counts them for CE1003.
    """
    ids: IdAllocator[ShirId]
    decls: DeclNames
    bindings: bd.Bindings
    holes: list[Hole]
    fallback: Span
    lookup: Optional[DeclLookup] = None
    stops: bool = False
    template: bool = False
    locals: list[ShirLocal] = field(default_factory=list, init=False)
    copies: ExpandCopies = field(default_factory=ExpandCopies, init=False)
    in_initializer: bool = field(default=False, init=False)
    loops: int = field(default=0, init=False)

    @contextmanager
    def loops_at(self, depth: int) -> Iterator[None]:
        """Lower with `depth` loops around the walk: one more for a loop body, 0 for a
        lambda body, which a `break` cannot leave (#1272)."""
        saved, self.loops = self.loops, depth
        try:
            yield
        finally:
            self.loops = saved

    def stmt(self, node: Any) -> s.ShirStmt:
        row = LOWERING.get(type(node))
        return self.hole(node) if row is None else cast(s.ShirStmt, row(self, node))

    def expr(self, node: Any) -> e.ShirExpr:
        """The expression `node` in the position of a value, where `nom` is a take."""
        return self.take(node) if node.nom_marked else self.value(node)

    def take(self, node: Any) -> e.Take:
        """`nom s.out` in a `let` or a `return`: a `Take` of the place as written.

        That the place is one step off a name that the body owns is a rule of the borrow
        pass, and lowering records the written shape.
        """
        ident = self.ident()
        start, end = node.nom_span, self.span(node)
        span = end if start is None else Span(start.line, start.col, end.end_line, end.end_col)
        return e.Take(ident, span, self.value(node))

    def value(self, node: Any) -> e.ShirExpr:
        """The expression `node`; the caller reads the marker that it carries."""
        row = LOWERING.get(type(node))
        return self.hole(node) if row is None else cast(e.ShirExpr, row(self, node))

    def block(self, node: Optional[a.Block]) -> ShirBlock:
        """A block, each statement in the written order. No block gives an empty one.

        Each statement gives one SHIR statement, except a tuple rebind: the AST builder
        splits it into a destructure and one rebind per place, and the split gives one
        `Destructure` (ir.md 7.5). The copy boundaries that the unroll marked on the
        statements of the block are read from the first statement of each, so they are
        statement ranges of the SHIR block.
        """
        ident = self.ident()
        if node is None:
            return ShirBlock(ident, self.span(node), [])
        groups = source_statements(node.statements)
        statements = [self.stmt(first) if not rest else lower_tuple_rebind(self, first, rest)
                      for first, rest in groups]
        ranges = copy_ranges([first.expand_copies for first, _rest in groups])
        if ranges:
            self.copies.record_copies(ident, ranges)
        return ShirBlock(ident, self.span(node), statements)

    def initializer(self, decl: a.ConstDef) -> ShirBlock:
        """The block of a constant or a `var` initializer: one `Return` of the value (ir.md 6.3)."""
        self.in_initializer = True
        return self.returned(decl.value, self.span(decl))

    def returned(self, value: Any, loc: Span) -> ShirBlock:
        """A block of one `Return` of `value`: an initializer, or the expression body of a lambda."""
        ident = self.ident()
        statement = s.Return(self.ident(), self.span(value), self.expr(value))
        return ShirBlock(ident, loc, [statement])

    def span(self, node: Any) -> Span:
        loc = getattr(node, "loc", None)
        return self.fallback if loc is None else loc

    def ident(self) -> ShirId:
        return self.ids.allocate()

    def binder(self, owner: object, name: str) -> LocalId:
        """The local that the scope pass recorded for the binder `name` of `owner`."""
        return binder_local(self.bindings, owner, name)

    def declare(self, local: LocalId, name: str, declared: Optional[TypeRef],
                name_span: Optional[Span], declared_loc: Optional[Span] = None,
                template_type: Optional[TypeRef] = None) -> None:
        """List the local of a binder. With no name span, the AST builder made it: hidden."""
        self.locals.append(ShirLocal(local, None if name_span is None else name, declared,
                                     name_span, declared_loc, template_type))

    def arguments(self, args: list[Any]) -> list[e.Arg]:
        """Each argument in the written order, which is the order of evaluation."""
        return _arguments(self, args)

    def held_before_dot(self, node: Any) -> Optional['HeldType']:
        """The type that a receiver name stands for, and whether its dot holds variants."""
        return held_before_dot(self, node)

    def type_before_dot(self, receiver: Any) -> Optional[BuiltinType | UnknownType]:
        """The type that `receiver` writes before a dot, or None when it is no type.

        A type name (`Sign`, `i32`), or a type behind an alias (`hm.HashMap`).
        """
        found = self.bindings.resolution_of(receiver)
        if isinstance(found, bd.TypeName):
            return _written_type(found.name)
        return _qualified_type(self, receiver)

    def hole(self, node: Any) -> Hole:
        """A construct that lowering does not handle; CE0000 when `stops` is true."""
        if self.stops:
            er.raise_internal_error("CE0000", span=self.span(node),
                                    detail=f"the {STAGE} stage does not handle the construct "
                                           f"'{type(node).__name__}'")
        return self._record(node, ())

    def error_hole(self, node: Any, *codes: str, member: Optional[UnknownMember] = None,
                   named: Optional[str] = None, call: Optional[e.ShirExpr] = None) -> Hole:
        """The hole of a program that always has an error. It never stops the compile.

        A name with no declaration is one: the error of the program (CE1001, CE1002 or
        CE0144) is its diagnostic, not an internal error (ruling of 2026-10-12). A form that
        the language always refuses with a diagnostic of a later pass is one too: a named
        argument outside a struct construction (CE6104), written type arguments after a
        dot or on a struct construction (CE6102), a slice with a reversed range (CE2122),
        a call of a name that the namespace does not hold (CE2008), a member of a type
        that is no variant (CE2045), a `break` or a `continue` outside a loop (CE1003), and
        a `self` in a static method (CE0134).

        `codes` are the codes of that error. At the end of the analysis, on every compile,
        an error hole whose codes no error offered is an internal error
        (`check_error_holes`, ir.md 7.4). In a constant or a `var` initializer,
        the constant evaluator refuses the first node that is not constant (CE0108) before
        the typecheck pass reads the form, so there the hole accepts CE0108 too. The hole
        of a member of a type that is no variant keeps the `member` that its CE2045 reads,
        the hole of a name that a namespace does not hold the `member` that its CE2008
        reads, and the hole of a named argument the first name that its CE6104 reads.
        """
        return self._record(node, (*codes, "CE0108") if self.in_initializer else codes,
                            member, named, call)

    def _record(self, node: Any, codes: tuple[str, ...], member: Optional[UnknownMember] = None,
                named: Optional[str] = None, call: Optional[e.ShirExpr] = None) -> Hole:
        made = Hole(self.ident(), self.span(node), type(node).__name__, codes, member, named,
                    call, getattr(node, "type_args_loc", None))
        self.holes.append(made)
        return made


def copy_ranges(marks: Sequence[tuple[int, ...]]) -> tuple[CopyRange, ...]:
    """The statement range of each copy that the marks of a block name.

    A mark is `Stmt.expand_copies` of one statement: the copies that hold it, the outer
    copy first. The ranges are in the order of their start, the outer copy first. The copy
    numbers of the unroll come from a counter of the process, so no range keeps one.
    """
    found: dict[int, list[int]] = {}
    for index, mark in enumerate(marks):
        for depth, copy in enumerate(mark):
            found.setdefault(copy, [index, index, depth])[1] = index + 1
    ordered = sorted(found.values(), key=lambda run: (run[0], run[2]))
    return tuple(CopyRange(start, stop) for start, stop, _depth in ordered)


def source_statements(statements: Sequence[Any]) -> list[tuple[Any, list[a.Rebind]]]:
    """The statements of a block, each with the rebinds that its source statement split off.

    The split of a tuple rebind `(a, b) := v` is a `Let` marked `rebinds` and, right after
    it, one `Rebind` of each place from its hidden binder, in the order of the binders
    (`ast_builder/statements/variables.py`). Every other statement has no rebinds.
    """
    groups: list[tuple[Any, list[a.Rebind]]] = []
    index = 0
    while index < len(statements):
        first = statements[index]
        count = len(list(a.destructure_binders(first.targets))) if _splits(first) else 0
        rest = list(statements[index + 1:index + 1 + count])
        if len(rest) != count:
            er.raise_internal_error("CE0015", message="a tuple rebind reached lowering "
                                                      "with no rebind for each place")
        groups.append((first, rest))
        index += 1 + count
    return groups


def _splits(stmt: Any) -> bool:
    """A `Let` marked `rebinds` is the split of a tuple rebind; no other class has the field."""
    return bool(getattr(stmt, "rebinds", False))


def binder_local(bindings: bd.Bindings, owner: object, name: str) -> LocalId:
    """The local that the scope pass recorded for a binder. CE0153 when it recorded none."""
    local = bindings.local_of(owner, name)
    if local is None:
        er.raise_internal_error("CE0153", span=getattr(owner, "loc", None), what="binder",
                                name=name)
    return local


# -- literals ---------------------------------------------------------------------


def _int(lw: BodyLowerer, node: a.IntLit) -> e.Lit:
    return e.Lit(lw.ident(), lw.span(node), e.IntConst(node.value, node.radix, node.byte_spelling))


def _float(lw: BodyLowerer, node: a.FloatLit) -> e.Lit:
    return e.Lit(lw.ident(), lw.span(node), e.FloatConst(node.value))


def _bool(lw: BodyLowerer, node: a.BoolLit) -> e.Lit:
    return e.Lit(lw.ident(), lw.span(node), e.BoolConst(node.value))


def _char(lw: BodyLowerer, node: a.CharLit) -> e.Lit:
    return e.Lit(lw.ident(), lw.span(node), e.CharConst(node.value))


def _string(lw: BodyLowerer, node: a.StringLit) -> e.Lit:
    return e.Lit(lw.ident(), lw.span(node), e.StrConst(node.value))


def _blank(lw: BodyLowerer, node: a.BlankLit) -> e.Lit:
    return e.Lit(lw.ident(), lw.span(node), e.BlankConst())


# -- names ------------------------------------------------------------------------


def _name(lw: BodyLowerer, node: a.Name) -> e.ShirExpr:
    """The answer of the scope pass. CE0153 when it recorded none: its backstop failed."""
    answer = lw.bindings.resolution_of(node)
    if answer is None:
        er.raise_internal_error("CE0153", span=node.loc, what="name", name=node.id)
    loc = lw.span(node)
    match answer:
        case bd.Local(local):
            if _names_no_receiver(lw, node, local):
                return lw.error_hole(node, "CE0134")
            return e.LocalRef(lw.ident(), loc, local)
        case bd.Const(name):
            return e.ConstRef(lw.ident(), loc, lw.decls.refer(name))
        case bd.Storage(name):
            return e.StorageRef(lw.ident(), loc, lw.decls.refer(name))
        case bd.Function(name):
            return e.GlobalRef(lw.ident(), loc, lw.decls.refer(name))
        case bd.Unresolved():
            return lw.error_hole(node, "CE1001", "CE1002", "CE0144")
    return lw.hole(node)


def _names_no_receiver(lw: BodyLowerer, node: a.Name, local: LocalId) -> bool:
    """Is `node` the `self` of a static method? A static has no receiver, and the collect
    pass refuses each mention of `self` in its body (CE0134)."""
    decl = lw.bindings.body
    return (isinstance(decl, (a.ExtendDef, a.FuncDef)) and decl.is_static and node.id == "self"
            and local == lw.binder(decl, "self"))


# -- operators --------------------------------------------------------------------


def _unary(lw: BodyLowerer, node: a.UnaryOp) -> e.Unary:
    ident = lw.ident()
    return e.Unary(ident, lw.span(node), node.op, lw.expr(node.expr))


def _binary(lw: BodyLowerer, node: a.BinaryOp) -> e.Binary:
    ident = lw.ident()
    lhs = lw.expr(node.left)
    rhs = lw.expr(node.right)
    return e.Binary(ident, lw.span(node), node.op, lhs, rhs)


def _cast(lw: BodyLowerer, node: a.CastExpr) -> e.Cast:
    """`v as T`: the target type as written. A conversion is a `Cast` too (ir.md 4.8)."""
    ident = lw.ident()
    return e.Cast(ident, lw.span(node), lw.expr(node.expr), node.target_type)


# -- ownership and text -----------------------------------------------------------


def _borrow(lw: BodyLowerer, node: a.Borrow) -> e.Borrow:
    """`peek x` or `poke x` outside a call argument."""
    return _borrow_of(lw, lw.span(node), node.expr, borrow_mode(node.mutability))


def _borrow_of(lw: BodyLowerer, loc: Span, place: Any, mode: BorrowMode) -> e.Borrow:
    """The one `Borrow` of lowering: a marked value, and the value of a reference `let`."""
    ident = lw.ident()
    return e.Borrow(ident, loc, lw.expr(place), mode)


def _try(lw: BodyLowerer, node: a.TryExpr) -> e.Try:
    """`v??`, kept whole: what it unwraps and converts is an answer of the typecheck pass."""
    ident = lw.ident()
    return e.Try(ident, lw.span(node), lw.expr(node.expr))


def _interp(lw: BodyLowerer, node: a.InterpolatedString) -> e.Interp:
    """`"a{x}b"`: each text part as written, an empty one too, and each hole as an expression."""
    ident = lw.ident()
    return e.Interp(ident, lw.span(node), [part if isinstance(part, str) else lw.expr(part)
                                           for part in node.parts])


# -- calls ------------------------------------------------------------------------


def _call(lw: BodyLowerer, node: a.Call) -> e.ShirExpr:
    """`f(...)`: the callee is `Named`, a name or any expression that gives a function.

    The written type arguments stand on the callee (`identity@(i32)(5)`), as written.
    A struct name as the callee is a construction (`StructInit`), and only a construction
    takes a named argument. A concrete function of another unit does not take the call
    from a struct of its name (#1076): the call is a construction when the unit declares no
    concrete function of the name and no generic function of the name is in scope
    (`DeclLookup.constructs_struct`). A construction takes no written
    type arguments, so `Pair@(i32, i32)(1, 2)` is an error hole: the language refuses it
    (CE6102, which the typecheck pass reports). A named argument on another callee is an
    error hole too (CE6104).
    """
    constructed = _constructed_type(lw, lw.bindings.resolution_of(node.callee))
    if constructed is not None:
        if node.type_args:
            return lw.error_hole(node, "CE6102")
        return struct_init(lw, node, constructed, constructed, node.args, node.field_names,
                           lw.span(node.callee))
    if node.field_names is not None:
        return lw.error_hole(node, "CE6104", named=node.field_names[0])
    ident = lw.ident()
    return e.Call(ident, lw.span(node), e.Named(lw.expr(node.callee), _type_args(node),
                                                node.type_args_loc), _arguments(lw, node.args))


def _constructed_type(lw: BodyLowerer, found: Optional[bd.Resolution]) -> Optional[str]:
    """The type name that a bare callee constructs, or None for a call: a type name, and a
    name of a concrete function of another unit that a struct takes (#1076)."""
    if isinstance(found, bd.TypeName):
        return found.name
    if (isinstance(found, bd.Function) and lw.lookup is not None
            and lw.lookup.constructs_struct(found.name)):
        return found.name
    return None


def _type_args(node: a.Call | a.DotCall | a.MethodCall) -> tuple[TypeRef, ...]:
    """The type arguments that the source writes on a call, as written; empty for none."""
    return tuple(getattr(node, "type_args", None) or ())


def _dotted(lw: BodyLowerer, node: a.DotCall | a.MethodCall) -> e.ShirExpr:
    """`x.f(...)`: what the scope pass resolved the name before the dot to decides it.

    A namespace gives what it holds: a function, or a struct to construct. A type name
    gives a variant or a static, also behind an alias (`hm.HashMap.new()`). Any other
    receiver is a value, and the target is `Dotted`: which method it calls is an answer of
    the typecheck pass (ir.md 7.4). A named argument outside a struct construction is an
    error hole (CE6104), as in `_call`. Written type arguments on a type or a value receiver
    (`Vec.at@(i32)(1)`, `xs.get@(i32)(0)`) are an error hole (CE6102) at the type arguments,
    which keeps the call with no type arguments.
    """
    found = lw.bindings.resolution_of(node.receiver)
    if isinstance(found, bd.Namespace):
        return _qualified_call(lw, node, found.name)
    if node.field_names is not None:
        return lw.error_hole(node, "CE6104", named=node.field_names[0])
    held = lw.held_before_dot(node)
    variant = None if held is None else held.variant_of(lw, node.method)
    if held is not None and variant is None:
        call: e.ShirExpr = e.Call(lw.ident(), lw.span(node), e.Static(held.ty, node.method),
                                  _arguments(lw, node.args))
        return call if not _type_args(node) else lw.error_hole(node, "CE6102", call=call)
    ty = variant if variant is not None else lw.type_before_dot(node.receiver)
    call = _static_call(lw, node, ty) if ty is not None else e.Call(
        lw.ident(), lw.span(node), e.Dotted(lw.expr(node.receiver), node.method),
        _arguments(lw, node.args))
    if not _type_args(node):
        return call
    return lw.error_hole(node, "CE6102", call=call)


@dataclass(frozen=True, slots=True)
class HeldType:
    """The type that a receiver name stands for (#1475). `name` is the written type name
    that `Self` spells (the target, or the base of a generic target), whose variants its
    dot holds; None for a type parameter, whose dot holds no variant."""
    ty: TypeRef
    name: Optional[BuiltinType | UnknownType]

    def variant_of(self, lw: BodyLowerer, member: str) -> Optional[BuiltinType | UnknownType]:
        """The one decision of a variant behind a held receiver: the written type name
        when `member` is a variant of it, else None (the call is a static of `ty`)."""
        if self.name is None or lw.lookup is None:
            return None
        return self.name if lw.lookup.is_variant(str(self.name), member) else None


def held_before_dot(lw: BodyLowerer, node: a.DotCall | a.MethodCall | a.MemberAccess
                    ) -> Optional[HeldType]:
    """The type that the receiver name of `node` stands for (#1475): a type parameter in a
    copy of a template, or `Self` of an implementation. None when the field is empty or a
    local holds the name.

    `Self` is the target (PC1), so `Self.Some(1)` and `Self.Nothing` are what `Opt.Some(1)`
    and `Opt.Nothing` give: on `extend Opt with P` and on `extend@(T) Opt@(T) with P` alike
    (the written base name, whose instance the position gives). A type parameter
    (`T.Fast()`) holds no variant: a template check cannot read a variant of an opaque
    `T`, so its call is always a static."""
    held = getattr(node, "receiver_type", None)
    if held is None or not isinstance(lw.bindings.resolution_of(node.receiver), bd.TypeName):
        return None
    if getattr(node.receiver, "id", None) != RECEIVER_NAME:
        return HeldType(held, None)
    if isinstance(held, (UnknownType, BuiltinType)):
        return HeldType(held, held)
    base = written_name_of(held)
    return HeldType(held, None if base is None else UnknownType(base))


def _qualified_call(lw: BodyLowerer, node: a.DotCall | a.MethodCall, alias: str) -> e.ShirExpr:
    """`ns.f(...)`: the alias folds into the written name of the function that it holds.

    The written type arguments stand on the callee, as on a direct call
    (`geo.nothing@(i32)()`). A struct that the namespace holds is a construction, named
    with the alias; with written type arguments (`geo.Box@(i32)(1)`) it is an error hole,
    as in `_call`. A name that the namespace does not hold is an error hole: the typecheck
    pass reads the same table and refuses the call (CE2008), and then a named argument of
    the call (CE6104). A named argument on anything else is an error hole (CE6104).
    Anything else that the namespace holds under the name is a hole.
    """
    kind = None if lw.lookup is None else lw.lookup.member_kind(alias, node.method)
    if kind == "struct" and not _type_args(node):
        return struct_init(lw, node, f"{alias}.{node.method}", node.method, node.args,
                           node.field_names, lw.span(node))
    if kind == "struct":
        return lw.error_hole(node, "CE6102")
    named = None if node.field_names is None else node.field_names[0]
    if kind is None and lw.lookup is not None:
        member = UnknownMember(alias, node.method, lw.span(node))
        if named is not None:
            return lw.error_hole(node, "CE2008", "CE6104", member=member, named=named)
        return lw.error_hole(node, "CE2008", member=member)
    if named is not None:
        return lw.error_hole(node, "CE6104", named=named)
    if kind not in CALLABLE_KINDS:
        return lw.hole(node)
    ident, name = lw.ident(), lw.decls.refer(f"{alias}.{node.method}")
    target = e.Named(e.GlobalRef(lw.ident(), lw.span(node), name), _type_args(node),
                     getattr(node, "type_args_loc", None))
    return e.Call(ident, lw.span(node), target, _arguments(lw, node.args))


def _static_call(lw: BodyLowerer, node: a.DotCall | a.MethodCall,
                 ty: BuiltinType | UnknownType) -> e.ShirExpr:
    """`T.m(...)`: a variant of the enum `T` (`EnumInit`), or a static method of `T`."""
    if lw.lookup is None:
        return lw.hole(node)
    if lw.lookup.is_variant(str(ty), node.method):
        return enum_init(lw, node, ty, node.method, node.args)
    ident = lw.ident()
    return e.Call(ident, lw.span(node), e.Static(ty, node.method), _arguments(lw, node.args))


def _qualified_type(lw: BodyLowerer, receiver: Any) -> Optional[UnknownType]:
    """`ns.T` before the dot, when the namespace `ns` holds a type `T`; else None."""
    lookup = lw.lookup
    if lookup is None:
        return None

    def behind_alias(member: a.MemberAccess) -> Optional[UnknownType]:
        found = lw.bindings.resolution_of(member.receiver)
        if not (isinstance(found, bd.Namespace) and lookup.member_kind(
                found.name, member.member) in TYPE_KINDS):
            return None
        return UnknownType(member.member, namespace=found.name)

    walked = walk_place(receiver, Step.MEMBER, stop=behind_alias)
    return None if walked.path else walked.stop


def _written_type(name: str) -> BuiltinType | UnknownType:
    """The type that a type name spells, as the AST builder makes it from an annotation."""
    try:
        return BuiltinType(name)
    except ValueError:
        return UnknownType(name)


def _arguments(lw: BodyLowerer, args: list[Any]) -> list[e.Arg]:
    """Each argument in the written order, which is the order of evaluation."""
    return [_argument(lw, arg) for arg in args]


def _argument(lw: BodyLowerer, node: Any) -> e.Arg:
    row = ARGUMENTS.get(type(node))
    if row is not None:
        return row(lw, node)
    if not node.nom_marked:
        return e.Arg(lw.value(node), None)
    return e.Arg(lw.value(node), _marker("nom"), marker_loc=node.nom_span or lw.span(node))


def _marked(lw: BodyLowerer, node: a.Borrow) -> e.Arg:
    """`peek x` or `poke x`: the marker of the argument, not a `Borrow` (ir.md 7.4)."""
    return e.Arg(lw.expr(node.expr), _marker(node.mutability), marker_loc=lw.span(node))


def _bloom(lw: BodyLowerer, node: a.Spread) -> e.Arg:
    """`xs...`: the array itself, forwarded whole."""
    return e.Arg(lw.expr(node.value), None, bloom=True, marker_loc=lw.span(node))


def _marker(word: str) -> Convention:
    """The convention that a written marker gives: `nom`, `peek` or `poke`."""
    return receiver_mode(word).convention


# -- statements -------------------------------------------------------------------


def _expr_stmt(lw: BodyLowerer, node: a.ExprStmt) -> s.ExprStmt:
    ident = lw.ident()
    return s.ExprStmt(ident, lw.span(node), lw.expr(node.expr))


def _return(lw: BodyLowerer, node: a.Return) -> s.Return:
    ident = lw.ident()
    return s.Return(ident, lw.span(node), lw.expr(node.value))


def _let(lw: BodyLowerer, node: a.Let) -> s.ShirStmt:
    """`let T x = v`: an `Assign` that initializes the local of the binder.

    The local keeps the type as written, or none. A binder that the AST builder made has no
    name span, and its local has no name (ir.md 7.2). A reference binding
    (`let poke T x = place`) takes a `Borrow` of the place, with the written mode (ir.md 7.5).
    A destructure (`let (a, b) = v`) is a `Destructure` (`lower_binders.py`).
    """
    if node.rebinds:
        er.raise_internal_error("CE0015", message="a tuple rebind reached lowering outside "
                                                  "a block")
    if node.targets is not None:
        return lower_destructure(lw, node)
    ident = lw.ident()
    local = binder_local(lw.bindings, node, node.name)
    lw.declare(local, node.name, node.ty, node.name_span, node.type_span)
    target = e.LocalRef(lw.ident(), node.name_span or lw.span(node), local)
    return s.Assign(ident, lw.span(node), target, _initial_value(lw, node), is_init=True)


def _initial_value(lw: BodyLowerer, node: a.Let) -> e.ShirExpr:
    if not isinstance(node.ty, ReferenceType):
        return lw.expr(node.value)
    return _borrow_of(lw, lw.span(node.value), node.value, node.ty.mutability)


def _rebind(lw: BodyLowerer, node: a.Rebind) -> s.Assign:
    """`place := v`: an `Assign` that frees the old value of the place (ir.md 4.6)."""
    ident = lw.ident()
    target = lw.expr(node.target)
    return s.Assign(ident, lw.span(node), target, lw.expr(node.value), is_init=False)


def _if(lw: BodyLowerer, node: a.If) -> s.If:
    return _arm(lw, node, 0)


def _arm(lw: BodyLowerer, node: a.If, index: int) -> s.If:
    """The arm `index` of an `if`. An `elif` is an `If` in the `otherwise` of the arm before it."""
    cond, block = node.arms[index]
    ident = lw.ident()
    loc = lw.span(node) if index == 0 else lw.span(cond)
    test = lw.expr(cond)
    then = lw.block(block)
    return s.If(ident, loc, test, then, _otherwise(lw, node, index + 1))


def _otherwise(lw: BodyLowerer, node: a.If, index: int) -> Optional[ShirBlock]:
    if index < len(node.arms):
        ident = lw.ident()
        return ShirBlock(ident, lw.span(node.arms[index][0]), [_arm(lw, node, index)])
    return None if node.else_block is None else lw.block(node.else_block)


def _while(lw: BodyLowerer, node: a.While) -> s.Loop:
    """`while (cond)`: a `Loop` with a `Cond` source (ir.md 7.5)."""
    ident = lw.ident()
    source = s.Cond(lw.expr(node.cond))
    return s.Loop(ident, lw.span(node), source, _loop_body(lw, node.body))


def _loop_body(lw: BodyLowerer, body: a.Block) -> ShirBlock:
    """The body of a loop: a `break` and a `continue` in it leave the loop."""
    with lw.loops_at(lw.loops + 1):
        return lw.block(body)


def _foreach(lw: BodyLowerer, node: a.Foreach) -> s.Loop:
    """`foreach (x in it)`: a `Loop` with an `Items` source (ir.md 7.5).

    The source holds what the source says: the iterable, the binder and its written mode.
    The walk kind is an answer of the typecheck pass (ir.md 7.7), and lowering records
    nothing about it. The `let` that the AST builder put at the top of the body of a `??`
    binder is the first statement of the body, and it lowers as every `let` does.
    """
    ident = lw.ident()
    iterable = lw.expr(node.iterable)
    source = s.Items(iterable, _loop_binder(lw, node),
                     _item_mode(node.item_borrow, node.item_borrow_span))
    body = _loop_body(lw, node.body)
    if node.item_try_let is not None and node.item_type is not None:
        _write_type(lw, node.item_try_let, node.item_type)
    return s.Loop(ident, lw.span(node), source, body)


def _loop_binder(lw: BodyLowerer, node: a.Foreach) -> LocalId | s.Discard:
    """The binder of a loop: `Discard` for `_`, else its local.

    A binder that the AST builder made, for a `??` binder or a tuple binder, is a hidden
    local (ir.md 7.2). A type written on a `??` binder names the value of the `let`, not
    the item, so the hidden local has no type.
    """
    if node.item_discarded:
        return s.Discard()
    local = binder_local(lw.bindings, node, node.item_name)
    if node.item_try_let is not None or node.item_name_span is None:
        lw.locals.append(ShirLocal(local, None, None, None))
    else:
        lw.locals.append(ShirLocal(local, node.item_name, node.item_type, node.item_name_span,
                                   node.item_type_span))
    return local


def _write_type(lw: BodyLowerer, let: a.Let, ty: TypeRef) -> None:
    """The written type of a `??` binder, on the local of the `let` that unwraps the item."""
    local = binder_local(lw.bindings, let, let.name)
    for made in lw.locals:
        if made.id == local:
            made.declared = ty


def _item_mode(marker: Optional[str], loc: Optional[Span]) -> s.ItemMode:
    return s.Bare() if marker is None else s.Ref(borrow_mode(marker), loc)


def _assert(lw: BodyLowerer, node: a.Assert) -> s.Assert:
    """`assert(cond, message)`."""
    ident = lw.ident()
    cond = lw.expr(node.cond)
    message = None if node.message is None else lw.expr(node.message)
    return s.Assert(ident, lw.span(node), cond, message)


def _break(lw: BodyLowerer, node: a.Break) -> s.Break | Hole:
    return _jump(lw, node, s.Break)


def _continue(lw: BodyLowerer, node: a.Continue) -> s.Continue | Hole:
    return _jump(lw, node, s.Continue)


_Jump = TypeVar("_Jump", s.Break, s.Continue)


def _jump(lw: BodyLowerer, node: a.Break | a.Continue, kind: type[_Jump]) -> _Jump | Hole:
    """A `break` or a `continue`. Outside a loop, the scope pass always refuses it (CE1003):
    an error hole."""
    if not lw.loops:
        return lw.error_hole(node, "CE1003")
    return kind(lw.ident(), lw.span(node))


def _print(lw: BodyLowerer, node: a.Print) -> s.ExprStmt:
    return _builtin_statement(lw, node, "print")


def _println(lw: BodyLowerer, node: a.PrintLn) -> s.ExprStmt:
    return _builtin_statement(lw, node, "println")


def _builtin_statement(lw: BodyLowerer, node: a.Print | a.PrintLn, name: str) -> s.ExprStmt:
    """A `print` statement is a call of a built-in function, with the value as its argument."""
    ident = lw.ident()
    call = e.Call(lw.ident(), lw.span(node), e.BuiltinFn(name),
                  [_argument(lw, node.value)])
    return s.ExprStmt(ident, lw.span(node), call)


Lower: TypeAlias = Callable[[BodyLowerer, Any], "e.ShirExpr | s.ShirStmt"]

#: The lowering of each AST body class that lowering handles. A class with no row is a hole.
LOWERING: dict[type, Lower] = {
    a.IntLit: _int,
    a.FloatLit: _float,
    a.BoolLit: _bool,
    a.CharLit: _char,
    a.StringLit: _string,
    a.BlankLit: _blank,
    a.Name: _name,
    a.UnaryOp: _unary,
    a.BinaryOp: _binary,
    a.CastExpr: _cast,
    a.Borrow: _borrow,
    a.TryExpr: _try,
    a.InterpolatedString: _interp,
    a.Call: _call,
    a.DotCall: _dotted,
    a.MethodCall: _dotted,
    a.MemberAccess: lower_member,
    a.TupleLiteral: lower_tuple,
    a.ArrayLiteral: lower_array,
    a.DynamicArrayFrom: lower_from,
    a.DynamicArrayNew: lower_new,
    a.RangeExpr: lower_range,
    a.IndexAccess: lower_index,
    a.Lambda: lower_lambda,
    a.ExprStmt: _expr_stmt,
    a.Return: _return,
    a.Print: _print,
    a.PrintLn: _println,
    a.Let: _let,
    a.Rebind: _rebind,
    a.If: _if,
    a.While: _while,
    a.Foreach: _foreach,
    a.Match: lower_match,
    a.Assert: _assert,
    a.Expand: lower_expand,
    a.Break: _break,
    a.Continue: _continue,
}

LowerArg: TypeAlias = Callable[[BodyLowerer, Any], e.Arg]

#: The AST classes that are the form of a call argument, with no value of their own there.
ARGUMENTS: dict[type, LowerArg] = {
    a.Borrow: _marked,
    a.Spread: _bloom,
}
