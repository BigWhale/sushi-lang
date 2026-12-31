"""The SLIR lowering lowers a program that the borrow pass refused for an order of events.

The check of a view runs on SLIR (`slir/borrowck/`), so the lowering gets each body whose
only errors are the errors of that check (CE2412): such a body must lower and give its
error, never an internal error. This gate reads the source of every module of the lowering
(`slir/lower*.py` and `slir/drops.py`): no `raise_internal_error` there has a `detail` that
states a rule of the order of a view, which only the check on SLIR decides. It reads Python
source; it does not run the compiler.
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


def _modules() -> list[Path]:
    found = sorted(SLIR.glob("lower*.py")) + [SLIR / "drops.py"]
    assert len(found) > 10
    return found


def _details(path: Path) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", None)
                == "raise_internal_error"):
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
