"""The rule "a loan of each view" of the SLIR verifier over hand-built functions
(docs/design/ir.md 8.13): a value of a view that a statement reads has a `BeginBorrow` that
names its owner, or a row of `NO_OWNER` says why it has none.

A correct lowering never loses a loan, so no fixture can show the rule refuse. The tests
call a Python function over data; they do not run the compiler.
"""
from __future__ import annotations

import pytest

from sushi_lang.semantics.param_modes import Convention
from sushi_lang.semantics.shir.callee import BuiltinMethod
from sushi_lang.semantics.slir import constants as k
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.function import SlirFunction, SlirLocal
from sushi_lang.semantics.slir.ids import BlockId, BorrowId, LocalId
from sushi_lang.semantics.slir.verify import DeclaredParams
from sushi_lang.semantics.slir.verify_loans import NO_OWNER
from sushi_lang.semantics.typesys import (
    BorrowMode, BuiltinType, DynamicArrayType, EnumType, EnumVariantInfo, IteratorType)

from tests.unit.test_slir_verifier import (
    BAD, BLANK, BOOL, GUARANTEED, I32, OWNED, SPAN, STRING, _block, _copy, _dead, _drop, _goto,
    _live, _local, _move, _passes, _refused, _ret, _set, _switch,
)

LOAN = "a loan of each view"
WORDS = IteratorType(element_type=STRING, peeks=(True,))
DECLARED = {"unit$read": DeclaredParams((GUARANTEED,)),
            "unit$pick": DeclaredParams((GUARANTEED, GUARANTEED)),
            "unit$take": DeclaredParams((OWNED,)),
            "unit$make": DeclaredParams(())}


def _function(types, *blocks, views=(), names=None, params=()) -> SlirFunction:
    named = names or {}
    return SlirFunction(
        "unit$probe", "probe", "unit", tuple((LocalId(at), how) for at, how in params),
        tuple(SlirLocal(LocalId(at), ty, named.get(at), None, view=at in views)
              for at, ty in enumerate(types)), blocks, BlockId(0))


def _begin(view: int, *owners: int, region: int = 0, mode=BorrowMode.PEEK) -> st.BeginBorrow:
    return st.BeginBorrow(BorrowId(region), tuple(_local(owner) for owner in owners), mode,
                          LocalId(view), SPAN)


def _call(dest: int, name: str, *args, span=SPAN) -> st.Call:
    return st.Call(_local(dest), st.Direct(f"unit${name}", name), args, span)


def _make(dest: int) -> st.Call:
    return _call(dest, "make")


def _read(dest: int, view: int) -> st.Call:
    return _call(dest, "read", (_copy(view), GUARANTEED))


def _blank() -> st.Assign:
    return _set(0, r.Use(p.Const(k.Blank())))


def _view(*writes, owner=None, names=None) -> SlirFunction:
    """`_1` owns a string (the parameter `s`, or the value of `owner`), `_2` is a view that
    `writes` make, and `_3` reads it."""
    made = () if owner is None else (_live(1), owner)
    ended = () if owner is None else (_drop(1), _dead(1))
    return _function(
        [BLANK, STRING, STRING, BLANK],
        _block(0, _ret(), *made, _live(2), *writes, _live(3), _read(3, 2), _dead(3), _dead(2),
               *ended, _blank()),
        views={2}, names={1: "s"} if names is None else names,
        params=((1, GUARANTEED),) if owner is None else ())


COPY = _set(2, r.Use(_copy(1)))
LOST = _set(2, r.Use(_copy(1)), BAD)
LITERAL = _set(1, r.Use(p.Const(k.Str(b"towel"))))


# -- a view local -------------------------------------------------------------------------


def test_a_view_with_a_loan_of_its_owner_passes():
    _passes(_view(_begin(2, 1), COPY), DECLARED)
    _passes(_view(COPY, _begin(2, 1)), DECLARED)


def test_a_view_with_no_loan_is_refused():
    _refused(_view(LOST), LOAN, declared=DECLARED)


def test_a_view_of_a_local_of_the_function_with_no_loan_is_refused():
    _refused(_view(LOST, owner=_make(1)), LOAN, declared=DECLARED)


def test_a_slice_with_no_loan_is_refused():
    zero, one = (p.Const(k.Int(at, BuiltinType.I64)) for at in (0, 1))
    _refused(_view(_set(2, r.Slice(_local(1), zero, one), BAD)), LOAN, declared=DECLARED)


def test_a_second_value_of_a_view_with_no_loan_of_its_own_is_refused():
    """The region of the first value is no region of the second one."""
    _refused(_view(_begin(2, 1), COPY, LOST), LOAN, declared=DECLARED)


def test_a_view_that_no_statement_reads_needs_no_loan():
    _passes(_function([BLANK, STRING, STRING],
                      _block(0, _ret(), _live(2), COPY, _dead(2), _blank()),
                      views={2}, names={1: "s"}, params=((1, GUARANTEED),)))


