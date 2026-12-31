"""The marked field take: `nom s.field` hands one field out of a value that the body owns
(docs/design/borrow-model.md 10c). A `Take` of a whole local is refused (CE2446), and anything
else that carries the marker is the value as written."""

from __future__ import annotations
from typing import AbstractSet, Optional, TYPE_CHECKING

from sushi_lang.internals import errors as er
from sushi_lang.semantics.ownership import Ownership, Provenance, TypeClass
from sushi_lang.semantics.shir import exprs as e
from sushi_lang.semantics.shir import stmts as s

from .reads import read_type

if TYPE_CHECKING:
    from . import BorrowChecker


def field_take(checker: 'BorrowChecker', place: e.ShirExpr) -> Optional[e.LocalRef]:
    """The local that a marked take of `place` spends, or None when it is no take: the place is
    ONE field step off a bare name, the name is a local that this function OWNS, and the field
    owns a resource. The reason of each condition is in docs/design/borrow-model.md 10c."""
    from .consume import name_provenance
    if not (isinstance(place, e.Field) and isinstance(place.base, e.LocalRef)):
        return None
    root = place.base
    if checker.borrow_state.get(root.local) is None:
        return None
    if name_provenance(checker, root.local) is not Provenance.OWNED:
        return None
    if checker.types.type_class(read_type(checker, place)) is not TypeClass.MOVE:
        return None
    return root


def take(checker: 'BorrowChecker', node: e.ShirExpr, root: e.LocalRef,
         place: e.ShirExpr) -> Ownership:
    """The take `node` of the field `place` of `root`: a `move` row, and the spend of the WHOLE
    receiver, which is a consuming use of the local (docs/design/borrow-model.md 10c)."""
    from .consume import consume_named, decide
    from .loans import place_of
    decision = decide(checker, node, Provenance.OWNED, TypeClass.MOVE)
    consume_named(checker, root, Provenance.OWNED, place.loc, write=False,
                  path=place_of(checker, place).fields)
    return decision


def reject_marked_local(checker: 'BorrowChecker', statement: s.ShirStmt, errors: int,
                        moved: AbstractSet[object] = frozenset()) -> None:
    """CE2446 for a `Take` of a whole local, the value of a `let`, a destructure or a `return`.
    `errors` is the count of the errors before `statement`: an error of the statement is the one
    error. A local that a consuming use took before the statement (`moved`) has the use after a
    move (CE2405) instead."""
    if not isinstance(statement, (s.Assign, s.Destructure, s.Return)):
        return
    value = statement.value
    if (not isinstance(value, e.Take) or not isinstance(value.place, e.LocalRef)
            or checker.err.errors != errors or value.place.local in moved):
        return
    name = checker.name_of(value.place.local)
    checker.err.emit_with(er.ERR.CE2446, value.loc, name=name) \
        .help(f"remove `nom`: this position takes '{name}' with no marker").emit()
