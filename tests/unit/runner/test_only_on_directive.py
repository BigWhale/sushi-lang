"""`ONLY_ON: linux` or `ONLY_ON: macos` runs a fixture on that platform only.

Some behaviour exists on one platform only: macOS APFS refuses a file name that is not
UTF-8 (Errno 92), so a fixture about such a directory entry can run on Linux only. On
another platform the fixture is NOT APPLICABLE: not a pass and not a fail. The summary and
the JSON report give the count. A run whose selected fixtures are ALL not applicable
asserted nothing, so it fails as a run that selects no fixture does (#765). On its own
platform the directive changes no check of the fixture.
"""
from __future__ import annotations

import json
import shutil
import sys

import pytest

from _harness import PROJECT_ROOT, TESTS_DIR, detail, run_single
import enhanced_test_runner
from enhanced_test_runner import golden_seed_gate
from test_metadata import parse_test_metadata

HERE = "macos" if sys.platform == "darwin" else "linux"
OTHER = "linux" if HERE == "macos" else "macos"

EXITS_0 = "fn main() i32:\n    return 0\n"


def _write(directory, name: str, header: str, body: str = EXITS_0):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(header + "\n" + body, encoding="utf-8")
    return path


def test_a_fixture_for_another_platform_is_not_applicable(tmp_path):
    path = _write(tmp_path, "test_elsewhere.sushi",
                  f"# ONLY_ON: {OTHER}\n# EXPECT_RUNTIME_EXIT: 9\n")
    result = run_single(path)
    assert result.not_applicable, detail(result)
    assert not result.total_success, "a fixture that did not run is not a pass"


def test_a_fixture_for_this_platform_is_checked_in_full(tmp_path):
    broken = run_single(_write(tmp_path, "test_here_broken.sushi",
                               f"# ONLY_ON: {HERE}\n# EXPECT_RUNTIME_EXIT: 9\n"))
    assert not broken.not_applicable
    assert not broken.total_success, detail(broken)
    held = run_single(_write(tmp_path, "test_here_held.sushi",
                             f"# ONLY_ON: {HERE}\n# EXPECT_RUNTIME_EXIT: 0\n"))
    assert not held.not_applicable
    assert held.total_success, detail(held)


def test_an_unknown_platform_fails_the_fixture(tmp_path):
    path = _write(tmp_path, "test_nowhere.sushi", "# ONLY_ON: plan9\n")
    assert parse_test_metadata(path).directive_errors
    result = run_single(path)
    assert not result.not_applicable
    assert not result.total_success, detail(result)


def test_the_compile_only_phase_honours_it_too(tmp_path):
    path = _write(tmp_path, "test_warn_elsewhere.sushi",
                  f"# ONLY_ON: {OTHER}\n# EXPECT_ERROR_CODE: CW9999\n")
    with enhanced_test_runner.TestRunner(TESTS_DIR) as runner:
        result = runner.compile_single_test(path)
    assert result.not_applicable, detail(result)


def test_the_summary_counts_it_apart(tmp_path, capsys):
    fixtures = tmp_path / "fixtures"
    _write(fixtures, "test_elsewhere_leaks.sushi",
           f"# ONLY_ON: {OTHER}\n# EXPECT_NO_LEAKS\n# EXPECT_RUNTIME_EXIT: 9\n")
    _write(fixtures, "test_here.sushi", "# EXPECT_RUNTIME_EXIT: 0\n")
    with enhanced_test_runner.TestRunner(fixtures, project_root=PROJECT_ROOT,
                                         parallel_jobs=1) as runner:
        results = runner.run_all_tests()
    output = capsys.readouterr().out
    assert len(results) == 2
    assert not runner.all_not_applicable
    assert runner.leaks_checked == [] and runner.leaks_skipped == [], (
        "a fixture that did not run neither checked nor skipped a leak assertion")
    assert "Total tests: 2" in output, output
    assert "Passed: 1" in output, output
    assert "Not applicable: 1" in output, output
    assert "test_elsewhere_leaks.sushi" in output, output
    assert "All tests passed" in output, output


@pytest.fixture
def staged(request):
    """Fixtures inside the corpus, so `--filter` can select them and nothing else."""
    marker = f"only_on_tmp_{request.node.name}"
    home = TESTS_DIR / marker
    home.mkdir()
    try:
        yield marker, home
    finally:
        shutil.rmtree(home, ignore_errors=True)


def _main(monkeypatch, marker: str, *extra: str) -> int:
    monkeypatch.setattr(sys, "argv", ["enhanced_test_runner.py", "--skip-build",
                                      "--filter", marker, *extra])
    return enhanced_test_runner.main()


def test_a_run_of_only_not_applicable_fixtures_fails(staged, monkeypatch, capsys):
    marker, home = staged
    _write(home, "test_only_on_lone.sushi", f"# ONLY_ON: {OTHER}\n")
    exit_code = _main(monkeypatch, marker)
    output = capsys.readouterr().out
    assert exit_code == 1, "a run that ran no fixture reported success\n" + output
    assert "All tests passed" not in output, output
    assert "not applicable" in output.lower(), output


def test_the_json_report_counts_it(staged, monkeypatch, capsys):
    marker, home = staged
    _write(home, "test_only_on_json_away.sushi", f"# ONLY_ON: {OTHER}\n")
    _write(home, "test_only_on_json_here.sushi", "# EXPECT_RUNTIME_EXIT: 0\n")
    exit_code = _main(monkeypatch, marker, "--json")
    report = json.loads(capsys.readouterr().out)
    assert exit_code == 0, report
    assert report["total_tests"] == 2, report
    assert report["passed"] == 1 and report["failed"] == 0, report
    assert report["not_applicable"] == 1, report
    assert [entry["name"] for entry in report["not_applicable_tests"]] == [
        f"{marker}/test_only_on_json_away.sushi"], report
    assert report["all_not_applicable"] is False, report


def test_the_golden_seed_gate_steps_over_it(tmp_path):
    """Its dump is not compared here: the golden file does not even exist."""
    path = _write(tmp_path, "test_golden_elsewhere.sushi",
                  f"# ONLY_ON: {OTHER}\n# EXPECT_DUMP_SHIR: missing.shir\n")
    result = golden_seed_gate(tmp_path, [path], jobs=1, project_root=PROJECT_ROOT)
    assert result.passed, result.report()
    assert not result.ran, result.report()
