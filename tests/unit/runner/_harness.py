"""The shared harness of the runner tests: the paths, and one helper for each action.

`run_single` runs one fixture through the one runner, in this process. `run_tests` starts
the front end `tests/run_tests.py` as a subprocess, as a developer or CI does; the caller
gives every flag, `--skip-build` included, so the build that a test asks for is visible
at the call.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Mapping, Optional

TESTS_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = TESTS_DIR.parent
RUN_TESTS = TESTS_DIR / "run_tests.py"
ENHANCED = TESTS_DIR / "enhanced_test_runner.py"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
#: A `--filter` that selects ONE fixture and no other: `tests/runner_probe/one_fixture/` holds
#: the one fixture, so a fixture that another area adds cannot change the count.
ONE_FIXTURE = "runner_probe/one_fixture/"

# tests/ is not a package; the harness modules import each other flat.
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import enhanced_test_runner  # noqa: E402


def run_single(path: Path, opt_level: Optional[str] = None, tests_dir: Path = TESTS_DIR):
    """Run one fixture through `TestRunner.run_single_test` and give its result.
    `opt_level` is the `--opt` level of the run, and `tests_dir` stands for `tests/`."""
    with enhanced_test_runner.TestRunner(tests_dir, project_root=PROJECT_ROOT,
                                         opt_level=opt_level) as runner:
        return runner.run_single_test(path)


def detail(result) -> str:
    """The two messages of a result, for an assertion message."""
    return f"{result.compilation_message}\n{result.runtime_message}"


def run_tests(*flags: str, env: Optional[Mapping[str, str]] = None,
              timeout: int = 900) -> subprocess.CompletedProcess:
    """Start `tests/run_tests.py` with `flags` in the checkout and capture its output."""
    return subprocess.run(
        [sys.executable, str(RUN_TESTS), *flags],
        cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=timeout,
        env=dict(os.environ if env is None else env),
    )
