"""The borrowed return `peek T` (#1229, docs/design/borrow-model.md S10h).

A named function or method returns a view of a SOURCE. The source set is `self` when the
receiver is a borrow, each borrowed parameter whose type owns a resource, and each
parameter that takes a lent iterator (`nom Iterator@(T)`). The set is
judged where the declaration is WRITTEN, with each type parameter as a type that owns, so
each copy of a template has the same set. The record keeps the written parameters for
that reason: a copy shares the record of its template, and its own parameter types are
substituted.

A type parameter that the return names bare is judged at each call: it is no iterator and
no `Result` of one (CE2447, `answer_parameters` and `reject_iterator_answer`).

Three readers, one answer: the typecheck pass (the declaration faults, and the source
positions that it stamps on a call), the borrow pass (the body check, and the owners that
a call borrows), and the backend (a call whose answer is a view gets no owner).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import (
    TYPE_CHECKING, Any, Callable, Collection, Dict, FrozenSet, Optional, Sequence, Tuple)

from sushi_lang.internals.report import Reporter, Span
from sushi_lang.semantics.typesys import (
    ArrayType, BuiltinType, DynamicArrayType, IteratorType, ReferenceType, Type, UnknownType)

if TYPE_CHECKING:
    from sushi_lang.semantics.shir import exprs as e
    from sushi_lang.semantics.shir.typeck import TypeckResults

# The name of the receiver in a source set, and its position in a call (`sources_of`).
RECEIVER = "self"
RECEIVER_POSITION = -1

#: The declared type of a type that a table names.
Resolve = Callable[[Optional[Type]], Optional[Type]]


@dataclass(frozen=True)
class BorrowedReturn:
    """A `peek` return as written: where, and the candidates for the source set.

    `candidates` holds each parameter that is not `nom`, with its written type.
    `lent_iterators` holds each parameter that takes a lent iterator. `refused`
    marks a position that the borrowed return is not valid in (a lambda, a perk method, a
    `nom self` method): the diagnostic was given, and no later rule judges it again.
    """
    span: Optional[Span]
    receiver: bool = False
    candidates: Tuple[Tuple[str, Optional[Type]], ...] = ()
    lent_iterators: Tuple[str, ...] = ()
    type_params: FrozenSet[str] = frozenset()
    refused: bool = False

    def refuse(self) -> 'BorrowedReturn':
        return replace(self, refused=True)


def record_of(span: Optional[Span], params: Sequence[Any], *, receiver: bool = False,
              type_params: Sequence[str] = ()) -> BorrowedReturn:
    """The record of a written `peek` return over `params` (each a `Param`)."""
    from sushi_lang.semantics.lent_iterator_params import lent_iterator_names
    from sushi_lang.semantics.param_modes import param_mode
    candidates = tuple(
        (param.name, param.ty) for param in params
        if not param_mode(param).consumes
        and not getattr(param, "is_variadic", False) and not getattr(param, "is_pack", False))
    return BorrowedReturn(span=span, receiver=receiver, candidates=candidates,
                          lent_iterators=lent_iterator_names(params),
                          type_params=frozenset(type_params))


def _as_owning(ty: Type, type_params: FrozenSet[str]) -> Type:
    """`ty` with each written type parameter as a type that owns (`string`)."""
    from sushi_lang.semantics.type_walk import map_named_types

    def stand_in(held: Type) -> Type:
        if isinstance(held, UnknownType) and held.namespace is None \
                and held.name in type_params:
            return BuiltinType.STRING
        return held

    if isinstance(ty, ReferenceType):
        ty = ty.referenced_type
    mapped = map_named_types(ty, stand_in) if type_params else ty
    return mapped if mapped is not None else ty


def return_sources(record: BorrowedReturn, owns: Callable[[Type], bool]) -> Tuple[str, ...]:
    """The source set: `self` first, then each owning candidate in declaration order, then
    each parameter that takes a lent iterator. A lent iterator borrows its owners, so it is
    a source whatever its item type."""
    if record.refused:
        return ()
    names = (RECEIVER,) if record.receiver else ()
    return names + tuple(name for name, ty in record.candidates
                         if ty is not None and owns(_as_owning(ty, record.type_params))) \
        + record.lent_iterators


def owner_in(tables: Any) -> Callable[[Type], bool]:
    """Does a type own a resource, over the program's tables: the one `owns` of this rule."""
    from sushi_lang.semantics.drop_set import drop_type_names
    from sushi_lang.semantics.generics.iterators import item_owner
    return item_owner(lambda: drop_type_names(tables.perk_impls),
                      tables.structs.by_name, tables.enums.by_name)


def sources_in(record: BorrowedReturn, tables: Any) -> Tuple[str, ...]:
    """The source set of `record`, judged over `tables`."""
    return return_sources(record, owner_in(tables))


def error_owns(record: BorrowedReturn, err_type: Optional[Type], tables: Any) -> bool:
    """Does the `E` of `peek T | E` own a resource? A type parameter counts as one."""
    if err_type is None or record.refused:
        return False
    return owner_in(tables)(_as_owning(err_type, record.type_params))


def source_positions(record: Optional[BorrowedReturn], param_names: Sequence[str],
                     tables: Any) -> Optional[Tuple[int, ...]]:
    """Where the sources stand in a call: an argument index, or RECEIVER_POSITION.

    None for a callable with an owned return. A refused record has no source, so its
    answer is a borrow of nothing.
    """
    if record is None:
        return None
    names = list(param_names)
    return tuple(RECEIVER_POSITION if source == RECEIVER else names.index(source)
                 for source in sources_in(record, tables)
                 if source == RECEIVER or source in names)


