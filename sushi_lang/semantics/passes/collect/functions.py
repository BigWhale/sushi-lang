"""Function and extension method collection."""

from __future__ import annotations
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple, TYPE_CHECKING

from sushi_lang.internals.report import Origin, Reporter, Span
from sushi_lang.internals import errors as er
from sushi_lang.internals.errors import ERR

if TYPE_CHECKING:
    from sushi_lang.semantics.borrowed_return import BorrowedReturn
    from sushi_lang.semantics.passes.collect.structs import StructTable, GenericStructTable
    from sushi_lang.semantics.passes.collect.enums import EnumTable, GenericEnumTable
    from sushi_lang.semantics.passes.collect.perks import PerkTable
from sushi_lang.semantics.ast import (
    DontPanicMarker,
    Program,
    FuncDef,
    ExtendDef,
    BoundedTypeParam,
    Block,
)
from sushi_lang.semantics.passes.collect.unit_names import RefusedDeclarations
from sushi_lang.semantics.typesys import (
    Type,
    ArrayType,
    DynamicArrayType,
    FunctionType,
    IteratorType,
    ReferenceType,
)
from sushi_lang.semantics.generics.types import (
    TemplateId,
    TypeParameter,
    GenericTypeRef,
    TypeParam,
)

from sushi_lang.semantics.unit_symbols import UnitOwnedSymbols
from sushi_lang.semantics.visibility import (
    StdlibReach,
    EXTENSION_METHOD,
    ExtensionClaim,
    VisibilityTable,
    extension_method_name,
    extensions_collide,
    home_unit_of,
    library_clash_origin,
    record_declaration,
    warn_shadowed_export,
)

from .utils import (emit_variant_collision, extract_type_param_names, param_from_node,
                    reject_reference_in, reject_misplaced_expands, reject_self_in_body,
                    reject_try_in_body, reject_type_pack_param, reject_variadic_param)
from sushi_lang.semantics.generics.extension_targets import (
    CONCRETE_EXTENSION_TARGETS, ITERATOR_BASE_KEY, RefusalRecord, classify_extension_target,
    element_base_key, reject_bound_on_type, reject_mixed_target, reject_undeclared_target_names,
    reject_unwritable_target)
from sushi_lang.semantics.type_resolution import resolve_unknown_type
from sushi_lang.semantics.conversions import ConversionTable
from .conversions import Filed, collect_conversion
from .dont_panic import MarkerGate, check_dont_panic
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.generics.name_mangling import method_symbol
from sushi_lang.semantics.generics.tuples import is_tuple_type


def deep_type_params(ty: Optional[Type], params: Dict[str, TypeParameter]) -> Optional[Type]:
    """Convert every UnknownType that `params` names into its TypeParameter, THROUGH
    the whole signature type -- nested GenericTypeRef arguments, function types and
    array elements included, where the old top-level convert stopped.

    `params` maps a name to the parameter it becomes: an owner-less one for an extension
    template (`bare_type_params`), the opaque one of a function template (#1070)."""
    if ty is None or not params:
        return ty
    from sushi_lang.semantics.generics.types import substitute_type_params
    return substitute_type_params(ty, dict(params))


def bare_type_params(names) -> Dict[str, TypeParameter]:
    """Each name as a type parameter with no owner: what a template record stores."""
    return {n: TypeParameter(name=n) for n in names}


def opaque_type_params(type_params, unit: Optional[str], template: str,
                       bound_forms: Optional[Dict[str, str]] = None, *,
                       perks: 'PerkTable') -> Dict[str, TypeParameter]:
    """The opaque parameter of each type parameter of one template (#1070).

    The ONE builder of an opaque parameter: its owner is the template, and it carries
    the constraint names, the superperks they imply (`perks`, PC15) and the span of the
    written parameter. A pack parameter has none: each `expand` of it binds an element
    type (`opaque_pack_element`). `bound_forms` spells a bound on a receiver parameter
    of an extension or a perk template in the target's own form.
    """
    owner = TemplateId(unit, template)
    forms = bound_forms or {}
    return {tp.name: TypeParameter(tp.name, owner=owner,
                                   constraints=tuple(tp.constraints or ()),
                                   implied=_implied(perks, tp.constraints),
                                   span=tp.loc, bound_form=forms.get(tp.name),
                                   bound_names_no_perk=_names_no_perk(perks, tp.constraints))
            for tp in type_params
            if isinstance(tp, BoundedTypeParam) and not tp.is_pack}


def opaque_pack_element(pack: BoundedTypeParam, unit: Optional[str], template: str,
                        element: int, binder: str,
                        binder_span: Optional[Span], *,
                        perks: 'PerkTable') -> TypeParameter:
    """The element type that one `expand` of a pack template binds (#1070, R6).

    It is an opaque parameter of the template, with the constraints of the pack and its
    own element number: two `expand`s of one pack bind two types.
    """
    return TypeParameter(pack.name, owner=TemplateId(unit, template),
                         constraints=tuple(pack.constraints or ()),
                         implied=_implied(perks, pack.constraints), span=pack.loc,
                         bound_names_no_perk=_names_no_perk(perks, pack.constraints),
                         element=element, binder=binder, binder_span=binder_span)


def _names_no_perk(perks: 'PerkTable', constraints) -> bool:
    """A constraint names no perk: CE4003 at the bound is its one fault."""
    return any(perks.get(name) is None for name in constraints or ())


def _implied(perks: 'PerkTable', constraints) -> Tuple[str, ...]:
    """The superperks of `constraints` that are not written as constraints."""
    written = tuple(constraints or ())
    return tuple(perk for perk in perks.closure(written) if perk not in written)


def is_explicit_result_type(ty: Optional[Type]) -> bool:
    """Check if a type is an explicit Result<T, E>."""
    if ty is None:
        return False
    from sushi_lang.semantics.generics.results import is_result_enum
    if is_result_enum(ty):
        return True
    if isinstance(ty, GenericTypeRef) and ty.base_name == "Result":
        return True
    return False


def validate_variadic_params(reporter: 'Reporter', params: List['Param']) -> None:
    """Validate native variadic '...T' parameter placement and element type."""
    variadic_indices = [i for i, p in enumerate(params) if p.is_variadic]
    if not variadic_indices:
        return

    if len(variadic_indices) > 1:
        second = params[variadic_indices[1]]
        er.emit(reporter, ERR.CE0114, second.name_span,
                message="a function may declare at most one variadic '...T' parameter")
        return

    idx = variadic_indices[0]
    vparam = params[idx]
    if idx != len(params) - 1:
        er.emit(reporter, ERR.CE0114, vparam.name_span,
                message="a variadic '...T' parameter must be the last parameter")
        return

    # Reject a reference element type (T cannot be peek/poke). A borrow cannot be
    # owned or moved into the callee-owned collected array.
    element_ty = vparam.ty.base_type if isinstance(vparam.ty, DynamicArrayType) else vparam.ty
    if isinstance(element_ty, ReferenceType):
        er.emit(reporter, ERR.CE0114, vparam.type_span or vparam.name_span,
                message="a variadic '...T' element type cannot be a reference")
        return

    # A dynamic-array element type (`...T[]`) is allowed: the call site MOVES each
    # move-managed source array into the collected array (bloom semantics per element),
    # so the callee owns and recursively destroys them exactly once with no double-free.


