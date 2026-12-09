"""`--opt LEVEL` sets the optimization level of a run (#1403).

The runner adds `--opt=LEVEL` to each build of a fixture whose own flags do not spell
`--opt`: the build of the fixture, the second build of a rebuild fixture and each library
build. A fixture that spells `--opt` keeps its level. `NO_OPT_FLAG` builds with no `--opt`
flag, so the fixture stays at the compiler default; beside a spelled `--opt` it is a
directive error. When the level of the run is not the compiler default, a fixture that pins
the IR of a named function (`EXPECT_IR_HOLDS`, `EXPECT_IR_LACKS`, `EXPECT_IR_FUNCTION`) at
its own level is NOT APPLICABLE: the inliner can remove that function.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from _harness import TESTS_DIR, detail, run_single, run_tests
import enhanced_test_runner
from sushi_lang.compiler.options import DEFAULT_OPT_LEVEL
from test_metadata import (CORPUS_OVERFLOW_FLAG, TestMetadata, parse_test_metadata,
                           with_runner_flags)

PRINTS = ("fn seven() i32:\n    return 7\n\n"
          "fn main() i32:\n    println(seven())\n    return 0\n")
OUT = '# EXPECT_STDOUT_EXACT: "7\\n"\n'
USES_LIB = 'use <lib/dep>\n\nfn main() i32:\n    println("{N}")\n    return 0\n'
FORCED = "--opt=O2"

IR_PINS = [
    "# EXPECT_IR_HOLDS: seven ret i32\n",
    "# EXPECT_IR_LACKS: seven ret i32 8\n",
    "# EXPECT_IR_FUNCTION: seven\n",
]


def _fixture(tmp_path: Path, header: str, body: str = PRINTS,
             dep: bool = False) -> Path:
    home = tmp_path / "fixture"
    home.mkdir()
    if dep:
        (home / "dep.sushi").write_text("public const i32 N = 1\n", encoding="utf-8")
    path = home / "test_opt_probe.sushi"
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


def _levels(args: list[str]) -> list[str]:
    return [token for i, token in enumerate(args)
            if token.startswith("--opt") or (i and args[i - 1] == "--opt")]


@pytest.mark.parametrize("flags, level, expected", [
    ([], None, [CORPUS_OVERFLOW_FLAG]),
    ([], "O2", [CORPUS_OVERFLOW_FLAG, FORCED]),
    (["--no-verify"], "O3", ["--no-verify", CORPUS_OVERFLOW_FLAG, "--opt=O3"]),
    (["--opt", "none"], "O2", ["--opt", "none", CORPUS_OVERFLOW_FLAG]),
    (["--opt=none"], "O2", ["--opt=none", CORPUS_OVERFLOW_FLAG]),
    (["--overflow=wrap"], "O2", ["--overflow=wrap", FORCED]),
])
def test_the_run_level_joins_a_build_that_names_no_level(flags, level, expected):
    assert with_runner_flags(TestMetadata(), flags, level) == expected


def test_no_opt_flag_adds_no_level():
    metadata = TestMetadata(no_opt_flag=True)
    assert with_runner_flags(metadata, [], "O2") == [CORPUS_OVERFLOW_FLAG]


def test_the_directive_parses(tmp_path):
    meta = parse_test_metadata(_fixture(tmp_path, "# NO_OPT_FLAG\n" + OUT))
    assert meta.directive_errors == []
    assert meta.no_opt_flag


@pytest.mark.parametrize("spelled", [
    "# COMPILER_FLAGS: --opt=O2\n",
    "# COMPILER_FLAGS: --opt O2\n",
    "# REBUILD_FLAGS: --opt=none\n",
    "# LIB_FLAGS: --opt=O3\n",
])
def test_no_opt_flag_beside_a_spelled_level_is_a_directive_error(tmp_path, spelled):
    meta = parse_test_metadata(_fixture(tmp_path, "# NO_OPT_FLAG\n" + spelled + OUT))
    assert any("NO_OPT_FLAG" in error for error in meta.directive_errors), meta


def test_a_run_with_no_level_adds_no_flag(tmp_path, builds):
    result = run_single(_fixture(tmp_path, OUT), None)
    assert result.total_success, detail(result)
    assert [_levels(args) for args in builds] == [[]], builds


def test_a_fixture_builds_at_the_run_level(tmp_path, builds):
    result = run_single(_fixture(tmp_path, OUT), "O2")
    assert result.total_success, detail(result)
    assert [_levels(args) for args in builds] == [[FORCED]], builds


def test_a_fixture_keeps_the_level_it_spells(tmp_path, builds):
    result = run_single(_fixture(tmp_path, "# COMPILER_FLAGS: --opt none\n" + OUT), "O2")
    assert result.total_success, detail(result)
    assert [_levels(args) for args in builds] == [["--opt", "none"]], builds


def test_no_opt_flag_keeps_the_compiler_default(tmp_path, builds):
    result = run_single(_fixture(tmp_path, "# NO_OPT_FLAG\n" + OUT), "O2")
    assert result.total_success, detail(result)
    assert [_levels(args) for args in builds] == [[]], builds


def test_a_library_build_builds_at_the_run_level(tmp_path, builds):
    result = run_single(_fixture(tmp_path, '# BUILD_LIB: dep.sushi\n'
                              '# EXPECT_STDOUT_EXACT: "1\\n"\n', USES_LIB, dep=True), "O2")
    assert result.total_success, detail(result)
    assert [_levels(args) for args in builds] == [[FORCED]] * 2, builds


def test_a_contradiction_fails_the_fixture(tmp_path):
    result = run_single(_fixture(tmp_path, "# NO_OPT_FLAG\n# COMPILER_FLAGS: --opt=O2\n" + OUT),
                     "O2")
    assert not result.total_success
    assert not result.not_applicable
    assert "NO_OPT_FLAG" in detail(result), detail(result)


@pytest.mark.parametrize("pin", IR_PINS, ids=["holds", "lacks", "function"])
def test_an_ir_pin_is_not_applicable_at_another_level(tmp_path, builds, pin):
    result = run_single(_fixture(tmp_path, OUT + pin), "O2")
    assert result.not_applicable, detail(result)
    assert not result.total_success, "a fixture that did not run is not a pass"
    assert "--opt" in result.compilation_message, result.compilation_message
    assert builds == [], "a fixture that is not applicable compiles nothing"


@pytest.mark.parametrize("pin", IR_PINS, ids=["holds", "lacks", "function"])
def test_an_ir_pin_runs_at_the_default_level(tmp_path, pin):
    result = run_single(_fixture(tmp_path, OUT + pin), DEFAULT_OPT_LEVEL)
    assert not result.not_applicable
    assert result.total_success, detail(result)


@pytest.mark.parametrize("own", ["# COMPILER_FLAGS: --opt none\n", "# NO_OPT_FLAG\n"],
                         ids=["own level", "no opt flag"])
def test_an_ir_pin_at_its_own_level_runs(tmp_path, own):
    result = run_single(_fixture(tmp_path, OUT + own + IR_PINS[0]), "O2")
    assert not result.not_applicable
    assert result.total_success, detail(result)


def test_an_absent_function_is_not_level_bound(tmp_path):
    """Inlining removes a function and never adds one, so the pin holds at each level."""
    result = run_single(_fixture(tmp_path, OUT + "# EXPECT_IR_NO_FUNCTION: eight\n"), "O2")
    assert not result.not_applicable
    assert result.total_success, detail(result)


def test_the_compile_only_phase_honours_the_level(tmp_path):
    path = _fixture(tmp_path, OUT + IR_PINS[0])
    path = path.rename(path.with_name("test_warn_opt_probe.sushi"))
    with enhanced_test_runner.TestRunner(TESTS_DIR, opt_level="O2") as runner:
        result = runner.compile_single_test(path)
    assert result.not_applicable, detail(result)


@pytest.fixture
def staged(request):
    """Fixtures inside the corpus, so `--filter` can select them and nothing else."""
    marker = f"opt_level_tmp_{request.node.name}"
    home = TESTS_DIR / marker
    home.mkdir()
    try:
        yield marker, home
    finally:
        shutil.rmtree(home, ignore_errors=True)


def test_the_front_end_runs_at_the_level(staged):
    marker, home = staged
    (home / "test_opt_level_pin.sushi").write_text(OUT + IR_PINS[2] + "\n" + PRINTS,
                                                    encoding="utf-8")
    (home / "test_opt_level_plain.sushi").write_text(OUT + "\n" + PRINTS, encoding="utf-8")
    done = run_tests("--skip-build", "--opt", "O2", "--json", "--filter", marker)
    report = json.loads(done.stdout)
    assert done.returncode == 0, report
    assert report["passed"] == 1 and report["failed"] == 0, report
    assert report["not_applicable"] == 1, report
    assert [entry["name"] for entry in report["not_applicable_tests"]] == [
        f"{marker}/test_opt_level_pin.sushi"], report


def test_the_summary_gives_the_reason(staged, monkeypatch, capsys):
    marker, home = staged
    (home / "test_opt_level_sum_pin.sushi").write_text(OUT + IR_PINS[0] + "\n" + PRINTS,
                                                        encoding="utf-8")
    (home / "test_opt_level_sum_plain.sushi").write_text(OUT + "\n" + PRINTS,
                                                          encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["enhanced_test_runner.py", "--skip-build",
                                      "--opt", "O2", "--filter", marker])
    exit_code = enhanced_test_runner.main()
    output = capsys.readouterr().out
    assert exit_code == 0, output
    assert "Not applicable: 1" in output, output
    assert "--opt O2" in output, output
    assert "test_opt_level_sum_pin.sushi" in output, output


@pytest.mark.parametrize("module", [enhanced_test_runner, "run_tests"])
def test_an_unknown_level_is_refused(module):
    if module == "run_tests":
        done = run_tests("--skip-build", "--opt", "O9", "--filter", "zzz_no_such_area")
        assert done.returncode == 2, done.stdout + done.stderr
        assert "--opt" in done.stderr, done.stderr
        return
    with pytest.raises(SystemExit):
        module.build_parser().parse_args(["--opt", "O9"])
