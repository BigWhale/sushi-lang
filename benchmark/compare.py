#!/usr/bin/env python3
"""Run the benchmarks with one or more Sushi compilers, beside Go and Python.

Each compiler builds each program three times: at O2, at O2 with `--overflow=trap`, and with
the default flags. Each compiler is a `sushic` of its own, for example from a release wheel in
its own venv:

    uv venv -p 3.13 /tmp/sushi-0.16.0
    VIRTUAL_ENV=/tmp/sushi-0.16.0 uv pip install sushi_lang-0.16.0-py3-none-any.whl

    python3 benchmark/compare.py --sushic 0.16.0=/tmp/sushi-0.16.0/bin/sushic \\
                                 --sushic 0.17.0=/tmp/sushi-0.17.0/bin/sushic --json results.json

Method: 3 untimed runs of each binary, then 7 timed runs (30 or more for a program that runs
shorter than 100 ms), wall clock around the whole process, median and standard deviation. The
Sushi builds run in turn inside each round. Python gets 1 timed run and no untimed run. The
instructions retired and the peak resident size come from one more run of each binary
(`/usr/bin/time -l` on macOS, `perf stat` and `/usr/bin/time` on Linux; `-` if no tool gives
the value). The ratio column is the median divided by the median of the first build. The JSON
also records the compile time of each build and whether two versions give the same machine
code (`otool -tX`).
"""
import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from counters import counters, fmt_mb, fmt_minstr, timed_runs
from deps import check_python, go_build

HERE = Path(__file__).resolve().parent
OPTS = {"O2": ["--opt", "O2"], "O2-trap": ["--opt", "O2", "--overflow=trap"], "default": []}


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sushic", action="append", required=True, metavar="VERSION=PATH",
                    help="a Sushi compiler to measure; give it one or more times")
    ap.add_argument("--python", default=sys.executable, help="Python interpreter (default: the one that runs this script)")
    ap.add_argument("--runs", type=int, default=7,
                    help="timed runs per program (default 7; 30 or more below 100 ms)")
    ap.add_argument("--python-runs", type=int, default=1, help="timed Python runs (default 1; 0 skips Python)")
    ap.add_argument("--warmup", type=int, default=3, help="untimed runs before timing (default 3)")
    ap.add_argument("--filter", default="", help="run only the benchmarks whose name contains this")
    ap.add_argument("--json", metavar="PATH", default="-", help="write the results to PATH ('-' for stdout)")
    return ap.parse_args()