def validate_type_pack_params(
    reporter: 'Reporter',
    type_params_raw: Optional[List],
    params: List['Param'],
    fallback_span: Optional[Span],
) -> None:
    """Validate v2 type-pack parameter placement, count, and consistency."""
    type_params = type_params_raw if isinstance(type_params_raw, list) else []
    pack_type_param_indices = [
        i for i, tp in enumerate(type_params)
        if isinstance(tp, BoundedTypeParam) and tp.is_pack
    ]
    pack_type_param_names = {
        type_params[i].name for i in pack_type_param_indices
    }

    if len(pack_type_param_indices) > 1:
        offending = type_params[pack_type_param_indices[1]]
        er.emit(reporter, ERR.CE0117, offending.loc or fallback_span,
                message=f"a function may declare at most one type-pack parameter '...{offending.name}'")
    elif len(pack_type_param_indices) == 1:
        idx = pack_type_param_indices[0]
        if idx != len(type_params) - 1:
            offending = type_params[idx]
            er.emit(reporter, ERR.CE0117, offending.loc or fallback_span,
                    message=f"a type-pack parameter '...{offending.name}' must be the last type parameter")

    pack_value_indices = [
        i for i, p in enumerate(params) if p.is_pack
    ]

    if len(pack_value_indices) > 1:
        offending = params[pack_value_indices[1]]
        er.emit(reporter, ERR.CE0117, offending.name_span or fallback_span,
                message=f"a function may declare at most one type-pack value parameter '...{offending.name}'")
    elif len(pack_value_indices) == 1:
        idx = pack_value_indices[0]
        pack_param = params[idx]

        if idx != len(params) - 1:
            er.emit(reporter, ERR.CE0117, pack_param.name_span or fallback_span,
                    message=f"a type-pack value parameter '...{pack_param.name}' must be the last parameter")

        # No mixing with a v1 native variadic (CE0118).
        if any(p.is_variadic for p in params):
            er.emit(reporter, ERR.CE0118, pack_param.name_span or fallback_span,
                    message="a type-pack parameter '...Ts' cannot be combined with a native variadic '...T'")

        pack_elem_name = getattr(pack_param.ty, "name", None)
        if pack_elem_name not in pack_type_param_names:
            er.emit(reporter, ERR.CE0117, pack_param.type_span or pack_param.name_span or fallback_span,
                    message=f"type-pack value parameter '...{pack_param.name}' has no matching type-pack type parameter '...{pack_elem_name}'")


def reject_pack_type_outside_its_parameter(
    reporter: 'Reporter',
    fn: FuncDef,
    type_params_raw: Optional[List],
    fallback_span: Optional[Span],
) -> bool:
    """CE0147: a pack name as a type anywhere but its own `...Ts name` parameter (#1167).

    Judged where the template is written, over its signature and its body, so a template
    no call instantiates is refused too. True when it refused something.
    """
    from sushi_lang.semantics.ast_walk import types_in_body
    from sushi_lang.semantics.type_walk import walk_named_types
    from sushi_lang.semantics.typesys import UnknownType

    packs = {tp.name for tp in (type_params_raw if isinstance(type_params_raw, list) else [])
             if isinstance(tp, BoundedTypeParam) and tp.is_pack}
    if not packs:
        return False
    mentions = [(p.ty, p.type_span or p.name_span) for p in fn.params or () if not p.is_pack]
    mentions += [(fn.ret, fn.ret_span), (fn.err_type, fn.err_span)]
    mentions += list(types_in_body(fn.body))
    refused = False
    for ty, span in mentions:
        named = next((inner.name for inner in walk_named_types(ty, through_declarations=False)
                      if isinstance(inner, (UnknownType, TypeParameter))
                      and inner.name in packs), None)
        if named is not None:
            er.emit(reporter, ERR.CE0147, span or fallback_span, name=named)
            refused = True
    return refused


@dataclass
class Param:
    """Function parameter with type information."""
    name: str
    ty: Optional[Type]
    name_span: Optional[Span]
    type_span: Optional[Span]
    index: int
    is_variadic: bool = False         # True for a trailing native variadic ...T param;
    is_pack: bool = False             # True for a v2 type-pack value-param (...Ts args);
    is_nom: bool = False              # `nom T name`: the CALLEE takes ownership. Read it
                                      # through semantics/param_modes.py, never directly.
    written_ty: Optional[Type] = None  # read it through `written_type_of`


def convert_param_types(
        params: List['Param'],
        convert: Callable[[Optional[Type]], Optional[Type]]) -> List['Param']:
    """Rebuild each parameter with its type converted and every other field kept.

    `dataclasses.replace` and not a field list: a rebuild that spells out what it
    copies drops what it forgets, and that is how `is_pack` was lost (#694).
    """
    return [replace(p, ty=convert(p.ty)) for p in params]


@dataclass
class FuncSig:
    """A collected function signature."""
    name: str
    loc: Optional[Span] = None
    name_span: Optional[Span] = None
    ret_type: Optional[Type] = None
    ret_span: Optional[Span] = None
    params: List[Param] = field(default_factory=list)
    is_public: bool = False              # True if declared with 'public' keyword
    unit_name: Optional[str] = None      # Which unit this function belongs to (for multi-file)
    filename: Optional[str] = None       # The file it was declared in. This pass walks every
                                         # unit through ONE reporter (unlike the per-unit passes,
                                         # which build their own), so a cross-unit duplicate has
                                         # to name its file explicitly or it renders against
                                         # whichever file the reporter happens to be pointing at.
    err_type: Optional[Type] = None      # The `| E` channel; None is a bare function
    borrowed_return: Optional['BorrowedReturn'] = None  # A `peek T` return (#1229)


@dataclass
class GenericFuncDef:
    """Generic function definition with type parameters."""
    name: str                                    # Function name (e.g., "compute_hash")
    type_params: tuple[TypeParam, ...]           # Type parameters (TypeParameter or BoundedTypeParam)
    params: List[Param]                          # Parameters (may contain TypeParameter in types)
    ret: Optional[Type]                          # Return type (may be TypeParameter)
    body: Block                                  # Function body (not monomorphized yet)
    is_public: bool = False
    loc: Optional[Span] = None
    name_span: Optional[Span] = None
    ret_span: Optional[Span] = None
    err_type: Optional[Type] = None              # The `| E` channel; None is a bare function
    err_span: Optional[Span] = None              # Where the channel is written (#662); an
                                                 # instance is a copy of this node and the
                                                 # signature walk reads the span off it
    unit_name: Optional[str] = None              # Unit that declared it; a monomorphized instance goes home to it
    filename: Optional[str] = None               # The file it was declared in, for the same reason `FuncSig`
                                                 # carries one: this pass shares ONE reporter across units
    resolved_result: Optional[Type] = None       # An instance's spelled Result return, interned
                                                 # by the resolve pass, as on `FuncDef` (#857)
    written_channel: Optional[bool] = None       # On an instance: the template's written
                                                 # channel, as on `FuncDef`
    # Each type parameter's opaque form, by name (#1070): what the record's signature is
    # written in, and the substitution the template check cuts its body with.
    opaque: Dict[str, TypeParameter] = field(default_factory=dict)
    # On an instance: the template it is a copy of, as on `FuncDef`.
    template_id: Optional['TemplateId'] = None
    # The `dont_panic` marker, as on `FuncDef`. An instance is a copy of this node, so
    # it carries the marker of its template (docs/design/dont-panic.md, D6).
    dont_panic: Optional[DontPanicMarker] = None
    # A `peek T` return (#1229). An instance is a copy of this node, so it shares the
    # record, and its source set is the one of the template as written.
    borrowed_return: Optional['BorrowedReturn'] = None


class Redeclaration(Enum):
    """What a name already taken means for the declaration that takes it again."""

    REFUSED = "refused"   # dropped; a diagnostic named why
    REPLACE = "replace"   # this one takes the flat name from the other (CW3002)
    COEXIST = "coexist"   # both stand: two units, two symbols


@dataclass(eq=False)
class FunctionTable(UnitOwnedSymbols[FuncSig]):
    """Table of function signatures collected by the collect pass.

    The two views are `UnitOwnedSymbols`'. A name a consumer shadows leaves the flat
    view (`_drop`), so without the second index a library's own body has no way back
    to its own signature -- issue #487 (`docs/design/unit-namespaces.md` section 13.1).
    """


@dataclass(eq=False)
class GenericFunctionTable(UnitOwnedSymbols[GenericFuncDef]):
    """Table of generic function definitions collected by the collect pass.

    The same two views `FunctionTable` carries, for the same reason: two units may
    each declare `twin@(T)` (#495).
    """


def _element_target_kind(base: str) -> str:
    """How a duplicate names the target of a template with one element."""
    return "an iterator target" if base == ITERATOR_BASE_KEY else "an array target"


def _target_base_name(target_type: Optional[Type]) -> Optional[str]:
    """The declared NAME an extension target names, before instantiation.

    `Shape` for a bare name and for a resolved enum or struct, `Shape` for
    `Shape@(T)`, None for a builtin or an array target -- neither has variants.
    """
    if isinstance(target_type, GenericTypeRef):
        return target_type.base_name
    name = getattr(target_type, "name", None)
    return name if isinstance(name, str) else None


