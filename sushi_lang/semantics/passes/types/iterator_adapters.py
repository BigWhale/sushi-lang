"""The adapters of `Iterator@(T)` in the typecheck pass (#1228, docs/design/iteration.md).

The arguments solve the method-level type parameter of an adapter through the one
solver of a built-in signature (`generics/builtin_signatures.py`). The RESULT is decided
here, because the item mode of the result follows the item mode of the receiver: `filter`
passes the mode through, `map` answers the function's owned result, `clone_each` owns
each item, and `enumerate` and `zip` keep the mode of each side in its tuple element.
`next` answers the item in a `Maybe@(T)`, a borrowed return over a lent item.

One reader for both halves of the pass: inference calls `adapter_result` with
`report=False`, and validation calls it with `report=True` and stamps the answer.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Optional

from sushi_lang.internals import errors as er
from sushi_lang.semantics.generics.iterators import (
    enumerated, item_parts, lends_a_part, zipped)
from sushi_lang.semantics.generics.tuples import tuple_ref
from sushi_lang.semantics.generics.type_display import display_type
from sushi_lang.semantics.generics.types import GenericTypeRef
from sushi_lang.semantics.typesys import IteratorType, Type

if TYPE_CHECKING:
    from sushi_lang.semantics.generics.builtin_signatures import BuiltinInstance
    from sushi_lang.semantics.passes.types import TypeValidator

# The help of CE2129: the one escape is an owned copy of each item.
COLLECT_HELP = ("there is no `List@(peek T)`, and the compiler makes no copy: clone each "
                "item first, `.clone_each().{call}`")


def zip_instance(validator: 'TypeValidator', instance: 'BuiltinInstance',
                 written: Optional[Type]) -> 'BuiltinInstance':
    """The instance of `zip` with its parameter in the item mode of the argument `written`."""
    from sushi_lang.semantics.typesys import deref_type
    from .utils import settle_item_modes
    argument = settle_item_modes(validator, deref_type(written))
    expected = instance.params[0].ty
    if (isinstance(argument, IteratorType) and isinstance(expected, IteratorType)
            and argument.element_type == expected.element_type):
        return replace(instance, params=(replace(instance.params[0], ty=argument),))
    return instance


def adapter_result(validator: 'TypeValidator', call: Any, method: str, receiver: Type,
                   instance: 'BuiltinInstance', *, report: bool) -> Optional[Type]:
    """What a call of the adapter `method` yields, or None after a refusal (reported when
    `report`). `call` is a node of the AST or of SHIR, and it gives the span."""
    if not isinstance(receiver, IteratorType):
        return None
    if method == "map":
        return _iterator(validator, IteratorType(element_type=instance.substitution["U"]))
    if method == "filter":
        return receiver
    if method == "clone_each":
        if report and _refuses_a_clone(validator, call, receiver):
            return None
        return replace(receiver, peeks=())
    if method == "enumerate":
        return _tuple_item(validator, call, enumerated(receiver), receiver, report)
    if method == "zip":
        other = instance.params[0].ty
        if not isinstance(other, IteratorType):
            return None
        return _tuple_item(validator, call, zipped(receiver, other), receiver, report)
    if method == "fold":
        return instance.substitution["A"]
    if lends_a_part(receiver):
        if report:
            er.emit_with(validator.reporter, er.ERR.CE2129, call.loc, method=method,
                         type=display_type(receiver)) \
                .help(COLLECT_HELP.format(
                    call="collect()" if method == "collect" else f"{method}(...)")).emit()
        return None
    items = _intern(validator, GenericTypeRef("List", (receiver.element_type,)))
    if method == "collect" or items is None:
        return items
    return _intern(validator, tuple_ref((items, items)))


def next_answer(validator: 'TypeValidator', call: Any, receiver: IteratorType) -> Optional[Type]:
    """What `it.next()` answers: `Maybe@(T)` of the item. Over a lent item the answer is a
    borrowed return of the receiver (`Maybe@(peek T)`), so the call gets a source row. An
    item that lends one part and owns a resource in another is CE2419: one `Maybe@(T)`
    cannot both own and lend."""
    from sushi_lang.semantics.borrowed_return import RECEIVER_POSITION
    from sushi_lang.semantics.generics.iterators import item_owner, next_lends, written_item
    lends = next_lends(receiver, item_owner(lambda: validator.drop_type_names,
                                            validator.struct_table.by_name,
                                            validator.enum_table.by_name))
    if lends is None:
        er.emit_with(validator.reporter, er.ERR.CE2419, call.loc,
                     ty=display_type(GenericTypeRef("Maybe", (written_item(receiver),)))) \
            .help("the item lends one part and owns another; clone each item first with "
                  "`.clone_each()`, and call `next()` on that iterator").emit()
        return None
    if lends:
        validator.body_answers().record_sources(call.shir_id, (RECEIVER_POSITION,))
    return _intern(validator, GenericTypeRef("Maybe", (receiver.element_type,)))


def _tuple_item(validator: 'TypeValidator', call: Any,
                result: Optional[IteratorType], receiver: IteratorType,
                report: bool) -> Optional[Type]:
    """The result of `enumerate` or `zip`, or CE2419 when a `peek` would stand deeper
    than one tuple element: a side whose tuple item has parts of two modes."""
    if result is None:
        if report:
            er.emit(validator.reporter, er.ERR.CE2419, call.loc,
                    ty=display_type(receiver))
        return None
    return _iterator(validator, result)


def _iterator(validator: 'TypeValidator', iterator: IteratorType) -> Optional[Type]:
    """The iterator with its item interned, in its one form."""
    from .utils import settle_item_modes
    element = _intern(validator, iterator.element_type)
    if element is None:
        return None
    return settle_item_modes(validator, replace(iterator, element_type=element))


def _intern(validator: 'TypeValidator', ty: Optional[Type]) -> Optional[Type]:
    """The concrete type `ty` names, an instance the program has not built included."""
    from .utils import intern_declared_wrapper, intern_signature, resolve_declared_type
    if ty is None:
        return None
    intern_signature(validator, ty)
    interned = intern_declared_wrapper(validator, ty)
    return interned if interned is not None else resolve_declared_type(validator, ty)


def _refuses_a_clone(validator: 'TypeValidator', call: Any,
                     receiver: IteratorType) -> bool:
    """`clone_each` clones each lent part, by the rule of `.clone()` on that part."""
    from .calls.methods import reject_uncloneable
    if not receiver.peeks:
        return False
    lent = (part for part, peek in zip(item_parts(receiver), receiver.peeks, strict=True)
            if peek)
    return any(reject_uncloneable(validator, call, part) for part in lent)