def sh(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def timed(cmd):
    start = time.perf_counter()
    r = subprocess.run(cmd, capture_output=True, text=True)
    elapsed = time.perf_counter() - start
    if r.returncode != 0:
        sys.exit(f"{' '.join(cmd)} exited {r.returncode}:\n{r.stderr}")
    return elapsed, r.stdout.strip()


def text_hash(exe):
    return hashlib.sha256(sh(["otool", "-tX", str(exe)]).stdout.encode()).hexdigest()


def stats(times, cmd):
    return {"median": statistics.median(times), "stdev": statistics.stdev(times) if len(times) > 1 else 0.0,
            "runs": len(times), "times": times, **counters(cmd)}


def build(names, compilers, out, python):
    exe, compile_s = {}, {}
    for name in names:
        for v, sushic in compilers.items():
            for o, flags in OPTS.items():
                path = out / f"{name}.{v}.{o}"
                cmd = [sushic, *flags, "--no-incremental", "--cache-dir", str(out / f"cache-{v}-{o}"),
                       str(HERE / "sushi" / f"{name}.sushi"), "-o", str(path)]
                start = time.perf_counter()
                r = sh(cmd)
                compile_s[f"{v}-{o}"] = compile_s.get(f"{v}-{o}", {})
                compile_s[f"{v}-{o}"][name] = time.perf_counter() - start
                if not path.exists():
                    sys.exit(f"sushic {v} {o} {name}:\n{r.stdout}{r.stderr}")
                exe[(name, v, o)] = [str(path)]
        gexe = out / f"{name}.go"
        r = go_build(HERE / "go" / f"{name}.go", gexe)
        if r.returncode:
            sys.exit(f"go build {name}:\n{r.stderr}")
        exe[(name, "go")] = [str(gexe)]
        exe[(name, "python")] = [python, str(HERE / "python" / f"{name}.py")]
        print(f"built {name}", file=sys.stderr, flush=True)
    return exe, compile_s


def measure(name, exe, compilers, out, args):
    sushi = [(name, v, o) for v in compilers for o in OPTS]
    warm = {key: [timed(exe[key])[0] for _ in range(max(args.warmup, 1))] for key in [*sushi, (name, "go")]}
    runs = timed_runs(args.runs, warm[sushi[0]])
    outputs, times = {}, {k: [] for k in sushi}
    for _ in range(runs):
        for k in sushi:
            elapsed, outputs[f"sushi-{k[1]}-{k[2]}"] = timed(exe[k])
            times[k].append(elapsed)
    row = {f"sushi-{k[1]}-{k[2]}": stats(times[k], exe[k]) for k in sushi}
    for lang, n in (("go", timed_runs(args.runs, warm[(name, "go")])), ("python", args.python_runs)):
        if n < 1:
            continue
        ts = []
        for _ in range(n):
            elapsed, outputs[lang] = timed(exe[(name, lang)])
            ts.append(elapsed)
        row[lang] = stats(ts, exe[(name, lang)])
    row["outputs_match"] = len(set(outputs.values())) == 1
    if len(compilers) > 1:
        for o in OPTS:
            row[f"same_code_{o}"] = len({text_hash(out / f"{name}.{v}.{o}") for v in compilers}) == 1
    return row


def report(name, row):
    builds = [k for k in row if k.startswith("sushi-") or k in ("go", "python")]
    base = row[builds[0]]["median"]
    lines = []
    for i, k in enumerate(builds):
        r = row[k]
        lines.append(f"{name if i == 0 else '':22s} {k.removeprefix('sushi-'):18s} {r['median'] * 1000:9.1f}"
                     f" {r['stdev'] * 1000:7.1f} {r['runs']:4d} {fmt_minstr(r['instructions']):>10s}"
                     f" {fmt_mb(r['rss_mb']):>7s} {r['median'] / base:7.3f}")
    if not row["outputs_match"]:
        lines.append(f"{'':22s} OUTPUT MISMATCH")
    return "\n".join(lines)


def main():
    args = parse_args()
    compilers = dict(s.split("=", 1) for s in args.sushic)
    names = sorted(p.stem for p in (HERE / "sushi").glob("*.sushi") if args.filter in p.stem)
    if not names:
        sys.exit(f"no benchmark matches '{args.filter}'")
    if args.python_runs:
        check_python(args.python)
    with tempfile.TemporaryDirectory(prefix="sushi-compare-") as tmp:
        out = Path(tmp)
        exe, compile_s = build(names, compilers, out, args.python)
        results = {}
        print(f"{'benchmark':22s} {'build':18s} {'ms':>9s} {'stdev':>7s} {'runs':>4s} {'Minstr':>10s}"
              f" {'MB':>7s} {'ratio':>7s}", file=sys.stderr, flush=True)
        for name in names:
            row = measure(name, exe, compilers, out, args)
            row["compile_s"] = {k: v[name] for k, v in compile_s.items()}
            results[name] = row
            print(report(name, row), file=sys.stderr, flush=True)
    meta = {"date": time.strftime("%Y-%m-%d"),
            "cpu": sh(["sysctl", "-n", "machdep.cpu.brand_string"]).stdout.strip() or platform.processor(),
            "cores": sh(["sysctl", "-n", "hw.ncpu"]).stdout.strip(),
            "os": f"{platform.system()} {platform.mac_ver()[0] or platform.release()} {platform.machine()}",
            "sushi": list(compilers), "go": sh(["go", "version"]).stdout.split()[2],
            "python": sh([args.python, "--version"]).stdout.strip(),
            "warmup": args.warmup, "runs": args.runs, "python_runs": args.python_runs,
            "builds": {o: flags for o, flags in OPTS.items()}}
    text = json.dumps({"meta": meta, "results": results}, indent=1)
    if args.json == "-":
        print(text)
    else:
        Path(args.json).write_text(text + "\n")
    if not all(r["outputs_match"] for r in results.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
