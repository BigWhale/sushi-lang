"""The opaque type parameter of a template check: what a type holds, and the note (#1070).

A template body is checked once, where it is written, with each type parameter OPAQUE:
the body knows what the constraints of the parameter promise, and nothing more. A
diagnostic about an operation on such a type points at the parameter and its
constraints, because the fix is a constraint there.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional

from sushi_lang.semantics.generics.types import TypeParameter

if TYPE_CHECKING:
    from sushi_lang.internals.report import DiagnosticBuilder, Span
    from sushi_lang.semantics.passes.collect.perks import PerkTable
    from sushi_lang.semantics.typesys import Type


def opaque_parameters(ty: Optional['Type']) -> List[TypeParameter]:
    """Every opaque type parameter that `ty` holds, in walk order, each one time."""
    from sushi_lang.semantics.type_walk import walk_named_types
    found: List[TypeParameter] = []
    for held in walk_named_types(ty, struct_type_args=True):
        if isinstance(held, TypeParameter) and held.is_opaque and held not in found:
            found.append(held)
    return found


def holds_opaque(ty: Optional['Type']) -> bool:
    """Does `ty` hold an opaque type parameter anywhere?"""
    return bool(opaque_parameters(ty))


def note_opaque(builder: 'DiagnosticBuilder',
                *types: Optional['Type']) -> 'DiagnosticBuilder':
    """A note at the declaration of each opaque parameter that the types hold, one time.

    An element of a pack gets the note of its pack one time, and a note of its own at
    the binder of its `expand`: two elements can have two types (#1070, R6).
    """
    params: List[TypeParameter] = []
    for ty in types:
        params += [p for p in opaque_parameters(ty) if p not in params]
    declared: List['Span'] = []
    for param in params:
        if param.span is not None and param.span not in declared:
            declared.append(param.span)
            if is_perk_receiver(param) and param.owner is not None:
                text = (f"'Self' is the type that implements the perk "
                        f"'{param.owner.name}', declared here")
            elif param.constraints:
                text = (f"'{param.written()}' is declared here with the constraints "
                        f"{' + '.join(param.constraints)}")
            else:
                text = f"'{param.written()}' is declared here with no constraint"
            builder = builder.note_at(text, param.span)
        if param.element is not None and param.binder_span is not None:
            builder = builder.note_at(
                f"'{param.binder}' holds one element of the pack '{param.written()}'; "
                "each element can have a different type", param.binder_span)
    return builder


def is_perk_receiver(param: TypeParameter) -> bool:
    """Is `param` the opaque `Self` of a default body of a perk (#1476)? Its one
    constraint is the perk that owns it, and a bound on it is a superperk of that perk."""
    from sushi_lang.semantics.receiver import RECEIVER_NAME
    return (param.name == RECEIVER_NAME and param.owner is not None
            and tuple(param.constraints) == (param.owner.name,))


def bound_word(param: TypeParameter) -> str:
    """What a help calls a bound on `param`: a constraint, or a superperk of the perk of a
    default body (`Self` has no type-parameter list, #1476)."""
    return "superperk" if is_perk_receiver(param) else "constraint"


def bound_place(param: TypeParameter) -> str:
    """Where a help adds a bound on `param`: `the constraints of 'T'`, or `the superperks
    of 'P'` for the `Self` of a default body of the perk `P` (#1476)."""
    if is_perk_receiver(param) and param.owner is not None:
        return f"the superperks of '{param.owner.name}'"
    return f"the constraints of '{param.written()}'"


def bound_hint(param: TypeParameter, perk: str) -> str:
    """The bound a help asks for, quoted, in the form the declaration writes it (#1070).

    `'@(T: Clone)'` in a declaration's type-parameter list, and
    `'extend@(T: Clone) Box@(T)'` or `'extend@(T: Clone) T[]'` for an extension or a perk
    template (#1442). For the `Self` of a default body, the superperk list of the perk:
    `'perk Twin: Clone:'` (#1476); its form holds the superperks that the perk writes.
    """
    form = param.bound_form or f"@({param.written()}: {{perk}})"
    if is_perk_receiver(param):
        return f"'{form.replace('{perk}', perk)}'"
    bounds = " + ".join((*param.constraints, perk))
    return f"'{form.replace('{perk}', bounds)}'"


def providing_perks(perks: 'PerkTable', method: str, *, static: bool = False) -> List[str]:
    """The perks that declare a method of this name, an instance method or with `static`
    a static method, in declaration order."""
    return [name for name in perks.order
            if any(m.name == method and m.is_static == static
                   for m in perks.by_name[name].methods)]


def explain_unpromised(builder: 'DiagnosticBuilder', perk: str,
                       at_fault: List['Type']) -> 'DiagnosticBuilder':
    """The note and the help of a refusal that a constraint `perk` would lift (#1070).

    `at_fault` is the answer of the predicate that refused: the types it names as the
    cause (`Walk.refused`, the `found` list of `holds_declared_resource`). Only an opaque
    parameter in it that lacks the promise gets the help. A function value that holds a
    parameter is at fault itself, so a constraint on the parameter is not offered.
    """
    held = [t for t in at_fault if isinstance(t, TypeParameter) and t.is_opaque]
    lacking = [p for p in held if not p.promises(perk)]
    if not lacking:
        return builder
    return note_opaque(builder, lacking[0]).help(
        f"add '{perk}' to {bound_place(lacking[0])}: {bound_hint(lacking[0], perk)}")


def explain_no_arithmetic(builder: 'DiagnosticBuilder',
                          ty: Optional['Type']) -> 'DiagnosticBuilder':
    """The note and the help of arithmetic on a type parameter (#1070, R2)."""
    params = opaque_parameters(ty)
    if not params:
        return builder
    return note_opaque(builder, params[0]).help(
        "a type parameter has no arithmetic, and no constraint promises one; write the "
        "function for a numeric type")