@dataclass
class ExtensionMethod:
    """A collected extension method signature."""
    target_type: Optional[Type]  # Type being extended (i8, i16, i32, i64, u8, u16, u32, u64, f32, f64, bool, string)
    name: str                    # Method name (add, multiply, etc.)
    loc: Optional[Span] = None
    target_type_span: Optional[Span] = None
    name_span: Optional[Span] = None
    ret_type: Optional[Type] = None
    ret_span: Optional[Span] = None
    params: List[Param] = field(default_factory=list)  # Parameters excluding implicit 'self'
    self_mode: Optional[str] = None  # "peek"/"poke" for a `poke self` receiver (#327);
    filename: Optional[str] = None   # The file it was declared in; #473 missed this record
    unit_name: Optional[str] = None  # The unit that declared it
    err_type: Optional[Type] = None  # `| E`: the method returns Result@(ret, E) (ruling 1)
    err_span: Optional[Span] = None
    # A `static` method has no receiver and is called on the type name (#542). The flag
    # is what keeps the two callable shapes apart: an instance call may not reach a
    # static, and a type-name call may not reach an instance method.
    is_static: bool = False
    # The `public` marker; the declaring unit is `unit_name`.
    is_public: bool = False
    # A copy of a generic-target template: the template, and its target as written. One
    # written declaration is one fault, so a diagnostic groups the copies by these.
    template_id: Optional[TemplateId] = None
    template_target: Optional[str] = None
    template_header: Optional[str] = None
    # A `peek T` return (#1229); a copy of a template shares the record of the template.
    borrowed_return: Optional['BorrowedReturn'] = None
    # The solved method-level type arguments of a copy of a method-generic template.
    method_type_args: tuple[Type, ...] = ()


@dataclass
class ExtensionTable:
    """Extension methods by target type, then by name: one record per declaring unit.

    Two units may each declare one method name on one type
    (`docs/design/extension-visibility.md` C5). Each unit calls its own, so the table
    keeps both, and method resolution chooses through `visibility.extension_reach`.
    """
    by_type: Dict[Type, Dict[str, List[ExtensionMethod]]] = field(default_factory=dict)
    # The copies of the method-generic templates, by (target, name, method arguments, unit).
    # A copy is no answer of (type, name), so only a reader by symbol reads it.
    method_generic_copies: Dict[tuple, ExtensionMethod] = field(default_factory=dict)
    # The index of `by_symbol`, and the count of writes it was made at (#1535).
    _writes: int = field(default=0, init=False, repr=False, compare=False)
    _symbol_index: Optional[Tuple[int, Dict[Tuple[str, str], ExtensionMethod]]] = field(
        default=None, init=False, repr=False, compare=False)

    def add_method_generic_copy(self, method: ExtensionMethod) -> None:
        """File the signature of the copy of a method-generic template."""
        key = (method.target_type, method.name, method.method_type_args, method.unit_name)
        if self.method_generic_copies.setdefault(key, method) is method:
            self._writes += 1

    def by_symbol(self, method_name: str, symbol: str) -> Optional[ExtensionMethod]:
        """The signature of `method_name` whose symbol is `symbol`. When two records have one
        symbol, the first wins: by target type in filing order, then each list in filing
        order, then the method-generic copies. The index is made again after a write."""
        if self._symbol_index is None or self._symbol_index[0] != self._writes:
            index: Dict[Tuple[str, str], ExtensionMethod] = {}
            records = [record for by_name in self.by_type.values()
                       for named in by_name.values() for record in named]
            for record in records + list(self.method_generic_copies.values()):
                index.setdefault((record.name, method_symbol(
                    record.target_type, record.name, record.unit_name,
                    record.method_type_args)), record)
            self._symbol_index = (self._writes, index)
        return self._symbol_index[1].get((method_name, symbol))

    def add_method(self, method: ExtensionMethod) -> None:
        """File a method. A second record from the same unit replaces the first.

        A call-site copy is filed again by each call that names it, and the collect pass
        refuses a real duplicate of one unit (C1) before it files one.
        """
        if method.target_type is None:
            return
        records = self.by_type.setdefault(method.target_type, {}).setdefault(
            method.name, [])
        for index, record in enumerate(records):
            if record.unit_name == method.unit_name:
                if record is not method:
                    records[index] = method
                    self._writes += 1
                return
        records.append(method)
        self._writes += 1

    def declarations(self, target_type: Type, method_name: str) -> List[ExtensionMethod]:
        """Every declaration of one method name on one type, in the order they were filed."""
        return list(self.by_type.get(target_type, {}).get(method_name, ()))

    def get_method(self, target_type: Type, method_name: str) -> Optional[ExtensionMethod]:
        """The first declaration of one method name on one type, or None.

        It answers whether ANY unit declares the method. A call reads
        `resolve_extension_method`, which chooses the one the calling unit may call.
        """
        records = self.by_type.get(target_type, {}).get(method_name)
        return records[0] if records else None

    def first_by_name(self, target_type: Type) -> Dict[str, ExtensionMethod]:
        """The first declaration of each method name on one type."""
        return {name: records[0]
                for name, records in self.by_type.get(target_type, {}).items() if records}

    def records(self) -> Iterator[ExtensionMethod]:
        """Every record of the table."""
        for methods in self.by_type.values():
            for records in methods.values():
                yield from records


@dataclass
class GenericExtensionMethod:
    """A collected generic extension method signature."""
    base_type_name: str              # Generic type name (e.g., "HashMap", "Box")
    type_params: Tuple[str, ...]     # Type parameter names (e.g., ("K", "V")), () if concrete
    name: str                        # Method name (get, insert, etc.)
    # The instantiation a concrete target constrains ("Box<i32>"), "" for a template (#393).
    target_key: str = ""
    loc: Optional[Span] = None
    target_type_span: Optional[Span] = None
    name_span: Optional[Span] = None
    ret_type: Optional[Type] = None  # May contain TypeParameter instances
    ret_span: Optional[Span] = None
    params: List[Param] = field(default_factory=list)  # May contain TypeParameter in param types
    body: Optional[Any] = None       # Method body (Block AST node)
    self_mode: Optional[str] = None  # "peek"/"poke" for a `poke self` receiver (#327)
    filename: Optional[str] = None   # The file it was declared in; #473 missed this record
    unit_name: Optional[str] = None  # The unit that declared it
    err_type: Optional[Type] = None  # `| E`: instances return Result@(ret, E) (ruling 1)
    err_span: Optional[Span] = None
    # Method-level type parameters (`name@(U)`): SEPARATE from the receiver-derived
    # `type_params`, whose strict zip stays untouched. Solved at the call site.
    method_type_params: Tuple[BoundedTypeParam, ...] = ()
    is_static: bool = False          # no receiver, called on the type name (#542)
    is_public: bool = False          # the `public` marker; the declaring unit is `unit_name`
    # The declaration as written. A copy is this node with its types substituted, so a
    # field the record does not spell is not lost (#803).
    decl: Optional[ExtendDef] = None
    # The bound the target puts on each receiver parameter (`extend List@(T: Clone)`,
    # #1070), index-aligned with `type_params`. () for a concrete target.
    target_bounds: Tuple[BoundedTypeParam, ...] = ()
    # A `peek T` return (#1229), as on `ExtensionMethod`.
    borrowed_return: Optional['BorrowedReturn'] = None

    @property
    def method_type_param_names(self) -> Tuple[str, ...]:
        return tuple(tp.name for tp in self.method_type_params)


# The key of one template under its base: the method name, the target key, and the
# declaring unit.
TemplateKey = Tuple[str, str, Optional[str]]


