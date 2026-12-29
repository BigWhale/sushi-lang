"""The `Loan` rows of a view are the closure over the views (ruling R1). A view of a part of
a whole view reads the storage of the name behind the whole view, so its rows name that name
too, with the places composed. SLIR compares a change only with the rows of the LIVE views,
and a whole view is not always live while a view out of it is.

The tests call `loans.loan_closure` on a small table of view -> held places. They do not run
the compiler.
"""
from __future__ import annotations

from sushi_lang.semantics.passes.borrow.loans import loan_closure
from sushi_lang.semantics.passes.borrow.state import HeldPlace, Place


def _closure(loans, table):
    return loan_closure(loans, table.get)


def test_a_part_of_a_reference_reads_the_name_behind_it():
    # let peek H r = h; let string v = r.s
    table = {"r": ((HeldPlace("h", Place(exact=True)),), False)}
    found = _closure((HeldPlace("r", Place(("s",), exact=True)),), table)
    assert found == (HeldPlace("r", Place(("s",), exact=True)),
                     HeldPlace("h", Place(("s",), exact=True)))


def test_the_places_compose_through_each_view():
    # let peek H r = h.inner; let peek I q = r; let string v = q.s
    table = {"q": ((HeldPlace("r", Place(exact=True)),), False),
             "r": ((HeldPlace("h", Place(("inner",), exact=True)),), False)}
    found = _closure((HeldPlace("q", Place(("s",), exact=True)),), table)
    assert HeldPlace("h", Place(("inner", "s"), exact=True)) in found
    assert HeldPlace("r", Place(("s",), exact=True)) in found


def test_a_place_that_is_not_exact_stays_not_exact():
    table = {"x": ((HeldPlace("xs", Place(("[]",), exact=False)),), False)}
    found = _closure((HeldPlace("x", Place(exact=True)),), table)
    assert HeldPlace("xs", Place(("[]",), exact=False)) in found
    table = {"x": ((HeldPlace("xs", Place(exact=True)),), False)}
    found = _closure((HeldPlace("x", Place(("s",), exact=False)),), table)
    assert HeldPlace("xs", Place(("s",), exact=False)) in found


def test_a_lent_iterator_gives_the_steps_of_what_it_walks():
    # An iterator reads any part of what it walks, as `_places_through` says.
    table = {"it": ((HeldPlace("xs", Place(("ys",), exact=True)),), True)}
    found = _closure((HeldPlace("it", Place(("[]",), exact=True)),), table)
    assert HeldPlace("xs", Place(("ys",), exact=False)) in found


def test_a_name_that_is_no_view_adds_nothing():
    found = _closure((HeldPlace("h", Place(("s",), exact=True)),), {})
    assert found == (HeldPlace("h", Place(("s",), exact=True)),)


def test_a_cycle_of_views_ends():
    table = {"a": ((HeldPlace("b", Place(("f",), exact=True)),), False),
             "b": ((HeldPlace("a", Place(("g",), exact=True)),), False)}
    found = _closure((HeldPlace("a", Place(exact=True)),), table)
    assert HeldPlace("b", Place(("f",), exact=True)) in found
    assert len(found) == 2


def test_a_rebind_to_a_part_of_itself_adds_nothing():
    table = {"r": ((HeldPlace("r", Place(("s",), exact=True)),), False)}
    found = _closure((HeldPlace("r", Place(exact=True)),), table)
    assert found == (HeldPlace("r", Place(exact=True)),)