def test_a_loan_on_one_path_only_is_refused():
    _refused(_function(
        [BLANK, STRING, STRING, BLANK, BOOL],
        _block(0, _switch(4, 2, 1), _live(2), LOST),
        _block(1, _goto(3), _begin(2, 1)),
        _block(2, _goto(3)),
        _block(3, _ret(), _live(3), _read(3, 2), _dead(3), _dead(2), _blank()),
        views={2}, names={1: "s"}, params=((1, GUARANTEED), (4, GUARANTEED))),
        LOAN, declared=DECLARED)


def test_a_loan_of_another_local_is_refused():
    _refused(_function(
        [BLANK, STRING, STRING, BLANK, STRING],
        _block(0, _ret(), _live(2), _begin(2, 4), LOST, _live(3), _read(3, 2), _dead(3),
               _dead(2), _blank()),
        views={2}, names={1: "s", 4: "t"}, params=((1, GUARANTEED), (4, GUARANTEED))),
        LOAN, declared=DECLARED)


def _two_sources(*owners: int) -> SlirFunction:
    """`_2 = pick(_1, _4)`: the answer of a `peek` return is a view of each owning argument."""
    pick = _call(2, "pick", (_copy(1), GUARANTEED), (_copy(4), GUARANTEED), span=BAD)
    return _function(
        [BLANK, STRING, STRING, BLANK, STRING],
        _block(0, _ret(), _live(2), _begin(2, *owners), pick, _live(3), _read(3, 2), _dead(3),
               _dead(2), _blank()),
        views={2}, names={1: "s", 4: "t"}, params=((1, GUARANTEED), (4, GUARANTEED)))


def test_the_answer_of_a_call_has_a_loan_of_each_source():
    _passes(_two_sources(1, 4), DECLARED)
    _refused(_two_sources(1), LOAN, declared=DECLARED)


def test_a_view_of_a_view_with_a_loan_of_the_first_owner_passes():
    """`_4` views `_2`, which views `_1`: a loan of `_1` names the storage of both."""
    def chain(*loan):
        return _function(
            [BLANK, STRING, STRING, BLANK, STRING],
            _block(0, _ret(), _live(2), _begin(2, 1), COPY, _live(4), *loan,
                   _set(4, r.Use(_copy(2)), BAD), _live(3), _read(3, 4), _dead(3), _dead(4),
                   _dead(2), _blank()),
            views={2, 4}, names={1: "s"}, params=((1, GUARANTEED),))
    _passes(chain(_begin(4, 1, region=1)), DECLARED)
    _refused(chain(), LOAN, declared=DECLARED)


def _rebound_in_a_loop(*loans: int) -> SlirFunction:
    """`_2` views `_1` before a loop and `_4` at the end of each round. `_5` is a view of `_2`
    in the round, with the loans `loans`."""
    return _function(
        [BLANK, STRING, STRING, BLANK, STRING, STRING, BOOL],
        _block(0, _goto(1), _live(2), _begin(2, 1), COPY),
        _block(1, _switch(6, 3, 2)),
        _block(2, _goto(1), _live(5), _begin(5, *loans, region=1), _set(5, r.Use(_copy(2)), BAD),
               _live(3), _read(3, 5), _dead(3), _dead(5),
               _set(2, r.Use(_copy(4))), _begin(2, 4, region=2)),
        _block(3, _ret(), _dead(2), _blank()),
        views={2, 5}, names={1: "s", 4: "t"},
        params=((1, GUARANTEED), (4, GUARANTEED), (6, GUARANTEED)))


def test_a_view_of_a_view_has_the_loans_of_each_path_into_a_loop_header():
    """The back edge brings a value of `_2` that reads `_4` (#1687)."""
    _passes(_rebound_in_a_loop(1, 4), DECLARED)
    _passes(_rebound_in_a_loop(2), DECLARED)
    _refused(_rebound_in_a_loop(1), LOAN, declared=DECLARED)
    _refused(_rebound_in_a_loop(4), LOAN, declared=DECLARED)


# -- an address local ---------------------------------------------------------------------


def _reference(*loan) -> SlirFunction:
    return _function(
        [BLANK, I32, I32, I32],
        _block(0, _ret(), _live(2), *loan, _set(2, r.Ref(_local(1), BorrowMode.POKE), BAD),
               _live(3), _set(3, r.Use(_copy(2))), _dead(3), _dead(2), _blank()),
        names={1: "n", 2: "x"}, params=((1, Convention.INOUT),))


def test_an_address_local_has_a_loan_of_its_place():
    _passes(_reference(_begin(2, 1, mode=BorrowMode.POKE)))
    _refused(_reference(), LOAN)


# -- a lent iterator ----------------------------------------------------------------------


def _iterator(*loan, moved=()) -> SlirFunction:
    """`_2` holds a lent iterator over the text `_1`, and `take` takes it."""
    walk = r.Aggregate(r.AggIterator(WORDS, r.IterText("lines", True), True), (_copy(1),))
    last = 4 if moved else 2
    return _function(
        [BLANK, STRING, WORDS, BLANK, WORDS],
        _block(0, _ret(), _live(2), *loan, _set(2, walk, SPAN if moved else BAD), *moved,
               _live(3), _call(3, "take", (_move(last), OWNED)), _dead(3),
               *((_dead(4),) if moved else ()), _dead(2), _blank()),
        names={1: "s"}, params=((1, GUARANTEED),))