@dataclass
class GenericExtensionTable(RefusalRecord):
    """Generic extension methods by base type name, then by (method, target key, unit).

    The target key is what makes `extend Box@(i32)` and `extend Box@(string)` two methods
    rather than one template declared twice (#393). Keying on the method name alone had
    nowhere to put the arguments, so the second declaration was a duplicate function and the
    message elided the target as `Box@(...)`. The unit is what lets two units each declare
    a private template of one name (`docs/design/extension-visibility.md` C5).
    """
    by_type: Dict[str, Dict[TemplateKey, GenericExtensionMethod]] = field(default_factory=dict)

    # The record of each written declaration, by the identity of its node (#1070): the
    # template check starts from the `ExtendDef` it walks.
    _by_decl: Dict[int, GenericExtensionMethod] = field(default_factory=dict, repr=False)

    def add_method(self, method: GenericExtensionMethod) -> None:
        """Add a generic extension method to the table."""
        methods = self.by_type.setdefault(method.base_type_name, {})
        methods[(method.name, method.target_key, method.unit_name)] = method
        if method.decl is not None:
            self._by_decl[id(method.decl)] = method

    def record_of(self, decl: ExtendDef) -> Optional[GenericExtensionMethod]:
        """The record the collect pass filed for this written declaration, if it filed one."""
        record = self._by_decl.get(id(decl))
        return record if record is not None and record.decl is decl else None

    def declarations(self, base_type_name: str, method_name: str) -> List[GenericExtensionMethod]:
        """Every declaration of one method name on one base type, of every unit."""
        return [
            method for (name, _key, _unit), method
            in self.by_type.get(base_type_name, {}).items()
            if name == method_name
        ]

    def applicable(self, base_type_name: str, method_name: str,
                   instantiation: str) -> List[GenericExtensionMethod]:
        """The declarations that apply to one instantiation of the base type.

        A concrete target applies to its own instantiation; a template applies to all.
        In one unit the two cannot coexist for one method name -- that overlap is
        CE0101 -- so each unit gives at most one. Two units can each give one (C5).
        """
        return [method for method in self.declarations(base_type_name, method_name)
                if method.target_key in ("", instantiation)]

    def find_applicable(self, base_type_name: str, method_name: str,
                        instantiation: str) -> Optional[GenericExtensionMethod]:
        """The first declaration that applies to one instantiation, or None.

        It answers whether ANY unit declares one. A call chooses among `applicable`
        through the visibility of the calling unit.
        """
        found = self.applicable(base_type_name, method_name, instantiation)
        return found[0] if found else None



@dataclass
class _ExtensionHeader:
    """What one `extend` declaration says, read once (#693).

    The three per-target collectors used to take twelve parameters each and to read
    the same fifteen fields off the node again. `target_type` is the one field that
    moves: the array arm answers the element-resolved target, and the concrete arm
    files under it.
    """

    ext: ExtendDef
    name: str
    params: List[Param]
    target_type: Optional[Type]
    ret_ty: Optional[Type]
    err_ty: Optional[Type]
    body: Optional[Block]
    name_span: Optional[Span]
    target_type_span: Optional[Span]
    ret_span: Optional[Span]
    err_span: Optional[Span]
    # Method-level type parameters (`name@(U)`, ruling on identity). Their names join
    # the receiver-derived ones in the deep signature conversion; a name that repeats a
    # receiver parameter is CE2064, refused where the receiver's own names are known.
    method_type_params: Tuple[BoundedTypeParam, ...]
    is_static: bool

    @property
    def method_type_param_names(self) -> Tuple[str, ...]:
        return tuple(tp.name for tp in self.method_type_params)


@dataclass
class _UnsettledTarget:
    """A concrete `Iterator@(...)` extension that waits for its settled key, and the
    unit that declares it."""

    header: _ExtensionHeader
    unit_file: Optional[str]
    unit_name: Optional[str]

    # What `extensions_collide` and a CE0101 note read of a declaration.
    @property
    def is_public(self) -> bool:
        return self.header.ext.is_public

    @property
    def name_span(self) -> Optional[Span]:
        return self.header.name_span

    @property
    def filename(self) -> Optional[str]:
        return self.unit_file


def _read_extension_header(ext: ExtendDef) -> Optional[_ExtensionHeader]:
    """Read one `extend` declaration. None when it names no method to collect."""
    if not isinstance(ext.name, str):
        return None

    name_span = ext.name_span or ext.loc
    return _ExtensionHeader(
        ext=ext,
        name=ext.name,
        params=[param_from_node(p, idx)
                for idx, p in enumerate(ext.params or [])],
        target_type=ext.target_type,
        ret_ty=ext.ret,
        err_ty=ext.err_type,
        body=ext.body,
        name_span=name_span,
        target_type_span=ext.target_type_span,
        ret_span=ext.ret_span or name_span,
        err_span=ext.err_span,
        method_type_params=tuple(ext.type_params or ()),
        is_static=ext.is_static,
    )


