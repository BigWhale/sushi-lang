"""The SLIR lowering lowers a program that the borrow pass refused for an order of events.

The check of a view runs on SLIR (`slir/borrowck/`), so the lowering gets each body whose
only errors are the errors of that check (CE2412): such a body must lower and give its
error, never an internal error. This gate reads the source of every module of the lowering
(`slir/lower*.py` and `slir/drops.py`): no `raise_internal_error` there has a `detail` that
states a rule of the order of a view, which only the check on SLIR decides, and none is in a
branch of an `if`, a statement or an expression, whose test reads the order state of the drop
placement. It reads Python source; it does not run the compiler.
"""
from __future__ import annotations

import ast
from pathlib import Path

SLIR = Path(__file__).resolve().parents[2] / "sushi_lang" / "semantics" / "slir"

#: The texts of the internal errors that stated a rule of the order of events: a region that
#: ends on one path and not on another, a region that begins or ends at a wrong point, a
#: change of an owner in an open region, and a second move of a local (a move in a later
#: round of a loop of a program that CE2412 refuses). The lowering stopped a refused program
#: with each.
ORDER_RULES = (
    "open borrow region",
    "region ends",
    "region begins",
    "while a region",
    "in its region",
    "holds no value to move",
)

#: The order state of the drop placement (`slir/drops.py`): the attributes that say which
#: local is moved, which region is open, and how two paths meet.
ORDER_STATE = {"open_regions", "is_lent", "_open", "regions", "_moved", "_unknown", "moved",
               "unknown", "holds_live_value", "holds_own_value", "state", "changed_by",
               "meet_binders"}

#: The internal errors that are under such a test: the module, and the attributes that the
#: test reads. In `lower_control.py` the lowering of one pattern makes the two paths, not the
#: statements of the program.
ALLOWED_STOPS = [("lower_control.py", {"meet_binders"})]


def _modules() -> list[Path]:
    found = sorted(SLIR.glob("lower*.py")) + [SLIR / "drops.py"]
    assert len(found) > 10
    return found


def _stops(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call)
            and getattr(node.func, "attr", None) == "raise_internal_error")


def _branches(node: ast.If | ast.IfExp) -> list[ast.AST]:
    if isinstance(node, ast.IfExp):
        return [node.body, node.orelse]
    return [*node.body, *node.orelse]


def _stops_under_an_order_test(tree: ast.AST) -> list[tuple[int, frozenset[str]]]:
    """Each internal error in a branch of an `if`, a statement or an expression, whose test
    reads the order state: its line, and the attributes that the test reads."""
    found = []
    for branch in ast.walk(tree):
        if not isinstance(branch, (ast.If, ast.IfExp)):
            continue
        read = frozenset(node.attr for node in ast.walk(branch.test)
                         if isinstance(node, ast.Attribute)) & ORDER_STATE
        if read:
            found += [(node.lineno, read) for part in _branches(branch)
                      for node in ast.walk(part) if _stops(node)]
    return found


def _details(path: Path) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        if not _stops(node):
            continue
        for keyword in node.keywords:
            if keyword.arg == "detail":
                text = " ".join(part.value for part in ast.walk(keyword.value)
                                if isinstance(part, ast.Constant) and isinstance(part.value, str))
                found.append((node.lineno, text))
    return found


def test_the_scan_reads_the_details():
    assert any(_details(path) for path in _modules())


def test_no_internal_error_of_the_lowering_states_an_order_rule_of_a_view():
    offending = [f"{path.name}:{line}: {text}" for path in _modules()
                 for line, text in _details(path)
                 if any(rule in text for rule in ORDER_RULES)]
    assert offending == []


def test_no_internal_error_of_the_lowering_is_under_a_test_of_the_order_state():
    found = [(path.name, line, read) for path in _modules()
             for line, read in _stops_under_an_order_test(ast.parse(path.read_text()))]
    assert [(name, read) for name, _line, read in found] == ALLOWED_STOPS, found


def test_the_scan_finds_a_stop_with_other_words():
    tree = ast.parse("if low.placement.is_lent(place):\n"
                     "    er.raise_internal_error('CE0000', detail='some new words')\n")
    assert _stops_under_an_order_test(tree) == [(2, frozenset({"is_lent"}))]


def test_the_scan_finds_a_stop_in_a_conditional_expression():
    tree = ast.parse("er.raise_internal_error('CE0000') if low.placement.is_lent(place) else None\n")
    assert _stops_under_an_order_test(tree) == [(1, frozenset({"is_lent"}))]
