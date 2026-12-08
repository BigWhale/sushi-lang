"""A `CMD_ARGS` argument and a `TEST_ENV` value reach the binary as the exact bytes.

A fixture about outside bytes that are not UTF-8 (argv, the environment) needs a way to
write them, and the directive block must stay UTF-8. So in a `CMD_ARGS` argument and in a
`TEST_ENV` value, `\\xNN` is the byte NN and `\\\\` is one backslash. Any other backslash
stays as written. The runner splits `CMD_ARGS` on white space BEFORE it reads an escape,
so `\\x20` is a space inside one argument.

The runner gives the binary a `str` that `os.fsencode` turns into the exact bytes, so the
check records the argv and the environment of each start of the binary, the leak re-run
included, and reads them as bytes.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from _harness import PROJECT_ROOT, detail, run_single
import enhanced_test_runner
from run_tests import build_leakcheck
from test_metadata import parse_test_metadata

PROBE = "SUSHI_BYTES_PROBE"

HEADER = (
    "# CMD_ARGS: a\\x20b \\x41\\\\ c\\xffd\n"
    f"# TEST_ENV: {PROBE}=x\\xfey\n"
    '# EXPECT_STDOUT_EXACT: "4\\na b\\n2\\n"\n'
)

PROGRAM = (
    "fn main(string[] args) i32:\n"
    '    println("{args.len()}")\n'
    "    match args.get(1):\n"
    "        Maybe.Some(word) -> println(word)\n"
    "        Maybe.None -> return 1\n"
    "    match args.get(2):\n"
    '        Maybe.Some(word) -> println("{word.size()}")\n'
    "        Maybe.None -> return 2\n"
    "    return 0\n"
)

ARGS = [b"a b", b"A\\", b"c\xffd"]
VALUE = b"x\xfey"


def _fixture(tmp_path, header: str = HEADER):
    path = tmp_path / "test_bytes_probe.sushi"
    path.write_text(header + "\n" + PROGRAM, encoding="utf-8")
    return path


@pytest.fixture
def starts(monkeypatch):
    """Each start of a fixture binary, as (argv bytes, value of the probe as bytes)."""
    seen: list[tuple[list[bytes], bytes]] = []

    def _record(args, kwargs):
        env = kwargs.get("env") or {}
        if PROBE in env:
            seen.append(([os.fsencode(a) for a in args[0][1:]], os.fsencode(env[PROBE])))

    real_popen = subprocess.Popen

    # `subprocess.run` starts its process through `subprocess.Popen`, so this one class
    # sees the run of the binary and the leak re-run.
    class _Popen(real_popen):
        def __init__(self, *args, **kwargs):
            _record(args, kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(enhanced_test_runner.subprocess, "Popen", _Popen)
    return seen


def test_the_escapes_give_the_exact_bytes(tmp_path):
    meta = parse_test_metadata(_fixture(tmp_path))
    assert meta.directive_errors == []
    assert [os.fsencode(a) for a in meta.cmd_args] == ARGS
    assert os.fsencode(meta.test_env[PROBE]) == VALUE


def test_the_binary_gets_the_exact_bytes(tmp_path, starts):
    result = run_single(_fixture(tmp_path))
    assert result.total_success, detail(result)
    assert starts == [(ARGS, VALUE)], starts


def test_the_leak_re_run_gets_the_same_bytes(tmp_path, starts):
    if enhanced_test_runner.leakcheck_platform() is None:
        pytest.skip("leak checking is not supported on this platform")
    assert build_leakcheck(PROJECT_ROOT), "the interposer must build"
    result = run_single(_fixture(tmp_path, HEADER + "# EXPECT_NO_LEAKS\n"))
    assert result.total_success, detail(result)
    assert starts == [(ARGS, VALUE), (ARGS, VALUE)], starts


@pytest.mark.parametrize("written, read", [
    ("plain", b"plain"),
    ("C:\\dir", b"C:\\dir"),
    ("\\n", b"\\n"),
    ("\\\\x41", b"\\x41"),
    ("\\x41\\x42", b"AB"),
    ("\\xc3\\xa9", "\u00e9".encode()),
    ("\u00e9", "\u00e9".encode()),
    ("end\\", b"end\\"),
])
def test_another_backslash_stays_as_written(tmp_path, written, read):
    meta = parse_test_metadata(_fixture(tmp_path, f"# CMD_ARGS: {written}\n"
                                                  f"# TEST_ENV: {PROBE}={written}\n"))
    assert [os.fsencode(a) for a in meta.cmd_args] == [read]
    assert os.fsencode(meta.test_env[PROBE]) == read


def test_a_plain_cmd_args_line_splits_on_white_space(tmp_path):
    meta = parse_test_metadata(_fixture(tmp_path, "# CMD_ARGS: Thanks for  all\tthe fish\n"))
    assert meta.cmd_args == ["Thanks", "for", "all", "the", "fish"]


@pytest.mark.parametrize("written", ["\\x4", "\\xg0", "end\\x", "\\x00", "a\\x00b"])
@pytest.mark.parametrize("directive", ["CMD_ARGS", "TEST_ENV"])
def test_a_bad_byte_escape_fails_the_fixture(tmp_path, directive, written):
    """`\\x` with no two hex digits is a typo, and a NUL byte cannot reach argv or env."""
    line = written if directive == "CMD_ARGS" else f"{PROBE}={written}"
    path = _fixture(tmp_path, f"# {directive}: {line}\n")
    meta = parse_test_metadata(path)
    assert any(directive in error and "\\x" in error for error in meta.directive_errors), (
        meta.directive_errors)
    result = run_single(path)
    assert not result.total_success, detail(result)
    assert directive in result.compilation_message, detail(result)
