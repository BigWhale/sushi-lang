"""The corpus runs in `trap` mode, and the compiler default is `wrap` (#1450).

The runner adds `--overflow=trap` to each build of a fixture: the build of the fixture,
the second build of a rebuild fixture and each library build. A build whose own flags
spell `--overflow` keeps its mode. `NO_OVERFLOW_FLAG` builds with no `--overflow` flag,
so that a fixture can prove the compiler default. A fixture that says `NO_OVERFLOW_FLAG`
and also spells `--overflow` is a directive error.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from _harness import detail, run_single
import enhanced_test_runner
from test_metadata import (CORPUS_OVERFLOW_FLAG, TestMetadata, parse_test_metadata,
                           with_corpus_overflow)

ADDS_ONE = ("fn add(i32 a, i32 b) i32:\n    return a + b\n\n"
            "fn main(string[] args) i32:\n"
            '    println("{add(2147483647, args.len() as i32)}")\n    return 0\n')
TRAPS = ('# EXPECT_RUNTIME_EXIT: 1\n# EXPECT_STDOUT_EXACT: ""\n'
         '# EXPECT_STDERR_CONTAINS: "RE2032"\n')
WRAPS = '# EXPECT_RUNTIME_EXIT: 0\n# EXPECT_STDOUT_EXACT: "-2147483648\\n"\n'
USES_LIB = 'use <lib/dep>\n\nfn main() i32:\n    println("{N}")\n    return 0\n'


def _fixture(tmp_path: Path, header: str, body: str = ADDS_ONE,
             dep: bool = False) -> Path:
    home = tmp_path / "fixture"
    home.mkdir()
    if dep:
        (home / "dep.sushi").write_text("public const i32 N = 1\n", encoding="utf-8")
    path = home / "test_overflow_probe.sushi"
    path.write_text(header + "\n" + body, encoding="utf-8")
    return path


@pytest.fixture
def builds(monkeypatch):
    """The argument list of each `sushic` that the runner starts."""
    seen: list[list[str]] = []
    real = enhanced_test_runner.TestRunner._sushic

    def record(self, args, *rest, **kwargs):
        seen.append(list(args))
        return real(self, args, *rest, **kwargs)

    monkeypatch.setattr(enhanced_test_runner.TestRunner, "_sushic", record)
    return seen


def _modes(args: list[str]) -> list[str]:
    return [token for token in args if token.startswith("--overflow")]


@pytest.mark.parametrize("flags, expected", [
    ([], [CORPUS_OVERFLOW_FLAG]),
    (["--no-verify"], ["--no-verify", CORPUS_OVERFLOW_FLAG]),
    (["--overflow=wrap"], ["--overflow=wrap"]),
    (["--overflow", "wrap"], ["--overflow", "wrap"]),
    (["--overflow=trap"], ["--overflow=trap"]),
])
def test_the_corpus_mode_joins_a_build_that_names_no_mode(flags, expected):
    assert with_corpus_overflow(TestMetadata(), flags) == expected


def test_no_overflow_flag_adds_nothing():
    metadata = TestMetadata(no_overflow_flag=True)
    assert with_corpus_overflow(metadata, ["--no-verify"]) == ["--no-verify"]


def test_the_directive_parses(tmp_path):
    meta = parse_test_metadata(_fixture(tmp_path, "# NO_OVERFLOW_FLAG\n" + WRAPS))
    assert meta.directive_errors == []
    assert meta.no_overflow_flag


@pytest.mark.parametrize("spelled", [
    "# COMPILER_FLAGS: --overflow=wrap\n",
    "# COMPILER_FLAGS: --overflow wrap\n",
    "# REBUILD_FLAGS: --overflow=wrap\n",
    "# LIB_FLAGS: --overflow=trap\n",
])
def test_no_overflow_flag_beside_a_spelled_mode_is_a_directive_error(tmp_path, spelled):
    meta = parse_test_metadata(_fixture(tmp_path, "# NO_OVERFLOW_FLAG\n" + spelled + WRAPS))
    assert any("NO_OVERFLOW_FLAG" in error for error in meta.directive_errors), meta


def test_a_fixture_builds_in_trap_mode(tmp_path, builds):
    result = run_single(_fixture(tmp_path, TRAPS))
    assert result.total_success, detail(result)
    assert [_modes(args) for args in builds] == [[CORPUS_OVERFLOW_FLAG]], builds


def test_a_fixture_keeps_the_mode_it_spells(tmp_path, builds):
    result = run_single(_fixture(tmp_path, "# COMPILER_FLAGS: --overflow=wrap\n" + WRAPS))
    assert result.total_success, detail(result)
    assert [_modes(args) for args in builds] == [["--overflow=wrap"]], builds


def test_no_overflow_flag_gets_the_compiler_default(tmp_path, builds):
    result = run_single(_fixture(tmp_path, "# NO_OVERFLOW_FLAG\n" + WRAPS))
    assert result.total_success, detail(result)
    assert [_modes(args) for args in builds] == [[]], builds


def test_a_library_build_builds_in_trap_mode(tmp_path, builds):
    result = run_single(_fixture(tmp_path, '# BUILD_LIB: dep.sushi\n'
                                 '# EXPECT_STDOUT_EXACT: "1\\n"\n', USES_LIB, dep=True))
    assert result.total_success, detail(result)
    assert [_modes(args) for args in builds] == [[CORPUS_OVERFLOW_FLAG]] * 2, builds


def test_a_contradiction_fails_the_fixture(tmp_path):
    result = run_single(_fixture(
        tmp_path, "# NO_OVERFLOW_FLAG\n# COMPILER_FLAGS: --overflow=wrap\n" + WRAPS))
    assert not result.total_success
    assert "NO_OVERFLOW_FLAG" in detail(result), detail(result)
