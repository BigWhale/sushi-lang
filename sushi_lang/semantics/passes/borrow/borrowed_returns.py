"""The borrow half of the borrowed return `peek T` (#1229, docs/design/borrow-model.md S10h,
docs/design/ir.md 7.9).

Two sides of one rule. In the BODY of a `peek` function, each returned value must be a
borrow whose owner is a source of the function (CE2443), and the `return` gives the view to
the caller as it is: the value gets an `adopt` row, and nothing is moved. At a CALL, the
answer is a view of the owner of each argument at a position of the source row of the call
(ir.md 7.3): each owner is frozen while the answer lives, also when the answer is of a plain
type, and a temporary source argument is legal in one statement and refused in a `let`
(CE2444).
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from sushi_lang.internals import errors as er
from sushi_lang.semantics.borrowed_return import (
    RECEIVER_POSITION, BorrowedReturn, borrowed_return_of, call_sources, sources_in)
from sushi_lang.semantics.generics.iterators import answers_an_iterator, item_parts, lends_a_part
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.ownership import Provenance, TypeClass
from sushi_lang.semantics.passes.collect.functions import GenericFuncDef
from sushi_lang.semantics.places import Step, walk_place
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.body import Instance, ShirBody
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.shir.ownership_check import views_a_taken_iterator
from sushi_lang.semantics.typesys import IteratorType, Type, deref_type

from . import arms
from .diagnostics import read_spelled, spelled
from .reads import borrow_owner, names_an_owner, owner_walk, read_type, view_receiver
from .state import TemporaryOwner, fresh_temporary

if TYPE_CHECKING:
    from sushi_lang.semantics.shir.ids import LocalId

    from . import BorrowChecker
    from .state import Owner


@dataclass(frozen=True)
class BodyReturn:
    """The borrowed return of the body that the pass walks: its record, its source set by
    name and by local, and the locals of its parameters.

    `template_copy` is True for a monomorphized copy of a template. A value that owns
    nothing in the copy may be a value of a type parameter in the template, and the
    template check judged it there.

    `answer` is the declared type, and `lent_iterators` are the `nom` iterator parameters.
    """
    record: BorrowedReturn
    sources: tuple[str, ...]
    source_locals: frozenset[LocalId]
    params: frozenset[LocalId]
    template_copy: bool = False
    answer: Optional[Type] = None
    lent_iterators: frozenset[LocalId] = frozenset()


def body_return(checker: 'BorrowChecker', decl: object,
                body: ShirBody) -> Optional[BodyReturn]:
    """The borrowed return of `body`, with its source set judged over the tables, or None."""
    record = borrowed_return_of(decl)
    if record is None:
        return None
    sources = sources_in(record, checker.tables)
    by_name = {checker.name_of(param.local): param.local for param in body.params}
    return BodyReturn(record, sources,
                      frozenset(by_name[name] for name in sources if name in by_name),
                      frozenset(by_name.values()),
                      isinstance(decl, GenericFuncDef) and isinstance(body.origin, Instance),
                      getattr(decl, "ret", None),
                      frozenset(by_name[name] for name in record.lent_iterators
                                if name in by_name))


def _only_borrows(checker: 'BorrowChecker', body: BodyReturn, call_answer: Optional[Type],
                  taken: IteratorType) -> bool:
    """Do the `nom` iterator parameters of `body` own no storage that a call in it, which takes
    `taken`, can answer a view of? They do when the body answers a view: each caller then
    refuses an iterator with storage of its own (`settle_taken_iterators`).

    A template must agree with each copy of it. In a copy the answer of the body can be plain,
    and its caller then refuses nothing: the call must have nothing to view in that copy too.
    The worst copy has a plain type only where the answer of the body needs one."""
    if not _views_a_source(checker, body.answer):
        return False
    plain = checker.types.params_to_own(body.answer)

    def is_plain_with_the_answer(ty: Optional[Type]) -> bool:
        return (plain is None or deref_type(ty) == deref_type(body.answer)
                or not checker.types.owns_in_a_copy(ty, plain))

    return is_plain_with_the_answer(call_answer) or all(
        is_plain_with_the_answer(part)
        for part, lent in zip(item_parts(taken), taken.peeks, strict=True) if lent)


def _views_a_source(checker: 'BorrowChecker', answer: Optional[Type]) -> bool:
    """Is an answer of the type `answer` a view that holds no state of its own? An answer of a
    plain type is a copy, and an iterator owns its state."""
    return (checker.types.type_class(answer) is TypeClass.MOVE
            and not answers_an_iterator(checker.types.resolve_named(answer)))


# ---------------------------------------------------------------------------------------
# The call side


def borrowed_call(checker: 'BorrowChecker', node: object) -> Optional[e.Call]:
    """The call of a callable with a `peek` return that `node` reads out of, or None: the
    end of the one owner walk (`owner_walk`) when it is such a call."""
    node = owner_walk(checker, node).node
    if isinstance(node, e.Call) and checker.answers().sources_of(node.shir_id) is not None:
        return node
    return None


def call_owners(checker: 'BorrowChecker',
                call: e.Call) -> tuple[tuple[Owner, ...], Optional[e.ShirExpr]]:
    """The owners that the answer of a borrowed call views, and the first temporary of
    this statement in them (`fresh_temporary`).

    A source at a lent-iterator position views the owners of the lent iterator; an owned
    iterator there goes to the callee, so it gives no owner and no temporary. A lent one that a
    call makes over a temporary (`words(make())`) gives that temporary. The item of
    `it.next()` is in the storage that the iterator walks: it views the owners of a lent
    iterator, and it views the iterator too when the iterator owns storage
    (`item_borrows_iterator`), and then not what the iterator only copies
    (`copied_owners`). A source that is the answer of a borrowed call views the
    owners of that call. A literal is storage that the program keeps: it has no owner. A
    place views its root and the owners of the root (`view_owners`). Any other source is a
    temporary, which is an owner too (`TemporaryOwner`).
    """
    from .consume import view_owners
    from .iterators import copied_owners, item_borrows_iterator, lent_owners
    lent_positions = checker.answers().lent_positions_of(call.shir_id)
    owners: tuple[Owner, ...] = ()
    for position, source in call_sources(checker.answers(), call):
        inner = borrowed_call(checker, source)
        found: tuple[Owner, ...] = ()
        walked = (lent_owners(checker, source) if position == RECEIVER_POSITION
                  and _is_builtin(checker, call) else None)
        if position in lent_positions:
            found = lent_owners(checker, source) or ()
        elif walked is not None:
            found = walked
            if item_borrows_iterator(checker, source) and names_an_owner(checker, source):
                owner = borrow_owner(checker, source)
                copied = copied_owners(checker, source, found)
                found = (*(each for each in found if each not in copied),
                         *(view_owners(checker, owner) if owner is not None else ()))
        elif inner is not None:
            found = call_owners(checker, inner)[0]
        elif names_an_owner(checker, source):
            owner = borrow_owner(checker, source)
            found = view_owners(checker, owner) if owner is not None else ()
        elif not isinstance(source, e.Lit):
            found = (TemporaryOwner(source.shir_id, source),)
        owners += tuple(owner for owner in found if owner not in owners)
    return owners, fresh_temporary(checker.borrow_state, owners)


def _is_builtin(checker: 'BorrowChecker', call: e.Call) -> bool:
    """Is `call` a call of a built-in method (`it.next()`)?"""
    resolved = checker.answers().callee_of(call.shir_id)
    return resolved is not None and isinstance(resolved.callee, Builtin)


def binds_the_answer(checker: 'BorrowChecker',
                     value: e.ShirExpr) -> Optional[e.Call]:
    """The borrowed call whose answer a `let` of `value` keeps: the whole answer, also of a
    plain type, or a view of a part of it. None for another value, and for a plain field or
    element of the answer (`s.trim()[0]`): that is a copy, read out before the `let`."""
    if (isinstance(value, (e.Field, e.Index))
            and checker.types.type_class(read_type(checker, value)) is TypeClass.PLAIN):
        return None
    return borrowed_call(checker, value)


def freed_source(checker: 'BorrowChecker', call: e.Call) -> Optional[e.ShirExpr]:
    """The iterator whose storage is gone when `call` returns, and that the answer can view,
    or None. The callee takes an iterator at a `nom Iterator@(T)` parameter and frees it at its
    return, with the storage that it owns. An iterator that lends no part of an item gives the
    answer nothing to view."""
    from .iterators import holds_owned_storage, names_without_storage
    lent_positions = checker.answers().lent_positions_of(call.shir_id)
    answer = checker.answers().type_of(call.shir_id)
    if not lent_positions or not _views_a_source(checker, answer):
        return None
    body = checker.borrowed_return
    for position, source in call_sources(checker.answers(), call):
        taken = deref_type(read_type(checker, source))
        if position not in lent_positions or not isinstance(taken, IteratorType) \
                or not lends_a_part(taken):
            continue
        params = (body.lent_iterators
                  if body is not None and _only_borrows(checker, body, answer, taken)
                  else frozenset())
        if holds_owned_storage(checker, source, names_without_storage(checker, params)):
            return source
    return None


def settle_taken_iterators(checker: 'BorrowChecker', call: e.Call, refused: bool) -> None:
    """The answer of a call that takes an iterator with `nom`: CE2444 when it can view storage
    that the call freed, also for a use in the same statement. Else the row of the owners of
    each taken iterator. A `nom` parameter of the body is no owner in it: its storage is the
    caller's (`_only_borrows`). A call with an error (`refused`) gets no second one."""
    from .iterators import is_lent_iterator_param, lent_owners
    if not views_a_taken_iterator(call, checker.answers()):
        return
    source = freed_source(checker, call)
    if source is not None:
        checker.freed_answers.add(call.shir_id)
        if refused:
            return
        checker.err.emit_with(er.ERR.CE2444, call.loc, use="use", callee=_callee_name(checker, call),
                              what="the storage of an iterator, which the call frees") \
            .note_at("this iterator can own its storage, and the call takes it", source.loc) \
            .help("give an iterator that borrows a local, or walk the iterator here and copy the "
                  "item with `.clone()`") \
            .emit()
        return
    if checker.discovery_rounds:
        return
    lent_positions = checker.answers().lent_positions_of(call.shir_id)
    checker.table().record_taken_owners(call.shir_id, tuple(dict.fromkeys(
        owner for position, value in call_sources(checker.answers(), call)
        if position in lent_positions for owner in lent_owners(checker, value) or ()
        if not isinstance(owner, TemporaryOwner)
        and not is_lent_iterator_param(checker, owner))))