class FunctionCollector:
    """Collector for function and extension method definitions."""

    def __init__(
        self,
        reporter: Reporter,
        funcs: FunctionTable,
        generic_funcs: GenericFunctionTable,
        extensions: ExtensionTable,
        generic_extensions: GenericExtensionTable,
        structs: 'StructTable',
        enums: 'EnumTable',
        generic_structs: 'GenericStructTable',
        generic_enums: 'GenericEnumTable',
        is_declared_type: Callable[[str], bool],
        conversions: Optional['ConversionTable'] = None,
        *,
        perks: 'PerkTable',
    ) -> None:
        """Initialize function collector."""
        self.r = reporter
        # The perks, for the superperks an opaque type parameter promises (PC15).
        self.perks = perks
        self.current_unit_file: Optional[str] = None  # File of the unit being collected
        self.current_unit_name: Optional[str] = None
        self.refused = RefusedDeclarations()
        # Unit names that came from a source library. A consumer definition that
        # collides with one of theirs SHADOWS it silently (docs/design/libraries.md
        # section 7).
        self.library_units: Set[str] = set()
        self.stdlib_reach = StdlibReach()
        # The bodies that name a type pack as one type (CE0147, #1167) or hold a
        # misplaced `expand` (#1070): no copy of one can be cut, so the analysis stops
        # after the collect pass.
        self.refused_pack_bodies: List[str] = []
        # Who declared what, across the whole program: the one reader for the question
        # "did a library take this name already?" A struct table carries a file and not
        # a unit, so every collector that refuses a redeclaration asks this table.
        self.visibility: Optional[VisibilityTable] = None
        self.funcs = funcs
        self.generic_funcs = generic_funcs
        self.extensions = extensions
        self.generic_extensions = generic_extensions
        self.structs = structs
        self.enums = enums
        self.generic_structs = generic_structs
        self.generic_enums = generic_enums
        self.is_declared_type = is_declared_type
        # The conversions (`extend A as B:`), which the extension table does not hold.
        self.conversions = conversions if conversions is not None else ConversionTable()
        # What the current unit may do with `dont_panic`, and the declarations whose
        # marker is a use of the flag (D13). With no gate, nothing judges the marker.
        self.marker_gate: Optional[MarkerGate] = None
        self.marked: List[str] = []
        self.unsettled_iterator_targets: List[_UnsettledTarget] = []

    def collect_functions(self, root: Program) -> None:
        """Collect all function definitions from program AST."""
        funcs = root.functions
        if isinstance(funcs, list):
            for fn in funcs:
                if isinstance(fn, FuncDef) and self.refused.admits(fn):
                    self._collect_function_def(fn)

    def collect_extensions(self, root: Program) -> None:
        """Collect all extension method definitions from program AST."""
        generic_extensions = root.generic_extensions
        if isinstance(generic_extensions, list):
            for ext in list(generic_extensions):
                if isinstance(ext, ExtendDef):
                    self._collect_extension_def(ext)

        extensions = root.extensions
        if isinstance(extensions, list):
            refused = []
            for ext in extensions:
                if isinstance(ext, ExtendDef) and ext.is_conversion:
                    if collect_conversion(self, ext) is Filed.REFUSED:
                        refused.append(ext)
                elif isinstance(ext, ExtendDef):
                    self._collect_extension_def(ext)
            # A refused conversion has its diagnostic, and no later pass checks or
            # emits its body: one of its two types may be no type it can have.
            if refused:
                refused_ids = {id(e) for e in refused}
                root.extensions[:] = [e for e in extensions if id(e) not in refused_ids]

            # Re-file what classification found to be no concrete extension after all.
            # The AST builder cannot tell `extend T[]` from `extend Crate[]` -- the
            # element is a bare name either way -- so both land in `extensions` and the
            # template (or a CE2101-rejected target) moves over here, out of the walks
            # that assume a concrete `self`. An `Iterator@(T)` target is the same case.
            moved = [e for e in extensions
                     if isinstance(e, ExtendDef)
                     and (e.type_params
                          or isinstance(e.target_type, FunctionType)
                          or (isinstance(e.target_type, (DynamicArrayType, IteratorType))
                              and (e.target_shape is None or e.target_shape.param_names)))]
            if moved:
                moved_ids = {id(e) for e in moved}
                root.extensions[:] = [e for e in extensions if id(e) not in moved_ids]
                root.generic_extensions.extend(moved)

    def _redeclaration(self, name: str, name_span: Optional[Span],
                       prev: 'FuncSig | GenericFuncDef',
                       *, may_coexist: bool) -> Redeclaration:
        """A name already taken. What that means for the declaration taking it again.

        Three answers, and who owns the previous declaration decides which. A library's
        PUBLIC name may be replaced -- symbol priority puts the program's own
        declaration first, and `tests/libs/shadowed_export/test_warn_lib_override.sushi` is that
        contract -- so this warns with CW3002 and the caller completes the replacement.
        Any other unit's declaration COEXISTS, a library's own private one included:
        each takes its own `<unit>$<name>` symbol and each unit's scope reads its own
        (`docs/design/unit-namespaces.md` sections 9 and 6). The same name twice inside
        ONE unit is the duplicate CE0101 still answers.

        CE3011 was the fourth answer and it keeps the TYPE arms alone, because a type is
        one name for the whole program until `docs/design/type-identity.md`'s phase 2.

        A GENERIC coexists exactly as a concrete function does: `GenericFunctionTable`
        carries the same two views since #495, so each unit's call resolves against its
        own declaration through the one ladder. Within ONE unit a generic beside a
        generic, or beside a concrete, of the same name stays CE0101 -- the same rule
        concrete functions follow.
        """
        clash = library_clash_origin(
            self.visibility, "function", name,
            current_unit=self.current_unit_name, library_units=self.library_units)
        if (clash is not None and clash.is_public
                and not self.stdlib_reach.hides(clash.unit_name, self.current_unit_name)):
            self._warn_shadowed_export(name, name_span, clash)
            return Redeclaration.REPLACE
        prev_unit = prev.unit_name
        if may_coexist and prev_unit is not None and prev_unit != self.current_unit_name:
            return Redeclaration.COEXIST
        diag = er.emit_with(self.r, ERR.CE0101, name_span,
                            filename=self.current_unit_file, name=name)
        if prev.name_span is not None:
            diag.note_at("first defined here", prev.name_span, prev.filename)
        diag.emit()
        return Redeclaration.REFUSED

    def _warn_shadowed_export(self, name: str, name_span: Optional[Span],
                              clash) -> None:
        """CW3002: the consumer takes a name the library exports (decision 10).

        Legal, and rarely intended. The reader of the call site cannot see which of the
        two declarations answers it, so the compiler says which one does.
        """
        warn_shadowed_export(self.r, name, name_span, self.current_unit_file,
                             owner=clash.unit_name, export_span=clash.name_span,
                             export_filename=clash.filename)

    @staticmethod
    def _drop(table, name: str) -> None:
        """Forget a registration, so the caller's own can take the name.

        The branch this replaces dropped the previous entry and returned without
        registering anything, so the consumer lost its own declaration as well.

        Only the FLAT view is dropped. A unit does not stop having declared what it
        declared, and `view_for` is how its own body still reads it (#487).
        """
        table.order.remove(name)
        del table.by_name[name]

    def _collect_function_def(self, fn: FuncDef) -> None:
        """Dispatch function collection based on whether it's generic."""
        name = fn.name
        if not isinstance(name, str):
            return
        record_declaration(self.visibility, "function", fn,
                           unit_name=self.current_unit_name,
                           filename=self.current_unit_file)
        check_dont_panic(self, fn)

        # A receiver parameter has no meaning on a plain top-level function (#327):
        # there is no receiver. The builder lifts the marker onto the FuncDef, so this
        # is the one place the plain-function context can say no.
        if fn.self_mode is not None:
            er.emit(self.r, ERR.CE2425, fn.self_mode_span or fn.name_span)
            return

        type_params_raw = fn.type_params
        type_params = extract_type_param_names(type_params_raw)

        if type_params and len(type_params) > 0:
            self._collect_generic_function_def(fn, type_params_raw)
        else:
            self._collect_concrete_function_def(fn)

    def _collect_concrete_function_def(self, fn: FuncDef) -> None:
        """Collect concrete (non-generic) function definition."""
        name = fn.name
        if not isinstance(name, str):
            return

        name_span: Optional[Span] = fn.name_span or fn.loc
        ret_ty: Optional[Type] = fn.ret
        ret_span: Optional[Span] = fn.ret_span or name_span
        is_public: bool = fn.is_public

        if ret_ty is None:
            er.emit(self.r, ERR.CE0103, name_span, name=name)

        # Returning a borrow lets a function hand out a view of its own frame (CE2417,
        # #314). Checked on the DECLARED return type, before `resolve_return_type_to_result`
        # wraps it: after the wrap the reference sits inside an interned `Result<T, E>`,
        # which is built structurally and never passes the enum-payload check.
        reject_reference_in(self.r, ret_ty, ret_span, ERR.CE2417)

        self._reject_channel_faults(fn, ret_ty, ret_span)

        params: List[Param] = []
        param_names: Set[str] = set()
        for idx, p in enumerate(fn.params or []):
            param = param_from_node(p, idx)

            if param.name in param_names:
                er.emit(self.r, ERR.CE0102, param.name_span, name=param.name)
            else:
                param_names.add(param.name)

            params.append(param)

        # Validate native variadic parameter placement / element type (CE0114).
        validate_variadic_params(self.r, params)

        # Validate v2 type-pack parameter placement / count / consistency
        # (CE0117/CE0118). A concrete (non-generic) function has no type-pack
        # type-params, so this fires only if a pack value-param leaked in here
        # without a matching type-pack type-param (malformed -> CE0117).
        validate_type_pack_params(self.r, fn.type_params, params, name_span)
        if reject_misplaced_expands(self.r, fn.body, frozenset(), name_span):
            self.refused_pack_bodies.append(name)

        if name in self.funcs.by_name:
            verdict = self._redeclaration(name, name_span, self.funcs.by_name[name],
                                          may_coexist=True)
            if verdict is Redeclaration.REFUSED:
                return
            if verdict is Redeclaration.REPLACE:
                self._drop(self.funcs, name)

        if name in self.generic_funcs.by_name:
            verdict = self._redeclaration(name, name_span,
                                          self.generic_funcs.by_name[name],
                                          may_coexist=True)
            if verdict is Redeclaration.REFUSED:
                return
            if verdict is Redeclaration.REPLACE:
                self._drop(self.generic_funcs, name)

        sig = FuncSig(
            name=name,
            filename=self.current_unit_file,
            name_span=name_span,
            ret_type=ret_ty,
            ret_span=ret_span,
            params=params,
            is_public=is_public,
            unit_name=self.current_unit_name,
            err_type=fn.err_type,
            borrowed_return=fn.borrowed_return,
        )

        self.funcs.declare(name, sig)

    def _collect_generic_function_def(
        self,
        fn: FuncDef,
        type_params_raw: List,
    ) -> None:
        """Collect generic function definition."""
        name = fn.name
        name_span = fn.name_span or fn.loc

        if name in self.generic_funcs.by_name:
            verdict = self._redeclaration(name, name_span,
                                          self.generic_funcs.by_name[name],
                                          may_coexist=True)
            if verdict is Redeclaration.REFUSED:
                return
            if verdict is Redeclaration.REPLACE:
                self._drop(self.generic_funcs, name)

        if name in self.funcs.by_name:
            verdict = self._redeclaration(name, name_span, self.funcs.by_name[name],
                                          may_coexist=True)
            if verdict is Redeclaration.REFUSED:
                return
            if verdict is Redeclaration.REPLACE:
                self._drop(self.funcs, name)

        type_param_instances = tuple(type_params_raw)

        params = []
        param_names = set()
        for idx, p in enumerate(fn.params or []):
            param = param_from_node(p, idx)

            if param.name in param_names:
                er.emit(self.r, ERR.CE0102, param.name_span, name=param.name)
            else:
                param_names.add(param.name)

            params.append(param)

        # Generic variadics are out of scope for v1: reject a variadic parameter
        # in a generic function (also covers misplacement) with CE0114.
        if any(p.is_variadic for p in params):
            vparam = next(p for p in params if p.is_variadic)
            er.emit(self.r, ERR.CE0114, vparam.name_span,
                    message="variadic '...T' parameters are not supported in generic functions")

        # Validate v2 type-pack parameter placement / count / consistency
        # (CE0117/CE0118). Well-formed pack functions reach this path (they carry
        # a type-pack type-param). Keys on `is_pack`, disjoint from the CE0114
        # blanket above (which keys on `is_variadic`).
        validate_type_pack_params(self.r, type_params_raw, params, name_span)
        pack_type_refused = reject_pack_type_outside_its_parameter(
            self.r, fn, type_params_raw, name_span)
        pack_values = {p.name for p in params if p.is_pack}
        expand_refused = reject_misplaced_expands(self.r, fn.body, pack_values, name_span)
        if pack_type_refused or expand_refused:
            self.refused_pack_bodies.append(name)

        ret_ty = fn.ret
        ret_span = fn.ret_span or name_span

        if ret_ty is None:
            er.emit(self.r, ERR.CE0103, name_span, name=name)

        reject_reference_in(self.r, ret_ty, ret_span, ERR.CE2417)

        self._reject_channel_faults(fn, ret_ty, ret_span)

        body = fn.body
        if body is None:
            return

        # The record's signature is written in the opaque parameters (#1070), AFTER the
        # refusals above, which read the types as written. The AST keeps its own.
        opaque = opaque_type_params(type_param_instances, self.current_unit_name, name,
                                    perks=self.perks)
        params = [replace(param, ty=deep_type_params(param.ty, opaque)) for param in params]

        generic_func = GenericFuncDef(
            name=name,
            type_params=type_param_instances,
            params=params,
            ret=deep_type_params(ret_ty, opaque),
            body=body,
            is_public=fn.is_public,
            loc=fn.loc,
            name_span=name_span,
            ret_span=ret_span,
            err_type=deep_type_params(fn.err_type, opaque),
            err_span=fn.err_span,
            unit_name=self.current_unit_name,
            filename=self.current_unit_file,
            opaque=opaque,
            dont_panic=fn.dont_panic,
            borrowed_return=fn.borrowed_return,
        )

        self.generic_funcs.declare(name, generic_func)

    def _reject_channel_faults(self, fn: FuncDef, ret_ty: Optional[Type],
                               ret_span: Optional[Span]) -> None:
        """The two channel refusals of a function header, concrete or generic.

        Both spellings at once (`Result@(T, E1) | E2`) is CE2085: it reads as a nested
        Result. A `??` in a BARE body has no channel to propagate into (CE0131), the rule
        an extension and a perk method already have (docs/design/error-channel.md).
        """
        from sushi_lang.semantics.channel import has_channel
        if is_explicit_result_type(ret_ty) and fn.err_type is not None:
            from sushi_lang.semantics.generics.type_display import display_type
            er.emit(self.r, ERR.CE2085, ret_span, err_type=display_type(fn.err_type))
        if not has_channel(fn) and fn.body is not None:
            reject_try_in_body(self.r, fn.body, f"function '{fn.name}'")

    def _collect_extension_def(self, ext: ExtendDef) -> None:
        """Collect one `extend` declaration: read it, refuse it, then file it.

        The three steps stay apart (#693). The header reads what the declaration says,
        once; the refusals that hold whatever the target is come next, in source order;
        and one collector per target KIND -- array, generic, concrete -- files the rest.
        """
        header = _read_extension_header(ext)
        if header is None:
            return

        if ext.target_type is not None:
            record_declaration(
                self.visibility, EXTENSION_METHOD, ext,
                unit_name=self.current_unit_name, filename=self.current_unit_file,
                name=extension_method_name(display_type(ext.target_type), ext.name))
        check_dont_panic(self, ext)
        self._reject_signature_faults(header)
        if reject_misplaced_expands(self.r, header.body, frozenset(), header.name_span):
            self.refused_pack_bodies.append(header.name)
        if header.is_static and self._reject_static_faults(header):
            return

        # A `??` has no error channel in a BARE extension body (CE0131, #398).
        from sushi_lang.semantics.channel import has_channel
        if not has_channel(ext):
            reject_try_in_body(self.r, header.body, "an extension method")

        self._collect_for_target(header)

    def _reject_signature_faults(self, h: '_ExtensionHeader') -> None:
        """Every refusal the signature carries, whatever the target kind is."""
        if h.ret_ty is None:
            er.emit(self.r, ERR.CE0103, h.name_span,
                    name=f"extension method '{h.name}'")

        reject_reference_in(self.r, h.ret_ty, h.ret_span, ERR.CE2417)

        # A reference TARGET falls through every target filter below, so the method is
        # collected and then unreachable: every call reports "no such method" and the
        # body is dead code (CE2420, #319).
        reject_reference_in(self.r, h.target_type,
                            h.target_type_span or h.name_span, ERR.CE2420)

        seen: Set[str] = set()
        for param in h.params:
            if param.name == "self" or param.name in seen:
                er.emit(self.r, ERR.CE0102, param.name_span, name=param.name)
            else:
                seen.add(param.name)

        # A type pack and a variadic parameter are not allowed in a method (CE0115). The
        # type pack is the first fault, so its value pack adds no second diagnostic. No
        # copy of the method can be cut, so the analysis stops after the collect pass.
        kind = "a static method" if h.is_static else "an extension method"
        if reject_type_pack_param(self.r, h.method_type_params, h.name_span, kind):
            self.refused_pack_bodies.append(h.name)
        else:
            reject_variadic_param(self.r, h.params, None, "an extension method")

    def _reject_static_faults(self, h: '_ExtensionHeader') -> bool:
        """The refusals a `static` marker brings; True when the declaration is dropped.

        A static has no receiver, so neither position may name one (CE0134, #542): a
        receiver MODE in the signature, or a `self` in the body. One fault, one code,
        and the caret sits on whichever was written.
        """
        if h.ext.self_mode is not None:
            er.emit_with(self.r, ERR.CE0134,
                         h.ext.self_mode_span or h.name_span, name=h.name) \
                .help("a static is called on the type name; drop the receiver, "
                      "or drop the `static` marker to get an instance method") \
                .emit()
        reject_self_in_body(self.r, h.body, h.name)

        if self._reject_variant_collision(h.target_type, h.name, h.name_span):
            return True

        # An array type has no spelling in an expression position, and `Iterator.name()`
        # reaches only the built-in statics of the iterator, so a static on either could
        # never be called (CE2104). An unreachable declaration is a diagnostic, exactly
        # as CE2097 rules for a colliding built-in.
        if isinstance(h.target_type, (ArrayType, DynamicArrayType, IteratorType)):
            held = "iterator" if isinstance(h.target_type, IteratorType) else "array"
            er.emit_with(self.r, ERR.CE2104,
                         h.target_type_span or h.name_span) \
                .help(f"write a free function, or a static on a struct that holds "
                      f"the {held}").emit()
            return True

        return False

    def _collect_for_target(self, h: '_ExtensionHeader') -> None:
        """File the declaration with the collector its target KIND names."""
        if isinstance(h.target_type, (DynamicArrayType, IteratorType)):
            concrete = self._collect_element_extension(h, h.target_type)
            if concrete is None:
                return              # filed as a template, or refused
            h.target_type = concrete
            if isinstance(concrete, IteratorType):
                self.unsettled_iterator_targets.append(_UnsettledTarget(
                    h, self.current_unit_file, self.current_unit_name))
                return

        # A tuple type is not an extension target (ruling 5 of tuples): the rule of a
        # function type, refused at the target, and its calls add nothing.
        if is_tuple_type(h.target_type):
            er.emit(self.r, ERR.CE2110, h.target_type_span or h.name_span,
                    kind="tuple type", target=display_type(h.target_type))
            self.generic_extensions.refuse(display_type(h.target_type), h.name)
            return

        if isinstance(h.target_type, GenericTypeRef):
            self._collect_generic_extension(h, h.target_type)
        else:
            self._collect_concrete_extension(h)

    def file_iterator_extensions(self, settle: Callable[[Type], Type]) -> None:
        """File each concrete `Iterator@(...)` extension under its settled type.

        The key of such a target is the iterator type it names: its item interned and
        resolved, and its item mode in the one form of `settle`, so `Iterator@(peek i32)`
        is `Iterator@(i32)` (docs/design/iteration.md, rulings 9 and 13). A generic
        instance and a tuple in the item exist after `monomorphize`, and the owner of an
        item after `collect`, so the analyzer calls this after `derive`.
        """
        pending, self.unsettled_iterator_targets = self.unsettled_iterator_targets, []
        previous_origin = self.r.origin
        try:
            for target in pending:
                h = target.header
                if h.target_type is None:
                    continue
                h.target_type = h.ext.target_type = settle(h.target_type)
                self.current_unit_file = target.unit_file
                self.current_unit_name = target.unit_name
                self.r.origin = (Origin(filename=target.unit_file)
                                 if target.unit_file is not None else previous_origin)
                self._collect_concrete_extension(h)
        finally:
            self.r.origin = previous_origin

    def _collect_generic_extension(self, h: '_ExtensionHeader',
                                   target_type: GenericTypeRef) -> None:
        """A `@(...)` target: a template, or the one instantiation it constrains.

        A concrete argument is a CONSTRAINT, a bare name is a type PARAMETER, and a mix
        of the two is partial specialization, which Sushi does not have (#393). The
        collect pass is the pass that can tell them apart, because the struct and enum
        tables say which names are declared types -- so the answer is decided here and
        carried.
        """
        span = h.target_type_span or h.name_span
        if (reject_undeclared_target_names(self.r, target_type, h.ext.target_params,
                                           self.is_declared_type, span)
                or reject_bound_on_type(self.r, target_type, h.ext.target_params,
                                        self.is_declared_type, span)):
            self.generic_extensions.refuse(target_type.base_name, h.name)
            return
        shape = classify_extension_target(target_type, self.is_declared_type,
                                          h.ext.target_params)
        h.ext.target_shape = shape
        if self._reject_generic_header(h, target_type, shape):
            self.generic_extensions.refuse(target_type.base_name, h.name)
            return

        method = self._generic_method(
            h, base_type_name=target_type.base_name,
            type_params=shape.param_names, target_key=shape.target_key,
            type_param_names=(*shape.param_names, *h.method_type_param_names),
            target_bounds=shape.bounds)

        if self._reject_overlapping_target(method, target_type, h.name_span):
            return

        self.generic_extensions.add_method(method)

    def _reject_generic_header(self, h: '_ExtensionHeader', target_type: GenericTypeRef,
                               shape) -> bool:
        """CE2098, CE2001, CE2062 or CE2064 for a `@(...)` header. Answers whether it refused."""
        if reject_mixed_target(self.r, target_type, shape,
                               h.target_type_span or h.name_span, "extension"):
            return True

        if reject_unwritable_target(self.r, shape, self.is_declared_type,
                                    h.target_type_span or h.name_span):
            return True

        shadowed = [m for m in h.method_type_param_names if m in shape.param_names]
        if shadowed:
            er.emit(self.r, ERR.CE2064, h.name_span, name=shadowed[0])
            return True
        return False

    def _collect_element_extension(self, h: '_ExtensionHeader',
                                   target_type: Type) -> Optional[Type]:
        """Classify a target with one element: `T[]` (ruling 3) or `Iterator@(T)`.

        A template, a concrete target, or for an array CE2101. Answers the
        element-resolved concrete target type, or None when the declaration is fully
        handled here -- filed as a template, or refused.
        """
        from sushi_lang.semantics.generics.extension_targets import (
            ARRAY_BASE_KEY, classify_array_extension_target,
            classify_iterator_extension_target, element_base_key, reject_array_target,
            target_element)

        base = element_base_key(target_type)
        if base is None:
            er.raise_internal_error("CE0000", detail=(
                f"'{display_type(target_type)}' is no target with one element"))
        element = target_element(target_type)
        span = h.target_type_span or h.name_span
        if (reject_undeclared_target_names(self.r, target_type, h.ext.target_params,
                                           self.is_declared_type, span)
                or reject_bound_on_type(self.r, target_type, h.ext.target_params,
                                        self.is_declared_type, span)):
            self.generic_extensions.refuse(base, h.name)
            return None
        if base == ARRAY_BASE_KEY:
            shape = classify_array_extension_target(element, self.is_declared_type,
                                                    h.ext.target_params)
            if reject_array_target(self.r, shape, element,
                                   h.target_type_span or h.name_span) or shape is None:
                h.ext.target_shape = shape
                return None
        else:
            shape = classify_iterator_extension_target(target_type, self.is_declared_type,
                                                       h.ext.target_params)
        h.ext.target_shape = shape

        if not shape.param_names:
            resolved = resolve_unknown_type(
                element, self.structs.by_name, self.enums.by_name)
            if resolved is not element:
                target_type = (replace(target_type, element_type=resolved)
                               if isinstance(target_type, IteratorType)
                               else DynamicArrayType(base_type=resolved))
                h.ext.target_type = target_type
            return target_type

        param_name = shape.param_names[0]

        if param_name in h.method_type_param_names:
            er.emit(self.r, ERR.CE2064, h.name_span, name=param_name)
            return None

        for existing in self.generic_extensions.declarations(base, h.name):
            if not self._collides(target_type, existing, h):
                continue
            self._emit_duplicate_extension(
                f"extension method '{h.name}' for {_element_target_kind(base)}",
                h.name_span, existing.unit_name, existing.name_span,
                existing.filename)
            return None

        concrete = self._concrete_element_extension(h, type(target_type))
        if concrete is not None:
            self._emit_overlapping_extension(
                f"extension method '{h.name}' for '{display_type(target_type)}'",
                h.name_span, concrete.name_span, concrete.filename)
            return None

        self.generic_extensions.add_method(self._generic_method(
            h, base_type_name=base, type_params=(param_name,),
            target_key="", type_param_names=(param_name, *h.method_type_param_names),
            target_bounds=shape.bounds))
        return None

    def _collect_concrete_extension(self, h: '_ExtensionHeader') -> None:
        """A target that names ONE type: the extension table keys on the type itself."""
        resolved_type = resolve_unknown_type(
            h.target_type, self.structs.by_name, self.enums.by_name)

        # A function type is not an extension target (#771): refused at the target,
        # and recorded so that a call of the method adds no CE2008.
        if isinstance(resolved_type, FunctionType):
            er.emit(self.r, ERR.CE2110, h.target_type_span or h.name_span,
                    kind="function type", target=display_type(resolved_type))
            self.generic_extensions.refuse(display_type(resolved_type), h.name)
            return

        base = element_base_key(resolved_type)
        if base is not None:
            for template in self.generic_extensions.declarations(base, h.name):
                if not self._collides(resolved_type, template, h):
                    continue
                self._emit_overlapping_extension(
                    f"extension method '{h.name}' for '{display_type(resolved_type)}'",
                    h.name_span, template.name_span, template.filename)
                return

        if h.method_type_params and resolved_type is not None:
            self._collect_method_generic(h, resolved_type)
            return

        if not isinstance(resolved_type, CONCRETE_EXTENSION_TARGETS):
            return

        record = ExtensionMethod(
            target_type=resolved_type,
            name=h.name,
            loc=h.ext.loc,
            target_type_span=h.target_type_span,
            name_span=h.name_span,
            ret_type=h.ret_ty,
            ret_span=h.ret_span,
            params=h.params,
            self_mode=h.ext.self_mode,
            filename=self.current_unit_file,
            unit_name=self.current_unit_name,
            err_type=h.err_ty,
            err_span=h.err_span,
            is_static=h.is_static,
            is_public=h.ext.is_public,
            borrowed_return=h.ext.borrowed_return,
        )
        for existing in self.extensions.declarations(resolved_type, h.name):
            if extensions_collide(self.visibility, resolved_type, existing, record):
                self._emit_duplicate_extension(
                    f"extension method '{h.name}' for '{display_type(resolved_type)}'",
                    h.name_span, existing.unit_name, existing.name_span,
                    existing.filename,
                    home=home_unit_of(self.visibility, resolved_type))
                return
        self.extensions.add_method(record)

    def _collect_method_generic(self, h: '_ExtensionHeader',
                                resolved_type: Type) -> None:
        """A method-generic on a CONCRETE receiver (`extend i32 pick@(U)`).

        The margs dimension makes it a template: it files under the receiver's display
        name in the GenericExtensionTable -- never the ExtensionTable, which keys on
        (type, name) alone and gets no third dimension -- and instantiates at the call
        site, like the array binder does.
        """
        base = display_type(resolved_type)

        for existing in self.generic_extensions.declarations(base, h.name):
            if not self._collides(resolved_type, existing, h):
                continue
            self._emit_duplicate_extension(
                f"extension method '{h.name}' for '{base}'",
                h.name_span, existing.unit_name, existing.name_span,
                existing.filename)
            return

        self.generic_extensions.add_method(self._generic_method(
            h, base_type_name=base, type_params=(), target_key="",
            type_param_names=h.method_type_param_names))
        # The declaration itself must not be walked as a concrete extension: stash the
        # receiver so the drain can rebuild the target, and let collect_extensions
        # re-file the node under generic_extensions.
        h.ext.target_type = resolved_type

    def _generic_method(self, h: '_ExtensionHeader', *, base_type_name: str,
                        type_params: Tuple[str, ...], target_key: str,
                        type_param_names: Tuple[str, ...],
                        target_bounds: Tuple[BoundedTypeParam, ...] = (),
                        ) -> GenericExtensionMethod:
        """The ONE `GenericExtensionMethod` build, for all three template shapes.

        `type_param_names` are the names the signature converts into a `TypeParameter`:
        the receiver's, the method's own, or both.
        """
        params = bare_type_params(type_param_names)

        def convert(ty: Optional[Type]) -> Optional[Type]:
            return deep_type_params(ty, params)

        return GenericExtensionMethod(
            base_type_name=base_type_name,
            type_params=type_params,
            target_key=target_key,
            name=h.name,
            loc=h.ext.loc,
            target_type_span=h.target_type_span,
            name_span=h.name_span,
            ret_type=convert(h.ret_ty),
            ret_span=h.ret_span,
            params=convert_param_types(h.params, convert),
            body=h.body,
            self_mode=h.ext.self_mode,
            filename=self.current_unit_file,
            unit_name=self.current_unit_name,
            err_type=convert(h.err_ty),
            err_span=h.err_span,
            method_type_params=h.method_type_params,
            is_static=h.is_static,
            is_public=h.ext.is_public,
            decl=h.ext,
            target_bounds=target_bounds,
            borrowed_return=h.ext.borrowed_return,
        )

    def _reject_variant_collision(self, target_type: Optional[Type], name: str,
                                  name_span: Optional[Span]) -> bool:
        """CE2103: a static may not spell a variant of the enum it extends (#542, Q1).

        One namespace sits behind a type's dot, and a variant always wins at the call
        site, so a static of that name would be compiled and never called. The base
        name is what is looked up: `extend Shape@(T) static Circle()` is the same
        collision one instantiation down.
        """
        base = _target_base_name(target_type)
        if base is None:
            return False
        enum_ty = self.enums.by_name.get(base) or self.generic_enums.by_name.get(base)
        if enum_ty is None:
            return False
        if not any(v.name == name for v in enum_ty.variants):
            return False
        emit_variant_collision(
            self.r, name, name_span, base,
            self.enums.spans.get(base) or self.generic_enums.spans.get(base),
            self.enums.files.get(base) or self.generic_enums.files.get(base))
        return True

    def _emit_duplicate_extension(self, name_text, name_span: Optional[Span],
                                  other_unit, other_span: Optional[Span],
                                  other_filename, *, home: Optional[str] = None) -> None:
        """CE0101 for a second extension of one method name on one target.

        One unit wrote both: the second is the duplicate, and the note points
        at the first. Two units wrote them: neither author is at fault and a
        consumer can edit neither, so the diagnostic is relational -- it names
        both units and it blames no side (`unit-namespaces.md` section 8).

        `home` is the home unit of the target type. When one of the two is a public
        method of the home unit, it is visible wherever the type is (C2), and the help
        says so.
        """
        diag = er.emit_with(self.r, ERR.CE0101, name_span,
                            filename=self.current_unit_file, name=name_text)
        if (other_unit and self.current_unit_name
                and other_unit != self.current_unit_name):
            if other_span is not None:
                diag.note_at(f"unit '{other_unit}' declares it here",
                             other_span, other_filename)
            if name_span is not None:
                diag.note_at(f"unit '{self.current_unit_name}' declares it here",
                             name_span, self.current_unit_file)
            if home is not None:
                diag.help(f"unit '{home}' declares the type, so its public method is "
                          "visible wherever a value of the type is; rename one of them")
            else:
                diag.help("a method is found on the receiver's type, so no alias "
                          "can choose between the two; rename one of them, or put "
                          "the method behind a perk")
        elif other_span is not None:
            diag.note_at("first defined here", other_span, other_filename)
        diag.emit()

    def _emit_overlapping_extension(self, name_text: str, name_span: Optional[Span],
                                    first_span: Optional[Span],
                                    first_filename: Optional[str]) -> None:
        """CE0101 for a template and a concrete target that both cover one type."""
        diag = er.emit_with(self.r, ERR.CE0101, name_span, name=name_text)
        if first_span is not None:
            diag.note_at("this declaration already covers that target",
                         first_span, first_filename)
        diag.help("Sushi has no specialization: make both targets fully concrete, "
                  "or implement a perk on the concrete target -- a perk "
                  "implementation outranks an extension method by design.")
        diag.emit()

    def _concrete_element_extension(self, h: '_ExtensionHeader',
                                    kind: type) -> Optional[Any]:
        """An extension method of this name on one concrete type of `kind` (a dynamic
        array or an iterator), if any, that the template `h` collides with (`_collides`).

        A method-generic one (`extend i32[] pick@(U)`) is filed under the receiver's
        display name in the generic table, with the receiver kept on its declaration.
        A concrete iterator target waits for its settled key (`file_iterator_extensions`),
        so the template collides with it here, in source order.
        """
        for target in self.extensions.by_type:
            if not isinstance(target, kind):
                continue
            for found in self.extensions.declarations(target, h.name):
                if self._collides(target, found, h):
                    return found
        for pending in self.unsettled_iterator_targets:
            if (pending.header.name == h.name
                    and isinstance(pending.header.target_type, kind)
                    and self._collides(pending.header.target_type, pending, h)):
                return pending
        for methods in self.generic_extensions.by_type.values():
            for (method_name, _key, _unit), method in methods.items():
                if (method_name == h.name and method.decl is not None
                        and not method.type_params
                        and isinstance(method.decl.target_type, kind)
                        and self._collides(method.decl.target_type, method, h)):
                    return method
        return None

    def _collides(self, target: Any, existing: Any, h: '_ExtensionHeader') -> bool:
        """Can the declaration `h` of this unit not stand beside `existing`?

        The one rule of `visibility.extensions_collide`: one unit (C1), or a public
        method of the home unit of the target (C2). Two units can each declare a method
        of one name on one type otherwise (C5).
        """
        return extensions_collide(self.visibility, target, existing,
                                  ExtensionClaim(self.current_unit_name, h.ext.is_public))

    def _reject_overlapping_target(self, method: GenericExtensionMethod,
                                   target_type: GenericTypeRef,
                                   name_span: Optional[Span]) -> bool:
        """Reject a second declaration of one method name that covers the same type (#393).

        Two fully-concrete targets never overlap, so they are two methods. A template and a
        concrete target for one name both claim that instantiation, and Sushi resolves the
        overlap by rejecting it rather than by letting the most specific win: under
        specialization, whether the template's body is dead code would depend on which
        instantiations exist ELSEWHERE in the program, and `docs/design/method-resolution.md`
        rules that an unreachable declaration is a diagnostic.

        The rule is per declaring unit (`visibility.extensions_collide`): a declaration of
        another unit coexists (C5), unless one of the two is a public method of the home
        unit of the base (C2).
        """
        for existing in self.generic_extensions.declarations(method.base_type_name, method.name):
            if not extensions_collide(self.visibility, target_type, existing, method):
                continue
            same_target = existing.target_key == method.target_key
            if not same_target and existing.target_key and method.target_key:
                continue  # two distinct concrete targets: two types, two methods

            if same_target:
                self._emit_duplicate_extension(
                    f"extension method '{method.name}' for '{display_type(target_type)}'",
                    name_span, existing.unit_name, existing.name_span,
                    existing.filename)
                return True
            self._emit_overlapping_extension(
                f"extension method '{method.name}' for '{display_type(target_type)}'",
                name_span, existing.name_span, existing.filename)
            return True

        return False