def borrowed_return_of(decl: Any) -> Optional[BorrowedReturn]:
    """The record a declaration, a signature or a lifted lambda carries, or None."""
    return getattr(decl, "borrowed_return", None)


def answers_address(borrowed: bool, answer: Optional[Type]) -> bool:
    """Is the answer of a callable the address of its value? A `T[N]` is inline in its place, so
    the answer of a `peek T[N]` return is the address of the array, and a view of it reads the
    storage of the source. Each other answer is a value: a `Result` holds its array inline."""
    return borrowed and isinstance(answer, ArrayType)


def answered_item(ty: Optional[Type], by_address: bool,
                  resolve: Resolve = lambda ty: ty) -> Optional[Type]:
    """`viewed_item` of the answer of a call. An answer that is the address of a `T[N]` points at
    its elements."""
    held = resolve(ty)
    if by_address and isinstance(held, ArrayType):
        return resolve(held.base_type)
    return viewed_item(ty, resolve)


def viewed_item(ty: Optional[Type], resolve: Resolve = lambda ty: ty) -> Optional[Type]:
    """What a view of type `ty`, or a `Result` with one in its `Ok`, points at: the element of
    a `T[]`, or the iterator type itself. None for a type that views no inline array."""
    held = resolve(ok_payload(ty))
    if isinstance(held, DynamicArrayType):
        return resolve(held.base_type)
    return held if isinstance(held, IteratorType) else None


def points_into(item: Optional[Type], held: Optional[Type],
                resolve: Resolve = lambda ty: ty) -> bool:
    """Can a view of items `item` point into the inline storage of a value of type `held`? A
    slice has the element type of its array. An adapter changes the item of an iterator, so
    an iterator (`item` is an `IteratorType`) can walk each inline array."""
    from sushi_lang.semantics.type_walk import walk_named_types

    return item is not None and any(
        isinstance(inner, ArrayType)
        and (isinstance(item, IteratorType) or resolve(inner.base_type) == item)
        for inner in walk_named_types(held, inline_only=True, resolve=resolve))


def ok_payload(ty: Optional[Type]) -> Optional[Type]:
    """The `Ok` type of a `Result`, interned or written (`GenericTypeRef`); any other type
    is its own answer."""
    from sushi_lang.semantics.generics.results import is_result_enum, result_ok_err
    from sushi_lang.semantics.generics.types import GenericTypeRef
    if is_result_enum(ty):
        return result_ok_err(ty)[0]
    if isinstance(ty, GenericTypeRef) and ty.base_name == "Result" and len(ty.type_args) == 2:
        return ty.type_args[0]
    return ty


def answer_parameters(record: Optional[BorrowedReturn], ret: Optional[Type],
                      names: Collection[str]) -> Dict[str, Optional[Span]]:
    """The type parameter of `names` that a `peek` return names bare (`peek T`,
    `peek T | E`, `peek (Result@(T, E))`), with the span of the return type. At most one."""
    from sushi_lang.semantics.generics.types import TypeParameter
    if record is None or record.refused:
        return {}
    answer = ok_payload(ret)
    if (isinstance(answer, (TypeParameter, UnknownType)) and answer.name in names
            and getattr(answer, "namespace", None) is None):
        return {answer.name: record.span}
    return {}


def owns_iterator_state(ty: Type) -> bool:
    """Is `ty`, a type argument, an iterator or a `Result` of one? No `peek T` answers it:
    the answer owns the state, and the caller keeps the state of the source."""
    return isinstance(ok_payload(ty), IteratorType)


def reject_iterator_answer(reporter: Reporter, name: str, ty: Type, span: Optional[Span],
                           note: Tuple[Optional[Span], Optional[str]], *,
                           filename: Optional[str] = None,
                           required_by: Optional[tuple] = None) -> bool:
    """CE2447 when `ty`, the argument of the parameter `name` of `answer_parameters`, owns
    an iterator state. Answers whether it refused.

    `span` is the call, and `note` the (span, file) of the return type in the template.
    `required_by` is the (message, span, file) of the written call that started the chain.
    """
    from sushi_lang.internals import errors as er
    from sushi_lang.semantics.generics.type_display import display_type
    if not owns_iterator_state(ty):
        return False
    diagnostic = er.emit_with(reporter, er.ERR.CE2447, span, filename=filename,
                              name=name, type=display_type(ty))
    declared = (f"the answer is declared a borrow of a '{name}' here", *note)
    for message, note_span, note_file in (n for n in (declared, required_by)
                                          if n is not None):
        if note_span is not None:
            diagnostic = diagnostic.note_at(message, note_span, note_file)
    diagnostic.help("use the iterator in place, or give the function the container that "
                    "the iterator walks").emit()
    return True


def call_sources(typeck: 'TypeckResults',
                 call: 'e.Call') -> Tuple[Tuple[int, 'e.ShirExpr'], ...]:
    """The arguments of a borrowed call at the positions of its source row, each with its
    position: the receiver of a method (`it.next()` of a built-in included), and each
    source argument. The borrow pass and SLIR read the sources of a call here."""
    from sushi_lang.semantics.shir.callee import Builtin, Method
    resolved = typeck.callee_of(call.shir_id)
    out: list[Tuple[int, 'e.ShirExpr']] = []
    for position in typeck.sources_of(call.shir_id) or ():
        if position == RECEIVER_POSITION:
            if resolved is not None and isinstance(resolved.callee, (Method, Builtin)):
                out.append((position, resolved.callee.recv))
        elif position < len(call.args):
            out.append((position, call.args[position].value))
    return tuple(out)
