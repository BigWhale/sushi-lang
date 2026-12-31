"""Gate: the borrow pass states facts and checks no order of events (docs/design/ir.md 8.6).

Is a view used after a change of its owner: the one check of a view on SLIR
(`slir/borrowck/`) answers it. So the pass has no state of a change on a path, no function
that ends a view at a change, no log of the changes of an expression, and no region row. The
SLIR verifier has no rule that repeats the check. The reads of `origin` have their own gate
(`test_slir_change_origin_is_read_by_the_report.py`).

The tests read Python objects and source; they do not run the compiler.
"""
from __future__ import annotations

import ast
import dataclasses
import importlib.util
from pathlib import Path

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
