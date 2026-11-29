"""Constants for runtime operations."""
from __future__ import annotations

# The console output descriptor. POSIX fixes it, so it is a constant rather than a
# lookup: a print statement writes to 1 (HANDLES.md, Phase 5).
STDOUT_FD = 1

# setvbuf's "no buffering" mode. It is 2 in the macOS header and in glibc alike,
# read from both rather than remembered.
IONBF = 2

FORMAT_STRINGS = {
    "i32": "%d",
    "i64": "%lld",
    "u32": "%u",
    "u64": "%llu",
    "str": "%s",
    "f32": "%g",
    "f64": "%g",
    "bool_true": "true",
    "bool_false": "false",
    "newline": "\n",
}