def _views_a_freed_answer(checker: 'BorrowChecker', call: e.Call) -> bool:
    """Has `call`, or a call whose answer it views, its CE2444 already?"""
    return call.shir_id in checker.freed_answers or any(
        inner is not None and _views_a_freed_answer(checker, inner)
        for inner in (borrowed_call(checker, source)
                      for _position, source in call_sources(checker.answers(), call)))


def _callee_name(checker: 'BorrowChecker', call: e.Call) -> str:
    if isinstance(call.target, e.Dotted):
        return call.target.name
    if isinstance(call.target, e.Named) and isinstance(call.target.ref, e.GlobalRef):
        return checker.decl_name(call.target.ref.decl).rpartition(".")[2]
    return spelled(checker, call)


def reject_view_of_temporary(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """CE2444 for a `let` of a value that reads a temporary of the statement: the answer of a
    borrowed call, or a lent iterator over one. True when refused. The temporary receiver of
    `it.next()` is the write gate's (CE2429)."""
    from .iterators import holds_an_iterator, lent_owners
    call = binds_the_answer(checker, value)
    if call is not None:
        if _is_builtin(checker, call):
            return False
        if _views_a_freed_answer(checker, call):
            return True
        owners = call_owners(checker, call)[0]
    else:
        owners = lent_owners(checker, value) or ()
        call = walk_place(value, Step.TRY).node
    temporary = fresh_temporary(checker.borrow_state, owners)
    if temporary is None:
        return False
    escape = ("walk the iterator in this statement"
              if holds_an_iterator(read_type(checker, value))
              else "copy the answer with `.clone()`")
    checker.err.emit_with(er.ERR.CE2444, value.loc, use="bind", callee=_callee_name(checker, call),
                          what="a temporary value that is freed at the end of the statement") \
        .note_at("this value is a temporary", temporary.loc) \
        .help(f"bind the temporary value first and use the binding, or {escape}").emit()
    return True


# ---------------------------------------------------------------------------------------
# The body side


def check_borrowed_return(checker: 'BorrowChecker', value: e.ShirExpr) -> None:
    """A `return` in a `peek` body: the value, or the payload of `Result.Ok(...)`, must be a
    borrow whose owner is a source (CE2443). `Result.Err(...)` is an ordinary return."""
    from .consume import consume, consume_named, decide, source_class
    from .iterators import is_lent_name, lend_to_the_caller

    variant = _result_variant(checker, value)
    if variant == "Err":
        arms.check(checker, value)
        consume(checker, value)
        return
    if variant == "Ok":
        decide(checker, value, Provenance.FRESH, source_class(checker, value))
        if not value.payload:
            return
        value = value.payload[0].value
    arms.check(checker, value)
    returned = checker.borrowed_return
    if returned is not None and returned.sources:
        reason = _why_not_a_view(checker, returned, value)
        if reason is not None and not (returned.template_copy and _owns_nothing(checker, value)):
            _emit_not_a_view(checker, returned, value, reason)
        if reason is None:
            _reject_view_of_the_frame(checker, returned, value)
        if reason is None and _is_kept_iterator(checker, value):
            consume(checker, value)
            return
    if is_lent_name(checker, value):
        # The `let` owns the iterator value, so it is spent.
        lend_to_the_caller(checker, value)
        consume_named(checker, value, Provenance.OWNED, value.loc)
        return
    # The view goes to the caller as it is: nothing here frees it, and nothing moves.
    lend_to_the_caller(checker, value)
    decide(checker, value, Provenance.FRESH, source_class(checker, value))


def _is_kept_iterator(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Is `value` a place that holds an iterator which its owner keeps? The answer of a
    `peek` iterator return owns its state, so the return of one is the consuming use of a
    borrow (CE2411). A lent iterator is not one: it leaves whole."""
    from .iterators import lent_owners
    place = value.place if isinstance(value, e.Take) else value
    return (isinstance(deref_type(read_type(checker, place)), IteratorType)
            and names_an_owner(checker, place) and lent_owners(checker, place) is None)


def _result_variant(checker: 'BorrowChecker', value: e.ShirExpr) -> Optional[str]:
    """`Ok` or `Err` when `value` constructs a variant of a `Result`."""
    from sushi_lang.semantics.type_predicates import is_instance_of
    if not isinstance(value, e.EnumInit) or value.variant not in ("Ok", "Err"):
        return None
    return value.variant if is_instance_of(read_type(checker, value), "Result") else None


def _owns_nothing(checker: 'BorrowChecker', value: e.ShirExpr) -> bool:
    """Is `value` of a type that owns nothing? A copy of it can dangle from nothing."""
    ty = read_type(checker, value)
    return ty is not None and checker.types.type_class(ty) is TypeClass.PLAIN


def _why_not_a_view(checker: 'BorrowChecker', returned: BodyReturn,
                    value: e.ShirExpr) -> Optional[str]:
    """Why `value` is not a borrow of a source, or None when it is one. A lent iterator
    with an owned source in its adapter tree is not one: the caller reads it as a view of
    the sources only (iteration.md ruling 12). The caller answers for the storage of the
    iterator that it gave to a parameter. An adapter over a view has its error at the view."""
    from .iterators import adapts_a_view, holds_owned_storage, lent_owners
    if adapts_a_view(checker, value):
        return None
    call = borrowed_call(checker, value)
    if call is not None and _views_a_freed_answer(checker, call):
        return None
    if call is not None:
        owners, temporary = call_owners(checker, call)
        if temporary is not None:
            return _TEMPORARY
        if (lent_owners(checker, value) is not None and owners
                and holds_owned_storage(checker, value, returned.params)):
            return _OWNED_STORAGE
        return _outside(checker, returned, owners)
    lent = lent_owners(checker, value)
    if lent is not None:
        if holds_owned_storage(checker, value, returned.params):
            return _OWNED_STORAGE
        return _outside(checker, returned, lent)
    if names_an_owner(checker, value):
        owner = borrow_owner(checker, value)
        if owner is None or owner in returned.source_locals:
            return None
        state = checker.borrow_state.get(owner)
        if state is not None and state.temporaries:
            return _TEMPORARY
        if state is not None and state.dies_with_the_loop:
            return _LOOP_STORAGE
        if state is not None and state.is_let_borrow:
            return (_outside(checker, returned, state.borrows_from) if state.borrows_from
                    else _TEMPORARY)
        if state is not None and state.borrows_from:
            # A plain copy of an answer still holds the freeze of its sources, so a
            # template judges it alike at every type argument.
            return _outside(checker, returned, state.borrows_from)
        if isinstance(value, e.LocalRef) and owner not in returned.params:
            return _OWNED
        return _outside(checker, returned, (owner,))
    return _TEMPORARY if (isinstance(value, (e.Field, e.Index, e.Slice))
                          or view_receiver(checker, value) is not None) else _OWNED


_TEMPORARY = "it borrows a temporary, which is freed at the end of the statement"
_OWNED = "it is an owned value, not a borrow of a source"
_OWNED_STORAGE = "an iterator in its adapter tree owns storage, which is not a source"
_LOOP_STORAGE = "it borrows storage that the iterator of the loop owns and frees"


def _outside(checker: 'BorrowChecker', returned: BodyReturn,
             owners: tuple[Owner, ...]) -> Optional[str]:
    """The reason for the first owner that is not a source, or None when all are."""
    if any(isinstance(owner, TemporaryOwner) for owner in owners):
        return _TEMPORARY
    for owner in owners:
        if owner in returned.source_locals:
            continue
        if _is_a_view(checker, owner):
            view = checker.borrow_state[owner]
            reason = _outside(checker, returned, (*view.borrows_from, *view.temporaries))
            if reason is not None:
                return reason
            continue
        name = checker.name_of(owner)
        if owner in returned.params:
            return f"it borrows '{name}', which is not a source of the answer"
        return f"it borrows the local '{name}', which the function frees"
    return None if owners else _TEMPORARY


def _is_a_view(checker: 'BorrowChecker', owner: Owner) -> bool:
    """Is `owner` a `let` of a view, or a `let` reference, whose owners are known? Its owners
    are judged instead. A binder and a loop item are not one, and nor is a plain copy of an
    answer, which has owners too."""
    state = checker.borrow_state.get(owner)
    return (state is not None and (state.is_let_borrow or state.is_let_reference)
            and not state.is_lent_iterator and bool(state.borrows_from))


def _reject_view_of_the_frame(checker: 'BorrowChecker', returned: BodyReturn,
                              value: e.ShirExpr) -> None:
    """CE2443 for a view of a source that points at a copy of it in the frame of the function
    (`frame_storage.py`). The template answers for each copy of it: its types are the types
    that the callee and the slices are written with."""
    from .frame_storage import frame_view, slot_of
    storage = frame_view(checker, value)
    if storage is None or checker.reporter.instance_only:
        return
    if isinstance(storage, TemporaryOwner):
        slot = slot_of(checker, storage)
        _emit_not_a_view(
            checker, returned, value,
            "it views a temporary copy in the stack frame of the function",
            help_text=None if slot is None else
            f"bind the slot first, with `let peek {display_type(read_type(checker, slot))} r = "
            f"{read_spelled(checker, slot)}`, and return the view out of 'r', or drop `peek` "
            "from the return and return an owned value")
        return
    name = checker.name_of(storage)
    marked = ("take the receiver as `peek self`" if name == "self"
              else f"take '{name}' with `peek`" if storage in returned.params
              else f"bind '{name}' with `peek`")
    _emit_not_a_view(
        checker, returned, value,
        f"it views '{name}', which holds a copy in the stack frame of the function",
        help_text=f"{marked}, so that it is no copy, or drop `peek` from the return and "
                  "return an owned value")


def _emit_not_a_view(checker: 'BorrowChecker', returned: BodyReturn, value: e.ShirExpr,
                     reason: str, help_text: Optional[str] = None) -> None:
    sources = ", ".join(f"'{source}'" for source in returned.sources) or "nothing"
    checker.err.emit_with(er.ERR.CE2443, value.loc,
                          value=read_spelled(checker, value), reason=reason) \
        .note_at(f"the answer is declared a borrow of {sources} here", returned.record.span) \
        .help(help_text or f"return a view of {sources}, or drop `peek` and return an owned "
                           "value") \
        .emit()
