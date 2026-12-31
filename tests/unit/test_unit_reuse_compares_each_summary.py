"""A reused unit is compared with each whole-program summary that a check of a body reads.

`unit_reuse.SUMMARIES` is the one list. The record of a unit holds an entry for each summary
of the list, and the build fails when it did not compare one. A unit that fell back to its
body passes fills a new record, so the next build can reuse it (#1665). The tests read Python
objects; they do not run the compiler.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from sushi_lang.internals.errors import InternalCompilerError
from sushi_lang.semantics import unit_reuse
from sushi_lang.semantics.passes.var_changes import VarChangeSummary
from sushi_lang.semantics.slir.borrowck.summary import DestroySummary
from sushi_lang.semantics.unit_reuse import RECORD_FORMAT, SUMMARIES, UnitReuse

SEMANTICS = Path(unit_reuse.__file__).parent
UNIT = SimpleNamespace(name="lib/mid/mid", is_bundled_stdlib=False, from_library=True)


class _Summary:
    def __init__(self, name: str, answer: str) -> None:
        self.name = name
        self.answer = answer

    def record_of(self, unit: str) -> str:
        return self.answer

    def changed_for(self, unit: str, record: str) -> bool:
        return record != self.answer


def _classes_with_a_record() -> set[str]:
    return {node.name for path in SEMANTICS.rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.ClassDef) and any(
                isinstance(part, ast.FunctionDef) and part.name == "changed_for"
                for part in node.body)}


def test_each_summary_with_a_record_is_in_the_list():
    assert _classes_with_a_record() == {"ProgramSummary", "VarChangeSummary", "DestroySummary"}
    assert {VarChangeSummary.name, DestroySummary.name} == set(SUMMARIES)


@pytest.fixture
def reuse(tmp_path, monkeypatch) -> UnitReuse:
    """The second build of a program whose cache holds the object and the record of `UNIT`."""
    monkeypatch.setattr(unit_reuse, "_candidate", lambda *_: True)
    build = UnitReuse(None, tmp_path, lambda *_: "0123456789abcdef")
    record = {"format": RECORD_FORMAT, "instances": [], "defaults": [], "method_units": [],
              "summaries": {name: "old" for name in SUMMARIES}}
    path = build.record_path(UNIT, "0123456789abcdef")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(record))
    build.object_path(UNIT, "0123456789abcdef").write_bytes(b"")
    return build


def _decide(reuse: UnitReuse, answer: str = "old") -> None:
    reuse.decide([UNIT], None, [], frozenset(), _Summary(SUMMARIES[0], answer))


def test_each_summary_can_refuse_the_reuse(reuse):
    _decide(reuse, "new")
    assert not reuse.is_reused(UNIT)
    _decide(reuse)
    assert reuse.is_reused(UNIT)
    for name in SUMMARIES:
        assert reuse.changed(_Summary(name, "old"), [UNIT]) == []
        assert reuse.changed(_Summary(name, "new"), [UNIT]) == [UNIT]


def test_a_summary_that_no_unit_was_compared_with_is_an_internal_error(reuse):
    _decide(reuse)
    with pytest.raises(InternalCompilerError, match=SUMMARIES[1]):
        reuse.settle()
    reuse.changed(_Summary(SUMMARIES[1], "old"), [UNIT])
    reuse.settle()


def test_the_analyzer_settles_after_the_last_check():
    """The last statement of `_lower_to_slir` calls `settle` on the reuse of the build."""
    tree = ast.parse((SEMANTICS / "semantic_analyzer.py").read_text(encoding="utf-8"))
    [stage] = [node for node in ast.walk(tree)
               if isinstance(node, ast.FunctionDef) and node.name == "_lower_to_slir"]
    assert ast.unparse(stage.body[-1]) == (
        "if self.reuse is not None:\n    self.reuse.settle()")


def test_a_unit_that_fell_back_writes_a_new_record(reuse):
    _decide(reuse)
    for name in SUMMARIES[1:]:
        reuse.changed(_Summary(name, "new"), [UNIT])
    reuse.fall_back(UNIT)
    assert not reuse.is_reused(UNIT)
    assert reuse.recording(UNIT) is not None
    assert reuse.stored_key(UNIT, "0123456789abcdef") == "0123456789abcdef"
    written = json.loads(reuse.record_text(UNIT, []))
    assert written["summaries"] == {SUMMARIES[0]: "old", SUMMARIES[1]: "new"}
