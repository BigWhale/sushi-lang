"""`EXPECT_IR_GLOBAL:` and `EXPECT_IR_NO_GLOBAL:`, the directives that read which globals
the emitted IR defines (#1513).

The value is a glob pattern, read as the pattern of `EXPECT_IR_FUNCTION` is read: with no
`$` it reads the STEM of a symbol, the text after the last `$`; with a `$` it reads the
whole symbol. A global that the module only declares (`external global`, with no
initializer) is not a definition. Each directive is run red and green through the real
runner.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from _harness import detail, run_single
from enhanced_test_runner import ir_globals
from test_metadata import parse_test_metadata

PROGRAM = (
    "var i32 tally = 0\n\n"
    "fn main() i32:\n"
    "    tally := tally + 4\n"
    '    println("{tally}")\n'
    "    return 0\n"
)
HEADER = '# EXPECT_STDOUT_EXACT: "4\\n"\n# COMPILER_FLAGS: --opt none\n'


def _run(tmp_path: Path, header: str):
    path = tmp_path / "test_ir_global_probe.sushi"
    path.write_text(HEADER + header + "\n" + PROGRAM, encoding="utf-8")
    return run_single(path)


CASES = [
    # (id, header, passes)
    ("global, held", "# EXPECT_IR_GLOBAL: tally\n", True),
    ("global, broken", "# EXPECT_IR_GLOBAL: count\n", False),
    ("no global, held", "# EXPECT_IR_NO_GLOBAL: count\n", True),
    ("no global, broken", "# EXPECT_IR_NO_GLOBAL: tally\n", False),
    ("a glob", "# EXPECT_IR_NO_GLOBAL: tal*\n", False),
    ("a pattern with the unit", "# EXPECT_IR_GLOBAL: test_ir_global_probe$tally\n", True),
    ("a pattern with the wrong unit", "# EXPECT_IR_GLOBAL: other$tally\n", False),
    ("a function is no global", "# EXPECT_IR_NO_GLOBAL: user_main\n", True),
]


@pytest.mark.parametrize("header, passes", [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_the_directive_decides_the_verdict(tmp_path, header, passes):
    result = _run(tmp_path, header)
    assert result.total_success is passes, detail(result)


def test_the_directive_parses(tmp_path):
    path = tmp_path / "test_ir_global_parse.sushi"
    path.write_text("# EXPECT_IR_NO_GLOBAL: helpers$TABLE\n"
                    "# EXPECT_IR_GLOBAL: .const.*\n\n" + PROGRAM, encoding="utf-8")
    assert parse_test_metadata(path).ir_global_expectations == [
        ("helpers$TABLE", False), (".const.*", True)]


@pytest.mark.parametrize("value", ["", "a b", "TABLE[1]"])
def test_a_value_that_is_not_one_pattern_is_refused(tmp_path, value):
    path = tmp_path / "test_ir_global_bad.sushi"
    path.write_text(f"# EXPECT_IR_NO_GLOBAL: {value}\n\n" + PROGRAM, encoding="utf-8")
    meta = parse_test_metadata(path)
    assert meta.ir_global_expectations == []
    assert meta.directive_errors


def test_only_a_definition_is_a_global():
    ir = ('@"helpers$TABLE" = internal unnamed_addr constant [2 x i32] [i32 1, i32 2]\n'
          '@".const.5ab6" = private unnamed_addr constant [2 x i32] [i32 1, i32 2]\n'
          "@plain = global i32 0\n"
          '@"other$count" = external global i32\n'
          'define i32 @"prog$f"(i32 %x) {\nstart:\n  ret i32 %x\n}\n')
    assert ir_globals(ir) == ["helpers$TABLE", ".const.5ab6", "plain"]
