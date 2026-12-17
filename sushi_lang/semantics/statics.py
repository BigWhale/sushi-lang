"""Static methods: a receiver-less method called on a type name (#542).

One namespace sits behind a type's dot (ruling Q1): a name there is a MEMBER of that
type -- a variant, or a static method -- and never both. A local of the same name wins
first, which is #296's rule and not a new one.

This module holds what every pass needs to ASK, so no pass answers it a second way:
which names are type names, and which type a receiver denotes. What a static RESOLVES
to is `passes/types/calls/statics.py`, because that answer needs the method tables.
"""
from __future__ import annotations

from typing import AbstractSet, Optional

from sushi_lang.semantics.integer_width import integer_range
from sushi_lang.semantics.type_predicates import BUILTIN_INTEGER_TYPES
from sushi_lang.semantics.typesys import BuiltinType

# Every primitive a receiver position may name. `~` is excluded: it is the blank type
# and has no methods to hang a static on.
BUILTIN_TYPE_NAMES: frozenset[str] = frozenset(
    ty.value for ty in BuiltinType if ty is not BuiltinType.BLANK)


def names_a_type(name: str, *,
                 structs: AbstractSet[str] = frozenset(),
                 enums: AbstractSet[str] = frozenset(),
                 generic_structs: AbstractSet[str] = frozenset(),
                 generic_enums: AbstractSet[str] = frozenset()) -> bool:
    """Whether `name` denotes a TYPE, of any kind a static may be declared on.

    Local-wins is the CALLER's to apply: this asks about the name alone, and a pass
    that has a scope asks whether a local holds the name before it asks this.
    """
    return (name in BUILTIN_TYPE_NAMES
            or name in structs
            or name in enums
            or name in generic_structs
            or name in generic_enums)


# The BUILT-IN statics (ruling R3). They are static methods under the same rule as a
# user's, and they are named here so the general path can DEFER to them: each is
# emitted by its container's own narrow handler, which no user declaration reaches, so
# refusing one as "no such static" would break every `List.new()` in the stdlib.
#
# One table, not a string test per pass. Converging the HANDLERS is a separate change:
# a container static has no `ExtendDef` to resolve, so there is nothing yet to converge
# onto, and #553's lesson says the narrow paths stay until a test proves otherwise.
#: The bounds statics of each integer type: `i32.min_value()`, `u8.max_value()`. Each call is
#: one constant of the type.
INTEGER_BOUND_STATICS = ("min_value", "max_value")


def integer_bound(ty: BuiltinType, name: str) -> Optional[int]:
    """The value of `ty.name()` for a bound static, None for any other pair."""
    bounds = integer_range(ty)
    if bounds is None or name not in INTEGER_BOUND_STATICS:
        return None
    return bounds[INTEGER_BOUND_STATICS.index(name)]

BUILTIN_STATICS: dict[str, frozenset[str]] = {
    "List": frozenset({"new", "with_capacity"}),
    "HashMap": frozenset({"new"}),
    "Own": frozenset({"alloc"}),
    "Iterator": frozenset({"new"}),
    "f64": frozenset({"from_bits"}),
    "f32": frozenset({"from_bits"}),
    "string": frozenset({"from_bytes"}),
    "char": frozenset({"from_u32"}),
    **{ty.value: frozenset(INTEGER_BOUND_STATICS)
       for ty in sorted(BUILTIN_INTEGER_TYPES, key=str)},
}


#: The method family of each built-in container whose statics the IR stages build, by the
#: type name: the row of `METHOD_TYPE_REGISTRY` that the `BuiltinStatic` callee names.
CONTAINER_STATIC_FAMILIES: dict[str, str] = {"List": "list", "HashMap": "hashmap", "Own": "own"}


def is_builtin_static(type_name: Optional[str], method: str) -> bool:
    """Whether `<type_name>.<method>()` is one of the built-in statics."""
    if type_name is None:
        return False
    return method in BUILTIN_STATICS.get(type_name, frozenset())


def static_owner(target) -> Optional[str]:
    """The name that the built-in statics of `target` are filed under: the name of a
    primitive, or the BASE name of a generic type, so a template target (`List@(T)`) and
    an instance (`List@(i32)`) are judged as one type."""
    if target is None:
        return None
    if isinstance(target, BuiltinType):
        return target.value
    return (getattr(target, "base_name", None) or getattr(target, "generic_base", None)
            or getattr(target, "name", None))


def collides_with_builtin_static(target, method: str) -> bool:
    """Whether a user static `method` on `target` has the name of a built-in static of the
    type (CE2097): the built-in is always chosen first."""
    return is_builtin_static(static_owner(target), method)


def static_template(generic_extensions, base: str, method: str, order=None):
    """The generic-target TEMPLATE that declares `<base>.<method>` as a static, or None.

    A concrete-target static (`extend Box@(i32) static ...`) is not a template: it names
    no type parameter in its signature, so an argument can solve nothing from it and the
    stamp is its only source, as before #573.

    Two units can each declare one (`docs/design/extension-visibility.md` C5). `order`
    sorts them in the order the asking unit reads them (its own first, then the ones
    it may call), and the first one answers.
    """
    templates = [declaration for declaration in generic_extensions.declarations(base, method)
                 if getattr(declaration, "is_static", False) and not declaration.target_key]
    if order is not None:
        templates = order(templates)
    return templates[0] if templates else None


def solve_target_type_args(template, arg_types, stamped_args):
    """A generic static's TARGET type arguments: the arguments first, the position second.

    Every target type parameter a parameter names is unified from the argument in that
    position, exactly as a generic free function solves its own. What is still unsolved
    reads the type arguments of the instance that the position gives (`stamped_args`),
    positionally. Returns `(type_args, unsolved)`: the tuple and `()`
    when every parameter was reached, else `None` and the names neither source reached,
    in declaration order. An argument whose type is not known yet (`None`) solves
    nothing, and a stamp whose arity does not match the template answers nothing.
    """
    from sushi_lang.semantics.generics.pack_inference import solve_leading_type_args
    from sushi_lang.semantics.generics.types import type_param_names

    names = type_param_names(template.type_params)
    solved, _ = solve_leading_type_args(template, arg_types, None, None, partial=True)
    if stamped_args is not None and len(stamped_args) == len(names):
        for name, stamped in zip(names, stamped_args, strict=True):
            solved.setdefault(name, stamped)

    unsolved = tuple(name for name in names if name not in solved)
    if unsolved:
        return None, unsolved
    return tuple(solved[name] for name in names), ()
