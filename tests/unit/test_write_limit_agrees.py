"""The most bytes of one `write`, `pwrite` or `send` call is one value in three places.

macOS refuses a count above 2147483647, so `print` and the stdlib give at most 1 GiB to
one call. The runtime of `print` (`_WRITE_PART`, `backend/runtime/formatting.py`),
`io/files` (`WRITE_MAX`) and `net/socket` (`SEND_MAX`) each hold the limit. `net/socket`
does not import `io/files` for one constant, so this gate keeps the three values equal.
The gate reads the source files as text; it does not run the compiler.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"
PYTHON_LIMIT = (ROOT / "backend/runtime/formatting.py", r"^_WRITE_PART = 1 << (\d+)$")
SUSHI_LIMITS = (
    (ROOT / "sushi_stdlib/src_sushi/io/files.sushi", r"^const i64 WRITE_MAX = (\d+)$"),
    (ROOT / "sushi_stdlib/src_sushi/net/socket.sushi", r"^const i64 SEND_MAX = (\d+)$"),
)


def _one_match(path: Path, pattern: str) -> int:
    found = re.findall(pattern, path.read_text(), flags=re.MULTILINE)
    assert len(found) == 1, f"{path}: expected one match of {pattern!r}, found {len(found)}"
    return int(found[0])


def test_the_three_write_limits_are_equal():
    python_path, python_pattern = PYTHON_LIMIT
    limit = 1 << _one_match(python_path, python_pattern)
    for path, pattern in SUSHI_LIMITS:
        assert _one_match(path, pattern) == limit, (
            f"{path.name}: the limit is not {limit}, the value of `_WRITE_PART`")
