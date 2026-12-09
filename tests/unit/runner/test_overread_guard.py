"""The guard mode of the leak interposer and `EXPECT_NO_OVERREAD` (#1399).

A normal heap block has mapped memory after its end, so a read one byte past the end gives
a wrong byte and the program continues. In the guard mode the interposer puts each tracked
block at the end of its last page and makes the next page `PROT_NONE`. The runner turns the
mode on for a fixture with `EXPECT_NO_OVERREAD`, and a crash in the mode is a failure.

The Sushi program reads the heap buffer of a `u8[]` through a C function, because Sushi code
cannot index outside a buffer. The C cases test the interposer itself.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _harness import PROJECT_ROOT, TESTS_DIR, FIXTURES_DIR, run_single, detail
import enhanced_test_runner
from run_tests import build_leakcheck, leakcheck_lib_path
from test_metadata import parse_test_metadata, should_run_runtime_test

IS_DARWIN = sys.platform == "darwin"
GUARD_ENV = "SUSHI_LEAKCHECK_GUARD"
LIMIT_ENV = "SUSHI_LEAKCHECK_GUARD_LIMIT"
GUARD_TEXT = "outside a heap block"
PROBE = FIXTURES_DIR / "leakcheck" / "guard_probe.c"
STALE = FIXTURES_DIR / "leakcheck" / "stale_report.c"

# The buffer has exactly 16 bytes: a dynamic array gets a capacity of 16 for 16 elements.
READS_PAST = """\
unsafe external "C" as libc because "a read of the heap buffer of an array":
    fn memchr(peek u8[] buf, i32 c, i64 n) Maybe@(ptr) = "memchr"

fn main() i32:
    let u8[] buf = from([7; 16])
    let i64 n = buf.len() as i64{extra}
    match libc.memchr(peek buf, 99, n):
        Maybe.Some(_) -> println("found")
        Maybe.None() -> println("none")
    return 0
