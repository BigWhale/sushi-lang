"""Instructions retired and peak resident size of one run of a command.

macOS: one `/usr/bin/time -l` run gives the two values. Linux: `perf stat -e instructions`
gives the instructions and `/usr/bin/time -f %M` gives the peak resident size. A value that
no tool gives is None.
"""
import re
import shutil
import subprocess
import sys

SHORT_S = 0.1
SHORT_MIN_RUNS = 30


def _stderr(cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stderr


def _darwin(cmd):
    err = _stderr(["/usr/bin/time", "-l", *cmd])
    ins = re.search(r"(\d+)\s+instructions retired", err)
    rss = re.search(r"(\d+)\s+maximum resident set size", err)
    return (int(ins.group(1)) if ins else None,
            int(rss.group(1)) / (1024 * 1024) if rss else None)


def _linux(cmd):
    ins = rss = None
    if shutil.which("perf"):
        m = re.search(r"^(\d+),[^,]*,instructions", _stderr(["perf", "stat", "-x,", "-e", "instructions", "--", *cmd]),
                      re.MULTILINE)
        ins = int(m.group(1)) if m else None
    if shutil.which("/usr/bin/time"):
        m = re.search(r"^(\d+)\s*$", _stderr(["/usr/bin/time", "-f", "%M", *cmd]), re.MULTILINE)
        rss = int(m.group(1)) / 1024 if m else None
    return ins, rss


def counters(cmd):
    """Return {"instructions": int | None, "rss_mb": float | None} for one run of `cmd`."""
    ins, rss = _darwin(cmd) if sys.platform == "darwin" else _linux(cmd)
    return {"instructions": ins, "rss_mb": rss}


def timed_runs(runs, warm_times):
    """Return the number of timed runs: SHORT_MIN_RUNS or more for a program shorter than SHORT_S."""
    if warm_times and sorted(warm_times)[len(warm_times) // 2] < SHORT_S:
        return max(runs, SHORT_MIN_RUNS)
    return runs


def fmt_minstr(ins):
    return "-" if ins is None else f"{ins / 1e6:.1f}"


def fmt_mb(rss):
    return "-" if rss is None else f"{rss:.1f}"
