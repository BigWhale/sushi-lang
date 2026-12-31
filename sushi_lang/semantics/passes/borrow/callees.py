"""The callee of a call in the borrow pass over SHIR: the one reader of the answer of the
typecheck pass, and the one classification of a built-in call that answers an iterator. A
caller that needs more than the callee (the type arguments, the unit) reads the `ResolvedCall`
itself (`var_calls.py`)."""

from __future__ import annotations
import enum
from typing import Optional, TYPE_CHECKING

from sushi_lang.semantics.generics.iterators import (
    answers_an_iterator, is_lazy_adapter, produces_an_iterator)
from sushi_lang.semantics.method_effects import ITERATOR_FAMILY, can_answer_the_payload
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin, Callee

if TYPE_CHECKING:
    from . import BorrowChecker


def callee_of(checker: 'BorrowChecker', node: object) -> Optional[Callee]:
    """The callee of `node`, or None for a call with no answer and for a node that is no call."""
    if not isinstance(node, e.Call):
        return None
    resolved = checker.answers().callee_of(node.shir_id)
    return resolved.callee if resolved is not None else None


def builtin_of(checker: 'BorrowChecker', node: object) -> Optional[Builtin]:
    """The built-in callee of `node`, or None."""
    callee = callee_of(checker, node)
    return callee if isinstance(callee, Builtin) else None


class IteratorCall(enum.Enum):
    """What a built-in call that answers an iterator does. The family and the name of the
    method tell the four apart, so no call is two of them: a producer is a method of a
    container or a string, a clone and an adapter are methods of an iterator with different
    names, and a payload is a method of a `Result` or a `Maybe`, or the clone of an enum."""
    #: It walks a container or a text (`xs.iter()`, `s.split(d)`).
    PRODUCER = enum.auto()
    #: It copies an iterator (`it.clone()`).
    CLONE = enum.auto()
    #: It answers a new iterator over its receiver (`it.map(f)`).
    ADAPTER = enum.auto()
    #: Its answer is, or is a `Result` of, an iterator that its receiver or an argument holds
    #: (`r.realise(d)`, `r.expect(m)`, `r.clone()`).
    PAYLOAD = enum.auto()


def iterator_call_of(checker: 'BorrowChecker',
                     node: object) -> Optional[tuple[IteratorCall, Builtin]]:
    """Which iterator call `node` is, with its callee, or None for any other node."""
    callee = builtin_of(checker, node)
    if callee is None:
        return None
    family, name = callee.method.family, callee.method.name
    if produces_an_iterator(family, name, len(node.args)):
        return IteratorCall.PRODUCER, callee
    if family == ITERATOR_FAMILY and name == "clone":
        return IteratorCall.CLONE, callee
    if is_lazy_adapter(family, name):
        return IteratorCall.ADAPTER, callee
    if (can_answer_the_payload(callee.method)
            and answers_an_iterator(checker.answers().type_of(node.shir_id))):
        return IteratorCall.PAYLOAD, callee
    return None


def is_iterator_call(checker: 'BorrowChecker', node: object, kind: IteratorCall) -> bool:
    found = iterator_call_of(checker, node)
    return found is not None and found[0] is kind


def is_producer(checker: 'BorrowChecker', node: object) -> bool:
    return is_iterator_call(checker, node, IteratorCall.PRODUCER)


def is_iterator_clone(checker: 'BorrowChecker', node: object) -> bool:
    return is_iterator_call(checker, node, IteratorCall.CLONE)
