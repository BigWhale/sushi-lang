"""The marked field take: `nom s.field` hands one field out of a value the body owns.

A take is a `Take` in a `let` or a `return`, or a `nom` argument on a field (an `Arg` with
an `Owned` marker), docs/design/ir.md 7.4. A `Take` of a whole local is refused (CE2446):
its position consumes the local with no marker. Anything else that carries the marker is
the value as written: the marker is inert there.
"""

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
    """The local that a marked take of `place` spends, or None when it is no take.

    Three conditions, and each is what keeps the take sound. The access is ONE step off a
    bare NAME, so there is a local to spend and an intermediate field cannot be read
    through. The name is a local this function OWNS, so no second owner appears behind
    the caller's back -- a borrow falls through to CE2411 like any other read through a
    live owner. And the field OWNS something: a take of a field that owns nothing has
    nothing to hand over, so the marker is an ordinary copy there.
    """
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
    """The take `node` of the field `place` of `root`: a `move` row, and the spend of the
    WHOLE receiver, which is CE2433's rule read on a struct.

    What suppresses the receiver's own free is the whole value and not one field, so a
    take leaves every other owning field with no owner at all. Spending the receiver is
    what gives them one: SLIR lowering drops them at the take. The spend is a consuming
    use of the local, so the take answers CE2401 for a live borrow and arms a drop flag
    inside a branch exactly as `f(nom s)` does.
    """
    from .consume import consume_named, decide
    from .loans import place_of
    decision = decide(checker, node, Provenance.OWNED, TypeClass.MOVE)
    consume_named(checker, root, Provenance.OWNED, place.loc, write=False,
                  path=place_of(checker, place).fields)
    return decision


def reject_marked_local(checker: 'BorrowChecker', statement: s.ShirStmt, errors: int,
                        moved: AbstractSet[object] = frozenset()) -> None:
    """CE2446 for a `Take` of a whole local, the value of a `let`, a destructure or a
    `return` (#1615). `errors` is the count of the errors before `statement`: a local that
    the position cannot take has its own error, and that error is the one of the statement.
    A local that a consuming use moved before the statement (`moved`) has the use after a move
    of SLIR (CE2405)."""
    if not isinstance(statement, (s.Assign, s.Destructure, s.Return)):
        return
    value = statement.value
    if (not isinstance(value, e.Take) or not isinstance(value.place, e.LocalRef)
            or checker.err.errors != errors or value.place.local in moved):
        return
    name = checker.name_of(value.place.local)
    checker.err.emit_with(er.ERR.CE2446, value.loc, name=name) \
        .help(f"remove `nom`: this position takes '{name}' with no marker").emit()