def test_a_lent_iterator_has_a_loan_of_its_container():
    _passes(_iterator(_begin(2, 1)), DECLARED)
    _refused(_iterator(), LOAN, declared=DECLARED)


def test_a_moved_lent_iterator_has_a_loan_of_its_own():
    move = (_live(4), _set(4, r.Use(_move(2)), BAD))
    _passes(_iterator(_begin(2, 1), moved=(*move, _begin(4, 1, region=1))), DECLARED)
    _refused(_iterator(_begin(2, 1), moved=move), LOAN, declared=DECLARED)


# -- the rows with no owner in the function -----------------------------------------------


def test_each_row_with_no_owner_has_a_reason():
    assert [row.name for row in NO_OWNER] == [
        "constant", "temporary", "answered iterator"]
    assert all(row.reason for row in NO_OWNER)


def test_a_view_of_a_constant_passes():
    read = p.Static(k.Aggregate(DynamicArrayType(I32), ()), STRING)
    _passes(_view(_set(2, r.Use(p.Copy(read)))), DECLARED)
    _passes(_view(COPY, owner=LITERAL, names={2: "v"}), DECLARED)


def test_a_view_of_a_named_local_that_a_constant_writes_is_refused():
    """A rebind can give the local a value that owns."""
    _refused(_view(LOST, owner=LITERAL), LOAN, declared=DECLARED)


def test_a_view_of_a_temporary_in_a_temporary_passes():
    _passes(_view(COPY, owner=_make(1), names={}), DECLARED)


def test_a_temporary_beside_the_owner_that_the_region_names_passes():
    pick = _call(2, "pick", (_copy(1), GUARANTEED), (_copy(4), GUARANTEED))
    _passes(_function(
        [BLANK, STRING, STRING, BLANK, STRING],
        _block(0, _ret(), _live(4), _make(4), _live(2), _begin(2, 1), pick, _live(3),
               _read(3, 2), _dead(3), _dead(2), _drop(4), _dead(4), _blank()),
        views={2}, names={1: "s", 2: "v"}, params=((1, GUARANTEED),)), DECLARED)


def test_a_binding_that_views_a_temporary_is_refused():
    """The temporary is a hidden owner local of the block, and the region names it."""
    _refused(_view(LOST, owner=_make(1), names={2: "v"}), LOAN, declared=DECLARED)


@pytest.mark.parametrize("argument", [p.Const(k.Str(b"towel")), _copy(4)],
                         ids=["a constant", "a plain value"])
def test_the_answer_of_a_call_with_no_owner_argument_passes(argument):
    _passes(_function(
        [BLANK, STRING, STRING, BLANK, I32],
        _block(0, _ret(), _live(2), _call(2, "read", (argument, GUARANTEED)), _live(3),
               _read(3, 2), _dead(3), _dead(2), _blank()),
        views={2}, names={4: "n"}, params=((4, GUARANTEED),)), DECLARED)


HELD = EnumType(name="Result<Iterator<string>, StdError>", variants=(
    EnumVariantInfo(name="Ok", associated_types=(WORDS,)),
    EnumVariantInfo(name="Err", associated_types=(I32,))),
    generic_base="Result", generic_args=(WORDS, I32))


def test_a_built_in_method_that_gives_a_lent_iterator_back_has_a_loan():
    def mapped(*loan):
        wrap = _set(4, r.Aggregate(r.AggVariant(HELD, "Ok"), (_move(2),)))
        method = st.Builtin(BuiltinMethod("result", "map_err", nom_self=True), ())
        call = st.Call(_local(5), method, ((_move(4), OWNED), (
            p.Const(k.FnRef("unit$same")), GUARANTEED)), BAD)
        walk = r.Aggregate(r.AggIterator(WORDS, r.IterText("lines", True), True), (_copy(1),))
        return _function(
            [BLANK, STRING, WORDS, BLANK, HELD, HELD],
            _block(0, _ret(), _live(2), _begin(2, 1), _set(2, walk), _live(4),
                   _begin(4, 1, region=1), wrap, _live(5), *loan, call, _live(3),
                   _call(3, "take", (_move(5), OWNED)), _dead(3), _dead(5), _dead(4), _dead(2),
                   _blank()),
            names={1: "s"}, params=((1, GUARANTEED),))
    _passes(mapped(_begin(5, 1, region=2)), DECLARED)
    _refused(mapped(), LOAN, declared=DECLARED)


def test_the_iterator_that_a_function_answers_is_not_judged():
    """Its state can own what it walks: only the declaration tells."""
    _passes(_iterator(_begin(2, 1), moved=(_live(4), _call(4, "take", (_move(2), OWNED)))),
            DECLARED)
