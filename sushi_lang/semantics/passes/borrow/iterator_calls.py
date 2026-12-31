"""The questions about an iterator that need no loan: the inputs of an iterator call (its class is
`callees.IteratorCall`), and what the state of a name says about the iterator that it holds.
What an iterator borrows is `loans.py`."""

from __future__ import annotations
from typing import Optional, TYPE_CHECKING

from sushi_lang.semantics.generics.iterators import (
    SPLIT, TWO_SOURCE_ADAPTERS, answers_an_iterator, produces_from_a_text)
from sushi_lang.semantics.lent_iterator_params import bound_type_parameter
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir.callee import Builtin
from sushi_lang.semantics.typesys import deref_type

from .callees import builtin_of, iterator_call_of
from .kinds import row_of
from .reads import read_type

if TYPE_CHECKING:
    from . import BorrowChecker
    from .state import Owner


def split_delimiter(checker: 'BorrowChecker', node: object) -> Optional[e.ShirExpr]:
    """The delimiter of a `split` producer over a text, or None for any other node."""
    callee = builtin_of(checker, node)
    if (callee is None or callee.method.name != SPLIT or not produces_from_a_text(
            callee.method.family, callee.method.name, len(node.args))):
        return None
    return node.args[0].value


def over_text(checker: 'BorrowChecker', node: object) -> bool:
    callee = builtin_of(checker, node)
    return callee is not None and produces_from_a_text(
        callee.method.family, callee.method.name, len(node.args))


def adapter_inputs(node: e.Call, callee: Builtin) -> tuple[e.ShirExpr, ...]:
    """The iterators that an adapter takes: its receiver, and the argument of `zip` and of
    `chain`."""
    if callee.method.name in TWO_SOURCE_ADAPTERS and node.args:
        return (callee.recv, node.args[0].value)
    return (callee.recv,)


def payload_inputs(checker: 'BorrowChecker', node: e.Call,
                   callee: Builtin) -> tuple[e.ShirExpr, ...]:
    """The values that can give the iterator of a payload answer: the receiver, and the default
    of `realise`."""
    return (callee.recv, *(arg.value for arg in node.args
                           if holds_an_iterator(deref_type(read_type(checker, arg.value)))))


def lent_source(checker: 'BorrowChecker', value: e.ShirExpr) -> e.ShirExpr:
    """The place that a producer reads, under each iterator clone, each lazy adapter and each
    answer of a payload (its receiver). Any other value is itself."""
    while (found := iterator_call_of(checker, value)) is not None:
        value = found[1].recv
    return value


def holds_an_iterator(ty: object) -> bool:
    """Is `ty` an iterator, or a `Result` whose `Ok` is one (`peek Iterator@(T) | E`)?"""
    return answers_an_iterator(ty)


def binds_a_type_parameter(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    """Is `owner` a name whose written type binds a type parameter? A call gives such a
    parameter no value that owns itself and borrows (CE2449), so in a copy of a template its
    iterator is owned. The receiver of an iterator extension has no written type, and its
    target is an iterator as written."""
    local = checker.locals.get(owner)
    if local is None:
        return False
    if local.template_type is not None:
        return bound_type_parameter(local.template_type, substituted=True) is not None
    return local.declared is not None and bound_type_parameter(local.declared) is not None


def is_lent_iterator_param(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    state = checker.borrow_state.get(owner)
    return state is not None and row_of(state).borrows_itself


def went_on(checker: 'BorrowChecker', owner: 'Owner') -> bool:
    """Is `owner` a `nom` parameter whose iterator a consuming use took? The taker holds the
    storage of the parameter, so no region is over the parameter, and a use of the parameter
    ends no binding (iteration.md ruling 10)."""
    state = checker.borrow_state.get(owner)
    return is_lent_iterator_param(checker, owner) and state is not None and state.taken
