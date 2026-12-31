"""What the `@(...)` arguments of an extension target MEAN (#393).

`extend@(T) Box@(T)` and `extend Box@(Point)` read their argument the same way -- both
parse as an `UnknownType` -- and they mean opposite things. The first names a type
PARAMETER that the `extend@(...)` list declares (#1442) and applies to every instantiation
of `Box`; the second is a CONSTRAINT and applies to `Box<Point>` and to nothing else,
exactly as a perk implementation on the same target already did.

The question is answered ONCE, in the collect pass, and `DeclaredTypeNamer` is the one
predicate that says which bare names are declared (#653): the four type tables through
`statics.names_a_type`, plus the perk table -- a perk is not a type, but a declared name
never binds a fresh parameter, so `extend Box@(Show)` reads as a constraint and `Show`
then fails as a type where every other type position fails it. Two collectors used to
answer from two different sets, so one spelling meant a template on the perk path and
a constraint on the extension path. The answer is carried on the declaration (`ExtendDef.target_shape`) and
on its collected signature (`GenericExtensionMethod`), so the instantiate and monomorphize passes read it
rather than deciding again -- two decisions from two sets of visible types could disagree,
and the disagreement would be silent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence, Set, Tuple

from sushi_lang.semantics.ast import BoundedTypeParam
from sushi_lang.semantics.generics.interned import interned_name
from sushi_lang.semantics.statics import names_a_type
from sushi_lang.semantics.typesys import (
    ArrayType,
    BuiltinType,
    DynamicArrayType,
    EnumType,
    IteratorType,
    StructType,
    Type,
    UnknownType,
)
from sushi_lang.semantics.generics.types import (
    GenericTypeRef, TemplateId, TypeParameter, substitute_type_params)


# A target the concrete extension table can key on. A named type is nominal, so the
# table holds the type object itself -- and a name that resolved to nothing, a
# reference, or a `@(...)` reference is not one of these and belongs to another
# collector. ONE tuple: four readers asked the same question with four copies of it.
# It answers "may an extension name this target" and nothing else (#771). A function
# type is not in it, and the collect pass refuses one (CE2110); which receivers carry a
# BUILT-IN method is the method-family table's question, for every receiver.
CONCRETE_EXTENSION_TARGETS = (
    BuiltinType, ArrayType, DynamicArrayType, StructType, EnumType, IteratorType)


class NameTable(Protocol):
    """What the predicate reads of a symbol table: the names it holds."""

    @property
    def by_name(self) -> Mapping[str, object]: ...


@dataclass(frozen=True)
class DeclaredTypeNamer:
    """Does this bare name in a target's argument position name a TYPE? (#653)

    The tables are read at call time, so a name collected later is seen. Every
    classifier call hands in one of these and nothing else; the gate is
    `tests/unit/test_declared_type_predicate_is_one.py`.
    """

    structs: NameTable
    enums: NameTable
    generic_structs: NameTable
    generic_enums: NameTable
    perks: NameTable

    def __call__(self, name: str) -> bool:
        return (names_a_type(name,
                             structs=self.structs.by_name.keys(),
                             enums=self.enums.by_name.keys(),
                             generic_structs=self.generic_structs.by_name.keys(),
                             generic_enums=self.generic_enums.by_name.keys())
                or name in self.perks.by_name)

    def names_a_whole_type(self, name: str) -> bool:
        """Does the bare name denote a type ON ITS OWN, arguments and all? (#698)

        The question above is "does this name bind a fresh parameter", and every
        declared name answers no to that. It is not the same question: `Cage` is a
        generic and needs its own arguments, and `Show` is a perk and is no type at
        all, so `Box@(Cage)` and `Box@(Show)` name a constraint on an instantiation
        that can never exist.
        """
        return names_a_type(name,
                            structs=self.structs.by_name.keys(),
                            enums=self.enums.by_name.keys())

    def names_a_generic(self, name: str) -> bool:
        """Does the bare name denote a generic type, which a `@(...)` target needs?"""
        return (name in self.generic_structs.by_name
                or name in self.generic_enums.by_name)


@dataclass(frozen=True)
class ExtensionTarget:
    """The classified target of one `extend <Base>@(...)` declaration."""

    base_name: str
    args: Tuple[Type, ...]
    param_names: Tuple[str, ...]   # the arguments that name a type parameter
    target_key: str                # the instantiation it constrains, "" for a template
    # The bound each parameter carries in the target (`extend List@(T: Clone)`, #1070),
    # index-aligned with `param_names`. A parameter with no written bound has an entry
    # with no constraints, so that every parameter has a span for a note.
    bounds: Tuple[BoundedTypeParam, ...] = ()
    # An `Iterator@(peek T)` template: it takes only an iterator that lends its items.
    lends: bool = False

    @property
    def is_concrete(self) -> bool:
        """Every argument is a type, so the target names one instantiation."""
        return self.target_key != ""

    @property
    def is_mixed(self) -> bool:
        """Some arguments are types and some are parameters -- rejected (CE2098)."""
        return bool(self.param_names) and len(self.param_names) != len(self.args)


@dataclass
class RefusalRecord:
    """The `(type key, method name)` pairs whose declaration the collect pass refused.

    The type key is a base name (`Box`, a template) or an instance name (`Box<i32>`, a
    concrete perk implementation, #1492).

    A call of one is not an undefined name: the declaration carries the one diagnostic
    (#808, #860). The extension table and the generic perk-implementation table both
    carry one, and one predicate reads both (`calls/methods.py:declaration_was_refused`).
    """

    refused: Set[Tuple[str, str]] = field(default_factory=set)

    def refuse(self, base_type_name: str, method_name: str) -> None:
        """Record a refused declaration, so that its calls add no diagnostic."""
        self.refused.add((base_type_name, method_name))

    def was_refused(self, base_type_name: str, method_name: str) -> bool:
        """Did the collect pass refuse a declaration of this method on this base?"""
        return (base_type_name, method_name) in self.refused


def reject_mixed_target(reporter, target: GenericTypeRef, shape: ExtensionTarget,
                        span, kind: str) -> bool:
    """CE2098 for a target that mixes concrete arguments with type parameters.

    The extension collector and the perk collector both ask here, so one header reads
    one way; `kind` names which declaration the target belongs to.
    """
    if not shape.is_mixed:
        return False
    from sushi_lang.internals import errors as er
    from sushi_lang.semantics.generics.type_display import display_type
    er.emit_with(reporter, er.ERR.CE2098, span, kind=kind, target=display_type(target)) \
        .help("name every type parameter, or make every argument concrete -- "
              "there is no partial specialization").emit()
    return True


def instantiation_key(base_name: str, type_args: Tuple[Type, ...]) -> str:
    """The interned name of one instantiation, which is what a concrete target matches."""
    return interned_name(base_name, type_args)


def function_instance_key(unit: Optional[str], name: str,
                          type_args: Tuple[Type, ...]) -> tuple:
    """The key of an instance of a generic function, for its site, its parent and its
    refusal. The identity of an instance is its declaring unit, its name and its type
    arguments (#495), so two units' private generics of one name have two keys."""
    return ("fn", unit, instantiation_key(name, tuple(type_args)))


# What the AST builder read at each top-level argument of a target
# (`ExtendDef.target_params`): one declaration, for the builder and the collect pass.
TargetParams = Tuple[Optional[BoundedTypeParam], ...]


def classify_extension_target(
    target: GenericTypeRef,
    is_declared_type: Callable[[str], bool],
    params: TargetParams = (),
) -> ExtensionTarget:
    """Read a target's arguments as constraints, as parameter names, or as a mix.

    `params` is the declared type parameter at each argument (`ExtendDef.target_params`).
    `reject_undeclared_target_names` and `reject_bound_on_type` ran first (#1442), so a
    bare name that names no type is a parameter that `extend@(...)` declares.
    """
    args = tuple(target.type_args)
    bounds = tuple(
        _bound_of(arg, params, index) for index, arg in enumerate(args)
        if _is_bounded(params, index) or not _names_a_type(arg, is_declared_type)
    )
    param_names = tuple(bound.name for bound in bounds)
    concrete = not param_names
    return ExtensionTarget(
        base_name=target.base_name,
        args=args,
        param_names=param_names,
        target_key=instantiation_key(target.base_name, args) if concrete else "",
        bounds=bounds,
    )


def _is_bounded(params: TargetParams, index: int) -> bool:
    param = params[index] if index < len(params) else None
    return param is not None and bool(param.constraints)


def _bound_of(arg: Type, params: TargetParams, index: int) -> BoundedTypeParam:
    """The written entry of one parameter argument, or an entry with no constraints."""
    param = params[index] if index < len(params) else None
    return param if param is not None else BoundedTypeParam(name=str(arg))


def written_target(target: Type, params: TargetParams) -> str:
    """A target as the source writes it: `List@(T)`, `T[]`, `Iterator@(peek T)`.

    A bound stands in the `extend@(...)` list and not in the target (#1442);
    `written_header` gives the list too.
    """
    from sushi_lang.semantics.generics.type_display import display_type
    if not isinstance(target, GenericTypeRef):
        return display_type(target)
    args = [params[i].name if i < len(params) and params[i] is not None
            else display_type(arg) for i, arg in enumerate(target.type_args)]
    base = (f"{target.namespace}.{target.base_name}" if target.namespace
            else target.base_name)
    return f"{base}@({', '.join(args)})"


def extend_header(written: str, declared: Sequence[BoundedTypeParam]) -> str:
    """`extend@(T: Clone) Box@(T)`, or `extend Box@(i32)` with no declared parameter.

    `declared` holds each parameter one time, in written order; its bounds are those the
    source writes. The ONE spelling of a declaration header in a diagnostic (#1442).
    """
    if not declared:
        return f"extend {written}"
    return f"extend@({', '.join(str(param) for param in declared)}) {written}"


def declared_params(params: TargetParams) -> Tuple[BoundedTypeParam, ...]:
    """The declared parameters of a target, each one time, in the order of the target."""
    seen: dict = {}
    for param in params:
        if param is not None and param.name not in seen:
            seen[param.name] = param
    return tuple(seen.values())


def written_header(target: Type, params: TargetParams) -> str:
    """The header of an extension as the source writes it: `extend@(T: Clone) T[]`."""
    return extend_header(written_target(target, params), declared_params(params))


def _top_level_args(target: Type) -> Tuple[Type, ...]:
    """The arguments at the top level of a target, index-aligned with its `TargetParams`:
    the `@(...)` arguments, the element of an array, or the item of an iterator."""
    if isinstance(target, (DynamicArrayType, IteratorType)):
        return (target_element(target),)
    if isinstance(target, GenericTypeRef):
        return tuple(target.type_args)
    return ()


def reject_undeclared_target_names(reporter, target: Type, params: TargetParams,
                                   namer: Callable[[str], bool], span) -> bool:
    """CE2001 for a bare name in a target that is neither a type nor a declared parameter.

    The `extend@(...)` list declares the type parameters of a target (#1442), and the
    AST builder put each one at its argument in `params`. Any other bare name names a
    type, so a name that no table holds is a misspelling, and the declaration is refused
    -- it never becomes a template. The extension collector and the perk collector ask
    here FIRST, through the one predicate `DeclaredTypeNamer`. The classifiers then read
    a bare name that names no type as a declared parameter, and nothing else can be one.
    """
    from sushi_lang.internals import errors as er
    refused = False
    for index, arg in enumerate(_top_level_args(target)):
        declared = params[index] if index < len(params) else None
        if not isinstance(arg, UnknownType) or declared is not None or namer(arg.name):
            continue
        er.emit_with(reporter, er.ERR.CE2001, span, name=arg.name) \
            .help("a bare name in an extension target names a type, or a type parameter "
                  "that the 'extend@(...)' list of the declaration declares").emit()
        refused = True
    return refused


def reject_bound_on_type(reporter, target: Type, params: TargetParams,
                         namer: Callable[[str], bool], span) -> bool:
    """CE2124 for a declared type parameter of a target whose name is a declared type.

    `extend@(Point) Box@(Point)` would give `Point` two meanings in one declaration, with
    a bound (#1070) or without one (#1442): a bare declared name in a target constrains
    it to one instance (`extend Box@(Point)`). The extension collector and the perk
    collector ask here, through the one predicate `DeclaredTypeNamer`. The caller records
    the refusal, so a call adds no CE2008.
    """
    from sushi_lang.internals import errors as er
    refused = False
    for param in params:
        if param is None or not namer(param.name):
            continue
        er.emit_with(reporter, er.ERR.CE2124, param.loc or span,
                     target=written_target(target, params), name=param.name) \
            .help("rename the type parameter so that it names no type, or remove it from "
                  "the 'extend@(...)' list; a concrete target argument already names one "
                  "instance").emit()
        refused = True
    return refused


def reject_unwritable_target(
    reporter,
    shape: ExtensionTarget,
    namer: DeclaredTypeNamer,
    span,
) -> bool:
    """CE2001 for a `@(...)` target that names no type it could apply to (#698).

    Both paths ask here, so one header reads one way. Every argument names a type on
    its own, and the base names the generic they instantiate. A declared name that is
    neither -- a generic without its arguments, a perk -- binds no parameter either, so
    it constrains an instantiation that can never exist.

    The BASE is asked of every target, template and concrete alike (#728): a template
    on a base that names no generic is as dead as a concrete one, because nothing can
    write the target either way. The ARGUMENTS are asked of a concrete target only: an
    argument of a template is a parameter that `extend@(...)` declares, and a bare name
    that is neither a type nor a declared parameter was CE2001 in
    `reject_undeclared_target_names` already (#1442). The COUNT is asked of every target
    too (CE2062, #796).

    What this does NOT ask is whether the instantiation the target names was ever
    written. A target is a CONSTRAINT and not a use: an implementation nothing reaches
    is dead code, exactly as an unused extension is.
    """
    from sushi_lang.internals import errors as er

    if not namer.names_a_generic(shape.base_name):
        er.emit(reporter, er.ERR.CE2001, span, name=shape.base_name)
        return True

    if _reject_target_arity(reporter, shape, namer, span):
        return True

    if not shape.is_concrete:
        return False

    refused = _reject_nested_unknown_names(reporter, shape, namer, span)
    for arg in shape.args:
        if not isinstance(arg, UnknownType) or namer.names_a_whole_type(arg.name):
            continue
        help_line = ("write its type arguments, as in '{0}@(i32)'".format(arg.name)
                     if namer.names_a_generic(arg.name)
                     else f"'{arg.name}' is a perk, and a target argument names a type; "
                          f"to constrain a type parameter, write "
                          f"'extend@(T: {arg.name}) {shape.base_name}@(T)'")
        er.emit_with(reporter, er.ERR.CE2001, span, name=arg.name) \
            .help(help_line).emit()
        refused = True
    return refused


def _reject_nested_unknown_names(reporter, shape: ExtensionTarget,
                                 namer: DeclaredTypeNamer, span) -> bool:
    """CE2001 for a name inside an argument of a concrete target that names no type.

    `extend Box@(Strnig[])` and `extend@(T) Box@(T[])` name an instance that cannot
    exist, and no call ever checks it (#1442). A type parameter is a whole argument of
    the target, so a name inside an argument names a type.
    """
    from sushi_lang.internals import errors as er
    from sushi_lang.semantics.type_walk import walk_named_types
    refused = False
    for arg in shape.args:
        if isinstance(arg, UnknownType):
            continue
        for held in walk_named_types(arg, through_declarations=False):
            if not isinstance(held, UnknownType) or namer(held.name):
                continue
            er.emit_with(reporter, er.ERR.CE2001, span, name=held.name) \
                .help("a type parameter is a whole argument of the target "
                      f"('extend@(T) {shape.base_name}@(T)'); a name inside an argument "
                      "names a type").emit()
            refused = True
    return refused


def _reject_target_arity(reporter, shape: ExtensionTarget, namer: DeclaredTypeNamer,
                         span) -> bool:
    """CE2062 for a target whose `@(...)` list is not the count its base declares (#796).

    A template and a concrete target alike: `extend Box@(T, U)` binds a parameter the
    type does not have, and `extend Box@(i32, i32)` constrains an instantiation that
    cannot exist.
    """
    from sushi_lang.semantics.generics.explicit_type_args import reject_type_arg_arity

    for table in (namer.generic_structs, namer.generic_enums):
        generic = table.by_name.get(shape.base_name)
        if generic is None:
            continue
        return reject_type_arg_arity(
            reporter, shape.base_name, generic, len(shape.args), span,
            declared_at=getattr(table, "spans", {}).get(shape.base_name),
            declared_in=getattr(table, "files", {}).get(shape.base_name))
    return False


# The synthetic base name under which array-target templates live in the
# GenericExtensionTable. A `$` cannot appear in a written type name, so the key
# collides with nothing a program declares.
ARRAY_BASE_KEY = "$array"
# The base key of the `Iterator@(T)` templates, for the same reason.
ITERATOR_BASE_KEY = "$iterator"


def element_base_key(ty: object) -> Optional[str]:
    """The base key of the templates of a target with one element and no declaration: a
    `T[]` and an `Iterator@(T)`. None for every other type.

    A call names the element, so a call cuts the copy of such a template.
    """
    if isinstance(ty, DynamicArrayType):
        return ARRAY_BASE_KEY
    if isinstance(ty, IteratorType):
        return ITERATOR_BASE_KEY
    return None


def target_element(ty: Type) -> Type:
    """The element of a `T[]` or the value type of the item of an `Iterator@(T)`.

    The item mode is not part of it: a template binds `T` to the value type in each
    mode, as the built-in adapters do (docs/design/iteration.md, ruling 11). The mode of
    a template target is `ExtensionTarget.lends`, and `element_template_takes` reads it.
    """
    return ty.element_type if isinstance(ty, IteratorType) else ty.base_type


def element_template_takes(template: Any, receiver: Type,
                           settle: Callable[[Type], Type]) -> bool:
    """Does a `T[]` or `Iterator@(T)` template take this receiver, by the item mode?

    An `Iterator@(peek T)` template takes an iterator that lends its items: the receiver
    is `Iterator@(peek E)` for its own item `E`, in its one form (`settle`), so an item
    that owns nothing is taken in each mode (docs/design/iteration.md, ruling 13). Every
    other template takes every receiver of its base.
    """
    from sushi_lang.semantics.generics.iterators import lent_iterator

    decl = getattr(template, "decl", None)
    shape = getattr(decl, "target_shape", None)
    if shape is None or not shape.lends:
        return True
    return (isinstance(receiver, IteratorType)
            and settle(lent_iterator(receiver.element_type)) == receiver)


def element_receiver(base: str, element: Type) -> Type:
    """The receiver of a template under `base` with `element`: `T[]` or `Iterator@(T)`."""
    if base == ITERATOR_BASE_KEY:
        return IteratorType(element_type=element)
    return DynamicArrayType(base_type=element)


def classify_array_extension_target(
    element: Type,
    is_declared_type: Callable[[str], bool],
    params: TargetParams = (),
) -> Optional[ExtensionTarget]:
    """Read a dynamic-array target's ELEMENT position (ruling 3 of the UFCS epic).

    A name that `extend@(...)` declares binds a type parameter (`extend@(T) T[]` applies
    to every element type, #1442); a declared or built-in name is concrete
    (`extend i32[]`). Anything
    else -- a generic instantiation, an array -- returns None, which the collect pass
    reports as CE2101.
    """
    if isinstance(element, TypeParameter):
        return ExtensionTarget(base_name=ARRAY_BASE_KEY, args=(element,),
                               param_names=(element.name,), target_key="",
                               bounds=(_bound_of(element, params, 0),))
    if isinstance(element, UnknownType):
        if is_declared_type(element.name) and not _is_bounded(params, 0):
            return ExtensionTarget(
                base_name=ARRAY_BASE_KEY, args=(element,), param_names=(),
                target_key=instantiation_key(ARRAY_BASE_KEY, (element,)))
        return ExtensionTarget(base_name=ARRAY_BASE_KEY, args=(element,),
                               param_names=(element.name,), target_key="",
                               bounds=(_bound_of(element, params, 0),))
    if isinstance(element, (BuiltinType, StructType, EnumType)):
        return ExtensionTarget(
            base_name=ARRAY_BASE_KEY, args=(element,), param_names=(),
            target_key=instantiation_key(ARRAY_BASE_KEY, (element,)))
    return None


def classify_iterator_extension_target(
    target: IteratorType,
    is_declared_type: Callable[[str], bool],
    params: TargetParams = (),
) -> ExtensionTarget:
    """Read the item of an `Iterator@(...)` target (docs/design/iteration.md, ruling 13).

    A name that `extend@(...)` declares binds a type parameter (#1442):
    `extend@(T) Iterator@(T)` applies to every iterator, in each item mode, and
    `extend@(T) Iterator@(peek T)` to every iterator that lends its items. Any other item is a type, and the target names that
    one iterator type, its item mode included.
    """
    element = target_element(target)
    if isinstance(element, TypeParameter) or (
            isinstance(element, UnknownType)
            and (_is_bounded(params, 0) or not is_declared_type(element.name))):
        return ExtensionTarget(base_name=ITERATOR_BASE_KEY, args=(element,),
                               param_names=(element.name,), target_key="",
                               bounds=(_bound_of(element, params, 0),),
                               lends=bool(target.peeks))
    return ExtensionTarget(base_name=ITERATOR_BASE_KEY, args=(element,), param_names=(),
                           target_key=instantiation_key(ITERATOR_BASE_KEY, (element,)))


def reject_array_target(reporter, shape: Optional[ExtensionTarget], element: Type,
                        span) -> bool:
    """CE2101 for an array target whose element is neither a bare name nor a plain type.

    The extension collector and the perk collector both ask here, so one header reads
    one way.
    """
    if shape is not None:
        return False
    from sushi_lang.internals import errors as er
    from sushi_lang.semantics.generics.type_display import display_type
    er.emit_with(reporter, er.ERR.CE2101, span, element=display_type(element)) \
        .help("write a declared type parameter ('extend@(T) T[]') or a plain "
              "declared type ('extend i32[]'); 'extend@(T) T[]' also applies to a "
              "nested array, with T the inner array type").emit()
    return True


def _names_a_type(arg: Type, is_declared_type: Callable[[str], bool]) -> bool:
    """Whether one argument names a type rather than a type parameter.

    Only a bare name is ambiguous. `i32`, `List@(i32)` and `i32[]` are already types, and a
    `TypeParameter` has already been read as a parameter somewhere upstream.
    """
    if isinstance(arg, TypeParameter):
        return False
    if isinstance(arg, UnknownType):
        return is_declared_type(arg.name)
    return True


def receiver_bounds(template: Any, generic_structs: Any,
                    generic_enums: Any) -> Tuple[BoundedTypeParam, ...]:
    """The implied bounds and the target bounds of each receiver parameter (R1, #1070).

    `template` is a `GenericExtensionMethod` or a `GenericPerkImpl`. For position `i`:
    first the constraints that the base declares on its parameter `i` (an extension on
    `Box@(T)` inherits what `struct Box@(T: Hashable)` declares, and the notes point at
    that declaration), then the bounds the target adds, in written order, with a perk
    that the base gave already left out. The key rule of `HashMap` is the bound that
    `HashMap` declares on `K`. An array target has no implied bound.

    The template check reads this. A cutter and a call read the TARGET bounds alone: an
    instance that exists satisfies the implied bounds already (#579). An implied bound
    carries the file of the base's declaration, so a note at it names that file.
    """
    from sushi_lang.internals.errors import raise_internal_error
    from sushi_lang.semantics.generics.hashmap import HASHMAP_BASE, KEY_CONTRACT
    base = template.base_type_name
    table = generic_structs if base in generic_structs.by_name else generic_enums
    declared = table.by_name.get(base)
    declared_file = table.files.get(base)
    if len(template.target_bounds) != len(template.type_params):
        raise_internal_error("CE0015", message=(
            f"the template on '{base}' has {len(template.type_params)} parameters and "
            f"{len(template.target_bounds)} target bounds"))
    bounds = []
    for index, (param, written) in enumerate(
            zip(template.type_params, template.target_bounds, strict=True)):
        constraints: list = []
        namespaces: list = []
        spans: list = []
        files: list = []
        implied = declared.type_params[index] if declared is not None else None
        if base == HASHMAP_BASE and index == 0:
            # The key rule has no line of its own: CE4015 gives it a prose note.
            constraints = list(KEY_CONTRACT)
            namespaces = spans = files = [None] * len(KEY_CONTRACT)
        elif isinstance(implied, BoundedTypeParam):
            constraints = list(implied.constraints)
            namespaces = list(implied.constraint_namespaces)
            spans = list(implied.constraint_spans)
            files = [declared_file] * len(constraints)
        namespaces, spans, files = list(namespaces), list(spans), list(files)
        inherited = len(constraints)
        for at, perk in enumerate(written.constraints):
            if perk in constraints:
                continue
            constraints.append(perk)
            namespaces.append(written.constraint_namespaces[at])
            spans.append(written.constraint_span(at))
            files.append(None)
        bounds.append(BoundedTypeParam(
            name=getattr(param, "name", param), constraints=constraints, loc=written.loc,
            constraint_namespaces=namespaces, constraint_spans=spans,
            constraint_files=files, inherited=inherited))
    return tuple(bounds)


def settle_parameter_bounds(tables: Any) -> None:
    """Give each type parameter in the parameter types of an extension template and of a method
    of a perk template its constraints: those of `receiver_bounds`, and those of the method. A
    bound of the base can be in a later unit, so this runs one time, after each unit is
    collected."""
    def settle(template: Any, bounds: Sequence[BoundedTypeParam], params: Sequence[Any]) -> None:
        receiver = receiver_bounds(template, tables.generic_structs, tables.generic_enums)
        stored = {bound.name: TypeParameter.stored(bound) for bound in (*receiver, *bounds)}
        for param in params:
            if param.ty is not None:
                param.ty = substitute_type_params(param.ty, stored)

    for templates in tables.generic_extensions.by_type.values():
        for template in templates.values():
            settle(template, template.method_type_params, template.params)
    for template in tables.generic_perk_impls.held():
        for method in tables.generic_perk_impls.template_methods(template):
            settle(template, (), method.params)


def implied_bound_note(base: str, param: str, perk: str) -> str:
    """The prose note of an inherited bound that no line states (#1070, R1)."""
    from sushi_lang.semantics.generics.hashmap import HASHMAP_BASE
    if base == HASHMAP_BASE:
        return (f"'{perk}' is part of the key rule of 'HashMap@(K, V)', which asks it of "
                f"'{param}'; an extension on 'HashMap' inherits that bound")
    return f"'{base}' declares the bound '{param}: {perk}', and the target inherits it"


def target_bound_forms(base: str, bounds: Sequence[BoundedTypeParam]) -> dict:
    """How the help of a refusal spells a bound on each receiver parameter (#1070).

    In the header form (#1442): `extend@(T: {perk}) Box@(T)`,
    `extend@(A, B: {perk}) Pair@(A, B)`, `extend@(T: {perk}) T[]`. `{perk}` is the place
    of the perk name.
    """
    names = [bound.name for bound in bounds]
    if base == ARRAY_BASE_KEY:
        target = f"{names[0]}[]"
    elif base == ITERATOR_BASE_KEY:
        target = f"Iterator@({names[0]})"
    else:
        target = f"{base}@({', '.join(names)})"
    return {name: "extend@({0}) {1}".format(
                ", ".join(f"{n}: {{perk}}" if n == name else n for n in names), target)
            for name in names}


# Each character a written name cannot hold becomes `$`, which no written name holds, so
# an owner text collides with nothing and stops no owner pattern of a rendered name.
_NOT_AN_OWNER_CHARACTER = re.compile(r"[^A-Za-z0-9_$]")


def owner_text(base_type_name: str) -> str:
    """The base key of a template as a part of its identity: `i32[]` becomes `i32$$`."""
    return _NOT_AN_OWNER_CHARACTER.sub("$", base_type_name)


def extension_template_id(record: Any) -> TemplateId:
    """The identity of an extension template: one per (base, method) in a program."""
    return TemplateId(record.unit_name,
                      template_method_name(record.base_type_name, record.name))


def template_method_name(base_type_name: str, method: str) -> str:
    """The name of a method of a template, by the base of its target: the name of
    `extension_template_id`, for a method of a perk template too."""
    return f"{owner_text(base_type_name)}.{method}"


def perk_template_id(template: Any) -> TemplateId:
    """The identity of a perk template: one per (base, perk) in a program.

    `with` is a reserved word, so no extension identity equals it.
    """
    return TemplateId(template.unit_name,
                      f"{owner_text(template.base_type_name)}.with.{template.impl.perk_name}")


def called_as(template: TemplateId, method: str) -> tuple[Optional[str], str]:
    """The unit and the name that a call has for the body `method` of `template`. A method of
    a perk template has the name of `template_method_name` and no unit, because a type has one
    implementation of it; any other template holds one body, with its own name."""
    base, written, _perk = template.name.rpartition(".with.")
    return (None, f"{base}.{method}") if written else (template.unit, template.name)


def perk_copy_key(target: Type, perk: str, method: str) -> tuple:
    """The key of the copy of one method of a perk for one type, written or default: the
    growth rule reads it (`generics/instance_growth.py`), and the copy carries it as its
    `instance_key`, so a copy that its body names records it as its parent (#1505). A copy
    holds one method (#1524), so its chain is the chain of a function. The key derives
    the name of the type here, so that each site gets the same key."""
    from sushi_lang.semantics.passes.collect.perks import perk_type_name
    return ("perk", perk_type_name(target), perk, method)


def copy_name(key: tuple) -> str:
    """The copy of an `instance_key` as the user spells it: `f@(i32)`, `Box@(i32).tag`."""
    from sushi_lang.semantics.generics.type_display import display_type, display_type_name
    kind, *parts = key
    if kind == "fn":
        _unit, instance = parts
        return display_type_name(instance)
    if kind == "perk":
        target, _perk, method = parts
        return f"{display_type_name(target)}.{method}"
    target, method, type_args, _unit = parts
    given = f"@({', '.join(display_type(arg) for arg in type_args)})" if type_args else ""
    return f"{display_type(target)}.{method}{given}"


def perk_default_name(perk: str, method: str) -> str:
    """The name of a default body of a perk (#1476): `Perk.method`. The template identity,
    the SHIR body and the library manifest all name a default with it."""
    return f"{perk}.{method}"


def perk_default_template_id(unit: Optional[str], perk: str, method: str) -> TemplateId:
    """The identity of a default body of a perk (#1476): one per (perk, method) in a
    program, `Perk.method` in the unit of the perk. A perk is no type, so no extension
    identity equals it."""
    return TemplateId(unit, perk_default_name(perk, method))