"""
HEADER = '# EXPECT_NO_OVERREAD: true\n# EXPECT_STDOUT_CONTAINS: "none"\n'


@pytest.fixture(scope="module")
def interposer() -> Path:
    if enhanced_test_runner.leakcheck_platform() is None:
        pytest.skip("leak checking is not supported on this platform")
    assert build_leakcheck(PROJECT_ROOT), "the interposer must build"
    return leakcheck_lib_path(PROJECT_ROOT)


@pytest.fixture(scope="module")
def probe(interposer, tmp_path_factory) -> Path:
    """Compiled at -O0, so that the compiler keeps each access."""
    out = tmp_path_factory.mktemp("guard") / "guard_probe"
    done = subprocess.run(["cc", "-O0", "-o", str(out), str(PROBE)],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return out


def _run_fixture(tmp_path: Path, extra: str):
    path = tmp_path / "test_overread_probe.sushi"
    path.write_text(HEADER + "\n" + READS_PAST.format(extra=extra), encoding="utf-8")
    return run_single(path)


def _guarded(probe: Path, interposer: Path, mode: str, *args: str, guard: bool = True,
             limit: int = 0) -> subprocess.CompletedProcess:
    key = "DYLD_INSERT_LIBRARIES" if IS_DARWIN else "LD_PRELOAD"
    env = {**os.environ, key: str(interposer)}
    env.pop(GUARD_ENV, None)
    env.pop(LIMIT_ENV, None)
    if guard:
        env[GUARD_ENV] = "1"
    if limit:
        env[LIMIT_ENV] = str(limit)
    return subprocess.run([str(probe), mode, *args], capture_output=True, text=True,
                          timeout=60, env=env)


def test_a_read_past_the_end_fails_in_the_guard_mode(tmp_path, interposer):
    result = _run_fixture(tmp_path, "\n    n := n + 1")
    assert not result.total_success, detail(result)
    assert "guard mode" in result.runtime_message, detail(result)
    assert GUARD_TEXT in result.runtime_message, detail(result)


def test_a_read_in_bounds_passes_in_the_guard_mode(tmp_path, interposer):
    result = _run_fixture(tmp_path, "")
    assert result.total_success, detail(result)
    assert "Overread check" in result.runtime_message, detail(result)


def test_the_directive_alone_starts_the_interposer_run(tmp_path):
    path = tmp_path / "test_overread_parse.sushi"
    path.write_text(HEADER + "\n" + READS_PAST.format(extra=""), encoding="utf-8")
    metadata = parse_test_metadata(path)
    assert metadata.expect_no_overread is True
    assert not metadata.directive_errors, metadata.directive_errors
    assert should_run_runtime_test(path, metadata)


@pytest.mark.parametrize("mode", ["overread", "overwrite"])
def test_one_byte_past_a_block_is_a_signal(probe, interposer, mode):
    assert _guarded(probe, interposer, mode, guard=False).returncode == 0, (
        "the control: without the guard mode the access goes unseen")
    done = _guarded(probe, interposer, mode)
    assert done.returncode < 0, done
    assert -done.returncode in (11, 10), done


def test_the_guard_mode_says_so_in_the_report(probe, interposer):
    assert "guard=1" in _guarded(probe, interposer, "inbounds").stderr
    assert "guard=0" in _guarded(probe, interposer, "inbounds", guard=False).stderr


def test_an_access_in_bounds_and_a_zero_size_block_pass(probe, interposer):
    done = _guarded(probe, interposer, "inbounds")
    assert done.returncode == 0, done
    assert "leaked=0 blocks=0 double_frees=0" in done.stderr, done.stderr


def test_the_leak_count_stays_correct(probe, interposer):
    done = _guarded(probe, interposer, "leak")
    assert done.returncode == 0, done
    assert "leaked=13 blocks=1 double_frees=0 over_freed=0" in done.stderr, done.stderr


def test_a_double_free_is_still_reported(probe, interposer):
    done = _guarded(probe, interposer, "double")
    assert "SUSHI_LEAKCHECK: DOUBLE_FREE" in done.stderr, done.stderr
    assert "double_frees=1" in done.stderr, done.stderr


def test_realloc_copies_the_smaller_size(probe, interposer):
    done = _guarded(probe, interposer, "realloc")
    assert done.returncode == 0, done
    assert "grown=1 shrunk=1" in done.stdout, done.stdout
    assert "leaked=0 blocks=0" in done.stderr, done.stderr


def test_calloc_zeroes_and_refuses_an_overflow(probe, interposer):
    done = _guarded(probe, interposer, "calloc")
    assert done.returncode == 0, done
    assert "zeroed=1 overflow_null=1" in done.stdout, done.stdout


def test_the_usable_size_of_a_guard_block_is_its_requested_size(probe, interposer):
    done = _guarded(probe, interposer, "size")
    assert done.returncode == 0, done
    assert "size=13" in done.stdout, done.stdout


def test_a_block_past_the_map_limit_is_a_counted_allocator_block(probe, interposer):
    """On Linux, vm.max_map_count stops mmap at about 32k live guard blocks. Past the
    limit, an allocation still succeeds and is still counted; it has no guard page. The
    limit variable gives the same path on macOS, which has no such limit."""
    done = _guarded(probe, interposer, "many", "300", limit=100)
    assert done.returncode == 0, done
    assert "got=300 of 300" in done.stdout, done.stdout
    assert "leaked=24 blocks=1 double_frees=0 over_freed=0" in done.stderr, done.stderr


def test_below_the_map_limit_the_last_block_is_guarded(probe, interposer):
    """The control: with no limit, the read past the last block gives a signal."""
    done = _guarded(probe, interposer, "many", "300")
    assert done.returncode < 0, done


@pytest.fixture
def stale_interposer(monkeypatch, tmp_path) -> Path:
    """A shim whose report line has no `guard=` field, as a build from before #1399."""
    if enhanced_test_runner.leakcheck_platform() is None:
        pytest.skip("leak checking is not supported on this platform")
    out = tmp_path / ("stale.dylib" if IS_DARWIN else "stale.so")
    cmd = (["cc", "-dynamiclib", "-o", str(out), str(STALE)] if IS_DARWIN else
           ["cc", "-shared", "-fPIC", "-o", str(out), str(STALE)])
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    monkeypatch.setattr(enhanced_test_runner, "leakcheck_lib_path", lambda root: out)
    return out


@pytest.fixture
def staged(request):
    """One fixture inside the corpus, so that `--filter` selects it and nothing else."""
    marker = f"overread_tmp_{request.node.name}"
    home = TESTS_DIR / marker
    home.mkdir()
    try:
        yield marker, home
    finally:
        shutil.rmtree(home, ignore_errors=True)


def test_a_stale_interposer_is_a_skip_that_fails_the_run(staged, stale_interposer,
                                                         monkeypatch, capsys):
    marker, home = staged
    (home / "test_overread_stale.sushi").write_text(
        HEADER + "\n" + READS_PAST.format(extra=""), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["enhanced_test_runner.py", "--skip-build",
                                      "--filter", marker])
    exit_code = enhanced_test_runner.main()
    output = capsys.readouterr().out

    assert exit_code == 1, "a run whose overread check was not evaluated passed\n" + output
    assert enhanced_test_runner.SKIP_NO_GUARD in output, output
