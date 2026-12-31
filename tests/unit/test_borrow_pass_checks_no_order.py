"""Gate: the borrow pass states facts and checks no order of events (docs/design/ir.md 8.6).

Is a view used after a change of its owner: the one check of a view on SLIR
(`slir/borrowck/`) answers it. So the pass has no state of a change on a path, no function
that ends a view at a change, no log of the changes of an expression, and no region row. The
SLIR verifier has no rule that repeats the check. The reads of `origin` have their own gate
(`test_slir_change_origin_is_read_by_the_report.py`).

The pass keeps three facts that are about an order, for rules of its own: `taken` (CE2446, and
the loans of a `nom` iterator parameter), and `moved_in_statement` and `ended_pokes` (the
borrows of one statement, CE2401). `ORDER_FACTS` names each function that reads or writes one.

The tests read Python objects and source; they do not run the compiler.
"""
from __future__ import annotations

import ast
import dataclasses
import importlib.util
from pathlib import Path

from sushi_lang.semantics.passes.borrow.flow import FlowFacts
from sushi_lang.semantics.passes.borrow.state import BorrowState
from sushi_lang.semantics.slir import verify_rules
from sushi_lang.semantics.shir import ownership

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
BORROW = ROOT / "semantics" / "passes" / "borrow"

ORDER_FIELDS = {"invalidated_at", "invalidated_by", "change_is_reported", "named_change",
                "binding_borrows"}
ORDER_FUNCTIONS = {"check_owner_not_borrowed", "check_place_not_borrowed",
                   "_end_the_views_of", "_invalidate_bindings", "logged_changes",
                   "ChangedRead", "write_regions"}

#: Each fact of an order that the pass keeps, with the functions that read or write it.
ORDER_FACTS = {
    "taken": {
        "flow.py": {"__or__", "without", "snapshot_flow", "restore_flow"},
        "consume.py": {"_moved"},
        "statements.py": {"check_block", "_holds_a_new_value"},
        "iterator_calls.py": {"went_on"},
    },
    "moved_in_statement": {
        "__init__.py": {"__init__", "_enter"},
        "borrows.py": {"check_borrow", "_share", "record_builtin_write", "clear_borrows",
                       "borrow_receiver_place"},
        "consume.py": {"consume_part", "_moved", "move_parts"},
        "iterators.py": {"hold_owners_for_the_call"},
        "lambdas.py": {"_walk_body"},
    },
    "ended_pokes": {
        "borrows.py": {"record_builtin_write", "end_receiver_borrow", "clear_borrows"},
        "state.py": {"poke_written_after"},
    },
}


def _facts_by_function(node: ast.AST, function: str = "<module>"):
    """Each read or write of a fact of `ORDER_FACTS`, with the innermost function around it,
    or `<module>` for a use in no function. The declaration of a field is a plain name, so it
    is not a use."""
    for child in ast.iter_child_nodes(node):
        name = (child.attr if isinstance(child, ast.Attribute)
                else child.arg if isinstance(child, ast.keyword)
                else child.value if isinstance(child, ast.Constant) else None)
        if isinstance(name, str) and name in ORDER_FACTS:
            yield name, function
        inner = (child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                 else function)
        yield from _facts_by_function(child, inner)


def test_only_the_named_functions_use_an_order_fact():
    found = {fact: {} for fact in ORDER_FACTS}
    for path in sorted(BORROW.rglob("*.py")):
        for fact, function in _facts_by_function(ast.parse(path.read_text())):
            found[fact].setdefault(path.name, set()).add(function)
    assert found == ORDER_FACTS


def test_the_facts_of_a_path_are_a_closed_set():
    """A new fact that goes along a path is state of an order: it needs a reason here."""
    fields = {field.name for field in dataclasses.fields(FlowFacts)}
    assert fields == {"owns_no_heap", "frame_views", "taken"}


def test_no_order_state_in_the_pass():
    fields = {field.name for field in dataclasses.fields(BorrowState)}
    assert not fields & ORDER_FIELDS, fields & ORDER_FIELDS


def test_removed_modules_do_not_exist():
    for module in ("sushi_lang.semantics.passes.borrow.regions",
                   "sushi_lang.semantics.shir.value_ends"):
        assert importlib.util.find_spec(module) is None, module


def test_no_module_of_the_pass_names_the_order_state():
    found = {}
    for path in sorted(BORROW.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            name = (node.attr if isinstance(node, ast.Attribute)
                    else node.id if isinstance(node, ast.Name)
                    else node.name if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                    else None)
            if name in ORDER_FIELDS | ORDER_FUNCTIONS:
                found.setdefault(path.name, set()).add(name)
    assert not found, found


def test_no_region_row():
    assert not hasattr(ownership, "Region")
    assert not hasattr(ownership.OwnershipResults, "region_of")
    assert hasattr(ownership, "Loan")


def test_the_verifier_does_not_repeat_the_check():
    assert not hasattr(verify_rules, "REGION_OWNER")
    assert not hasattr(verify_rules, "VIEW_LOCAL")
