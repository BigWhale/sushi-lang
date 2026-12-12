"""`TEST_ENV_UNSET: <NAME>` removes one variable from the environment of the binary (#1507).

The binary gets the environment of the shell that starts the runner. `TEST_ENV` can only
add or change a variable, so a variable that the developer exports (`NO_COLOR`, `TERM`)
can change the result of a fixture that does not name it. `TEST_ENV_UNSET` removes the
named variable, one for each line, from the run of the binary and from the leak re-run.
A name that the fixture also sets with `TEST_ENV` is a contradiction, and fails the fixture.
"""
from __future__ import annotations

import pytest

from _harness import PROJECT_ROOT, detail, run_single
import enhanced_test_runner
from run_tests import build_leakcheck
from test_metadata import parse_test_metadata

PROBE = "SUSHI_UNSET_PROBE"

PROGRAM = (
    "use <sys/env>\n\n"
    "fn main() i32:\n"
    f'    match getenv("{PROBE}"):\n'
    '        Maybe.Some(_) -> println("set")\n'
    '        Maybe.None -> println("not set")\n'
    "    return 0\n"
)
NOT_SET = '# EXPECT_STDOUT_EXACT: "not set\\n"\n'


def _fixture(tmp_path, header: str):
    path = tmp_path / "test_env_unset_probe.sushi"
    path.write_text(header + "\n" + PROGRAM, encoding="utf-8")
    return path


def test_the_directive_parses(tmp_path):
    meta = parse_test_metadata(_fixture(tmp_path, f"# TEST_ENV_UNSET: {PROBE}\n"
                                                  "# TEST_ENV_UNSET: NO_COLOR\n"))
    assert meta.directive_errors == []
    assert meta.test_env_unset == [PROBE, "NO_COLOR"]


@pytest.mark.parametrize("value", ["", "A B", "A=1", "1A", "NO-COLOR"])
def test_a_value_that_is_not_one_name_is_refused(tmp_path, value):
    meta = parse_test_metadata(_fixture(tmp_path, f"# TEST_ENV_UNSET: {value}\n"))
    assert any("TEST_ENV_UNSET" in e for e in meta.directive_errors), meta.directive_errors


def test_a_name_both_set_and_removed_is_refused(tmp_path):
    path = _fixture(tmp_path, f"# TEST_ENV: {PROBE}=1\n# TEST_ENV_UNSET: {PROBE}\n")
    meta = parse_test_metadata(path)
    assert any(PROBE in e for e in meta.directive_errors), meta.directive_errors
    assert not run_single(path).total_success


def test_an_exported_variable_reaches_the_binary_without_the_directive(tmp_path,
                                                                       monkeypatch):
    """The control: the environment of the shell reaches the binary."""
    monkeypatch.setenv(PROBE, "1")
    result = run_single(_fixture(tmp_path, NOT_SET))
    assert not result.total_success, detail(result)


def test_the_directive_removes_an_exported_variable(tmp_path, monkeypatch):
    monkeypatch.setenv(PROBE, "1")
    result = run_single(_fixture(tmp_path, NOT_SET + f"# TEST_ENV_UNSET: {PROBE}\n"))
    assert result.total_success, detail(result)


def test_the_directive_removes_the_variable_from_the_leak_re_run(tmp_path, monkeypatch):
    if enhanced_test_runner.leakcheck_platform() is None:
        pytest.skip("leak checking is not supported on this platform")
    assert build_leakcheck(PROJECT_ROOT), "the interposer must build"
    monkeypatch.setenv(PROBE, "1")
    seen: list[bool] = []
    real_popen = enhanced_test_runner.subprocess.Popen

    class _Popen(real_popen):
        def __init__(self, *args, **kwargs):
            argv = args[0] if args else kwargs.get("args")
            if isinstance(argv, list) and "test_env_unset_probe" in str(argv[0]):
                seen.append(PROBE in (kwargs.get("env") or {}))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(enhanced_test_runner.subprocess, "Popen", _Popen)
    result = run_single(_fixture(tmp_path, NOT_SET + f"# TEST_ENV_UNSET: {PROBE}\n"
                                           "# EXPECT_NO_LEAKS\n"))
    assert result.total_success, detail(result)
    assert seen == [False, False], seen
