"""`PRELUDE: <path>` compiles the text of the fixture followed by the text of the prelude.

Fixtures that share helper declarations keep them in one file. The prelude comes last: a
`use` must stand before each declaration, and a line of a diagnostic is then the line of
the fixture. `tests/show_fixture.py` prints the program that the runner compiles.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from _harness import PROJECT_ROOT, TESTS_DIR, detail, run_single
import enhanced_test_runner
from test_metadata import collect_fixtures, parse_test_metadata

HELPER = 'fn helper() string:\n    return "Mostly Harmless".concat("")\n'
SECOND = 'fn second() string:\n    return "Don\'t Panic".concat("")\n'
USES_HELPER = "fn main() i32:\n    println(helper())\n    return 0\n"
OUT = '# EXPECT_STDOUT_EXACT: "Mostly Harmless\\n"\n'


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_the_fixture_calls_a_declaration_of_the_prelude(tmp_path):
    _write(tmp_path, "area/prelude.sushi", HELPER)
    path = _write(tmp_path, "area/deep/test_uses.sushi",
                  "# PRELUDE: area/prelude.sushi\n" + OUT + "\n" + USES_HELPER)
    result = run_single(path, tests_dir=tmp_path)
    assert result.total_success, detail(result)
    assert sorted(p.name for p in tmp_path.rglob("*")) == [
        "area", "deep", "prelude.sushi", "test_uses.sushi"], "the run wrote in the tree"


def test_two_preludes_join_in_written_order(tmp_path):
    _write(tmp_path, "one.sushi", HELPER)
    _write(tmp_path, "two.sushi", SECOND)
    path = _write(tmp_path, "test_two.sushi",
                  "# PRELUDE: one.sushi\n# PRELUDE: two.sushi\n"
                  '# EXPECT_STDOUT_EXACT: "Mostly Harmless\\nDon\'t Panic\\n"\n\n'
                  "fn main() i32:\n    println(helper())\n    println(second())\n"
                  "    return 0\n")
    assert parse_test_metadata(path).preludes == ["one.sushi", "two.sushi"]
    result = run_single(path, tests_dir=tmp_path)
    assert result.total_success, detail(result)


def test_a_diagnostic_names_the_fixture_and_its_line(tmp_path):
    _write(tmp_path, "prelude.sushi", HELPER)
    path = _write(tmp_path, "test_err_line.sushi",
                  "# PRELUDE: prelude.sushi\n# EXPECT_ERROR_CODES_EXACT: CE1001\n"
                  '# EXPECT_STDERR_CONTAINS: "test_err_line.sushi:6:13: error [CE1001]"\n\n'
                  "fn main() i32:\n    println(absent)\n    return 0\n")
    result = run_single(path, tests_dir=tmp_path)
    assert result.total_success, detail(result)


def test_the_directive_works_in_a_copy_of_the_directory(tmp_path):
    """RUN_IN_FIXTURE_DIR copies the directory; the copy holds the joined program."""
    _write(tmp_path, "prelude.sushi", HELPER)
    _write(tmp_path, "area/unit_beside.sushi",
           'public fn beside() string:\n    return "beside".concat("")\n')
    path = _write(tmp_path, "area/test_copy.sushi",
                  "# PRELUDE: prelude.sushi\n# RUN_IN_FIXTURE_DIR\n"
                  '# EXPECT_STDOUT_EXACT: "beside\\nMostly Harmless\\n"\n\n'
                  'use "unit_beside"\n\n'
                  "fn main() i32:\n    println(beside())\n    println(helper())\n"
                  "    return 0\n")
    result = run_single(path, tests_dir=tmp_path)
    assert result.total_success, detail(result)


def test_a_prelude_that_does_not_exist_fails_the_fixture(tmp_path):
    path = _write(tmp_path, "test_err_absent.sushi",
                  "# PRELUDE: area/absent.sushi\n# EXPECT_ERROR_CODES_EXACT: CE1001\n\n"
                  + USES_HELPER)
    result = run_single(path, tests_dir=tmp_path)
    assert not result.total_success
    assert "PRELUDE" in result.compilation_message, detail(result)
    assert "area/absent.sushi" in result.compilation_message, detail(result)


@pytest.mark.parametrize("value", ["", "../prelude.sushi", "/prelude.sushi", "prelude.txt",
                                   "test_prelude.sushi", "a.sushi b.sushi"])
def test_a_path_that_is_no_prelude_fails_the_fixture(tmp_path, value):
    path = _write(tmp_path, "test_bad.sushi", f"# PRELUDE: {value}\n\n" + USES_HELPER)
    errors = parse_test_metadata(path).directive_errors
    assert len(errors) == 1 and errors[0].startswith("PRELUDE takes"), errors
    assert not run_single(path, tests_dir=tmp_path).total_success


@pytest.mark.parametrize("again", ["prelude.sushi", "./prelude.sushi", "link.sushi"])
def test_one_prelude_may_stand_once(tmp_path, again):
    _write(tmp_path, "prelude.sushi", HELPER)
    (tmp_path / "link.sushi").symlink_to("prelude.sushi")
    path = _write(tmp_path, "test_err_twice.sushi",
                  f"# PRELUDE: prelude.sushi\n# PRELUDE: {again}\n\n" + USES_HELPER)
    result = run_single(path, tests_dir=tmp_path)
    assert not result.total_success
    assert "may stand once" in result.compilation_message, detail(result)


def test_a_prelude_is_not_a_fixture(tmp_path):
    _write(tmp_path, "prelude.sushi", HELPER)
    path = _write(tmp_path, "test_uses.sushi", "# PRELUDE: prelude.sushi\n\n" + USES_HELPER)
    assert collect_fixtures(tmp_path) == [path]


def _show(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TESTS_DIR / "show_fixture.py"), *args],
                          capture_output=True, text=True, timeout=60, cwd=PROJECT_ROOT)


def test_show_fixture_prints_the_program_that_the_runner_compiles(tmp_path, monkeypatch):
    _write(tmp_path, "prelude.sushi", HELPER)
    path = _write(tmp_path, "test_uses.sushi",
                  "# PRELUDE: prelude.sushi\n" + OUT + "\n" + USES_HELPER)
    compiled = []
    real = enhanced_test_runner.TestRunner._sushic

    def _record(self, args, *rest, **named):
        compiled.append(Path(args[0]).read_text(encoding="utf-8"))
        return real(self, args, *rest, **named)

    monkeypatch.setattr(enhanced_test_runner.TestRunner, "_sushic", _record)
    assert run_single(path, tests_dir=tmp_path).total_success
    shown = _show(str(path), "--tests-dir", str(tmp_path))
    assert shown.returncode == 0, shown.stderr
    assert [shown.stdout] == compiled
    assert shown.stdout.startswith("# PRELUDE:") and shown.stdout.endswith(HELPER)


def test_show_fixture_names_a_prelude_that_does_not_exist(tmp_path):
    path = _write(tmp_path, "test_uses.sushi", "# PRELUDE: absent.sushi\n\n" + USES_HELPER)
    shown = _show(str(path), "--tests-dir", str(tmp_path))
    assert shown.returncode == 2 and shown.stdout == ""
    assert "absent.sushi" in shown.stderr
