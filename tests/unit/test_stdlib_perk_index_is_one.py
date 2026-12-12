"""One index of the stdlib perks, and one emitter of CE4003 for an unknown perk (#1517).

`stdlib_perk_index` (`semantics/stdlib_registry.py`) reads the perks of the source stdlib
modules from their sources. `stdlib_perk_import_help` is its one reader, and CE2102 and
CE4003 get the import help through it. The test reads the compiler source and text only.
It does not start the compiler.
"""
from __future__ import annotations

import re
from pathlib import Path

from sushi_lang.semantics.stdlib_registry import _DECLARED_PERK

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"


def _sources():
    return {path: path.read_text(encoding="utf-8") for path in ROOT.rglob("*.py")}


def _callers(name: str) -> set[str]:
    pattern = re.compile(rf"\b{name}\(")
    return {path.relative_to(ROOT).as_posix() for path, text in _sources().items()
            if pattern.search(text.replace(f"def {name}(", ""))}


def test_the_index_has_one_reader():
    assert _callers("stdlib_perk_index") == {"semantics/stdlib_registry.py"}


def test_the_import_help_has_the_two_emitters_as_callers():
    assert _callers("stdlib_perk_import_help") == {
        "semantics/stdlib_registry.py", "semantics/passes/types/calls/statics.py"}


def test_ce4003_for_a_perk_no_unit_declares_has_one_emitter():
    emitters = {path.relative_to(ROOT).as_posix() for path, text in _sources().items()
                if "ERR.CE4003" in text}
    # The two others are the out-of-scope perk and the qualified name that is not a perk.
    assert emitters == {"semantics/stdlib_registry.py",
                        "semantics/passes/types/visibility.py",
                        "semantics/passes/types/perks.py"}
    perks = (ROOT / "semantics/passes/types/perks.py").read_text(encoding="utf-8")
    assert perks.count("ERR.CE4003") == 1


def test_the_perk_line_scan_finds_each_declaration_form():
    for line in ("perk Default:\n", "public perk Default:\n", "public perk Ord: Eq:\n",
                 "perk Key: Hashable + Eq\n"):
        assert _DECLARED_PERK.search("use <x>\n\n" + line), line
    assert _DECLARED_PERK.search("fn perky() i32:\n    return 0\n") is None
