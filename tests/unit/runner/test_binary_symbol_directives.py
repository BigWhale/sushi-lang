"""`EXPECT_BINARY_SYMBOL:` and `EXPECT_BINARY_NO_SYMBOL:`, the directives that read which
symbols the linked binary defines.

The value is the glob pattern of `EXPECT_IR_FUNCTION`, with the same stem rule: a pattern
with no `$` reads the text after the last `$` of a symbol. The runner reads the defined
symbols of the binary with `nm` and removes the one leading `_` of a macOS symbol. Each
directive is run red and green through the real runner.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from _harness import detail, run_single
from enhanced_test_runner import binary_symbols
from test_metadata import parse_test_metadata

# The program calls `gcd` of `<math/int>`, and no `lcm`.
GCD = (
    "fn main() i32:\n"
    "    let i32 a = 12\n"
    '    println("{a.gcd(8)}")\n'
    "    return 0\n"
)
OUT = '# EXPECT_STDOUT_EXACT: "4\\n"\n'


def _run(tmp_path: Path, header: str):
    path = tmp_path / "test_binary_symbol_gcd.sushi"
    path.write_text(OUT + header + "\n" + GCD, encoding="utf-8")
    return run_single(path)


CASES = [
    # (id, header, passes)
    ("symbol, held", "# EXPECT_BINARY_SYMBOL: i32_gcd\n", True),
    ("symbol, broken", "# EXPECT_BINARY_SYMBOL: i32_no_such_method\n", False),
    ("no symbol, broken", "# EXPECT_BINARY_NO_SYMBOL: i32_gcd\n", False),
    ("a pattern with the unit", "# EXPECT_BINARY_SYMBOL: math$int$i32_gcd\n", True),
    ("the entry point", "# EXPECT_BINARY_SYMBOL: main\n", True),
]


@pytest.mark.parametrize("header, passes", [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_the_directive_decides_the_verdict(tmp_path, header, passes):
    result = _run(tmp_path, header)
    assert result.total_success is passes, detail(result)


@pytest.mark.xfail(strict=True, reason="the link does not strip yet")
def test_an_unused_method_is_not_in_the_binary(tmp_path):
    result = _run(tmp_path, "# EXPECT_BINARY_NO_SYMBOL: i32_lcm\n")
    assert result.total_success, detail(result)


def test_the_directive_parses(tmp_path):
    path = tmp_path / "test_binary_symbol_parse.sushi"
    path.write_text("# EXPECT_BINARY_NO_SYMBOL: i32_lcm\n"
                    "# EXPECT_BINARY_SYMBOL: i32_gcd\n\n" + GCD, encoding="utf-8")
    assert parse_test_metadata(path).binary_symbol_expectations == [
        ("i32_lcm", False), ("i32_gcd", True)]


@pytest.mark.parametrize("value", ["", "a b", "i32.gcd()"])
def test_a_value_that_is_not_one_pattern_is_refused(tmp_path, value):
    path = tmp_path / "test_binary_symbol_bad.sushi"
    path.write_text(f"# EXPECT_BINARY_NO_SYMBOL: {value}\n\n" + GCD, encoding="utf-8")
    meta = parse_test_metadata(path)
    assert meta.binary_symbol_expectations == []
    assert meta.directive_errors


def test_the_symbols_drop_the_macos_underscore_once():
    listing = ("0000000100001aa4 T _math$int$i32_gcd\n"
               "0000000100000f00 T __main_helper\n"
               "                 U _printf\n")
    assert binary_symbols(listing, macos=True) == ["math$int$i32_gcd", "_main_helper"]
    assert binary_symbols("0000000000001139 T math$int$i32_gcd\n", macos=False) == [
        "math$int$i32_gcd"]
