"""Search for memory faults with generated borrow programs and a runtime oracle (#1707).

Usage:
    uv run python tests/borrow_sweep.py                          the whole product
    uv run python tests/borrow_sweep.py --only storage=own -j 4  a part of it
    uv run python tests/borrow_sweep.py --cell <name>            one cell, in full
    uv run python tests/borrow_sweep.py --list                   the names, no compilation

It is not a part of `tests/run_tests.py` and not a pytest test. It compiles through
`./sushic` and writes its programs to a temporary directory; it builds the leak interposer in
`tests/leakcheck/bin/`, which git ignores. Exit 0: no finding. Exit 1: a finding, or a program
that is not valid Sushi (a fault of the generator). The parts are in `tests/borrow_sweep/`;
`docs/agents/testing.md` states the rules.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

from borrow_sweep.axes import AXES
from borrow_sweep.cells import cell_named, cells
from borrow_sweep.run import Bench, Result, described, summary
from run_tests import build_leakcheck, leakcheck_lib_path

# The summary file is written again after this number of cells, so that a run that is stopped
# leaves the findings that it has.
SUMMARY_INTERVAL = 50

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _axis_value(text: str) -> tuple[str, str]:
    axis, _, value = text.partition("=")
    if axis not in AXES:
        raise argparse.ArgumentTypeError(f"no axis '{axis}'; the axes are {', '.join(AXES)}")
    if value not in AXES[axis]:
        raise argparse.ArgumentTypeError(
            f"the axis '{axis}' has no value '{value}'; it has {', '.join(AXES[axis])}")
    return axis, value


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cell", help="run one cell and print its programs and outputs")
    parser.add_argument("--only", action="append", default=[], type=_axis_value,
                        metavar="AXIS=VALUE",
                        help="keep one value of an axis; two values of one axis keep both")
    parser.add_argument("--full", action="store_true",
                        help="add the cells that the product leaves to another cell")
    parser.add_argument("--list", action="store_true", help="print the names of the cells")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 4)
    parser.add_argument("--sushic", type=Path, default=PROJECT_ROOT / "sushic",
                        help="the compiler (default: the one of this checkout)")
    parser.add_argument("--summary", type=Path, help="write the summary to this file also")
    return parser.parse_args()


def main() -> int:
    args = _arguments()
    only: dict[str, tuple[str, ...]] = {}
    for axis, value in args.only:
        only[axis] = (*only.get(axis, ()), value)
    if args.cell is not None:
        try:
            selected = [cell_named(args.cell)]
        except ValueError as fault:
            print(fault, file=sys.stderr)
            return 2
    else:
        selected = list(cells(only, full=args.full))
    if not selected:
        print("no cell has these values", file=sys.stderr)
        return 2
    if args.list:
        print("\n".join(cell.name for cell in selected))
        return 0

    interposer = leakcheck_lib_path(PROJECT_ROOT)
    if interposer is None or not build_leakcheck(PROJECT_ROOT):
        print("the sweep needs the leak interposer, which did not build", file=sys.stderr)
        return 2

    from sushi_lang.internals.user_cache import SUSHI_HOME_ENV

    with tempfile.TemporaryDirectory(prefix="borrow_sweep_") as directory:
        os.environ[SUSHI_HOME_ENV] = str(Path(directory) / "sushi_home")
        bench = Bench(args.sushic.resolve(), interposer, Path(directory).resolve())
        if args.cell is not None:
            result = bench.result(0, selected[0], always_twin=True)
            print(described(result))
            return 1 if result.verdict.red else 0

        start = time.monotonic()
        results: list[Result] = []

        def written_summary() -> str:
            text = summary(results, whole=not only, planned=len(selected))
            if args.summary is not None:
                args.summary.write_text(text, encoding="utf-8")
            return text

        try:
            for result in bench.results(selected, args.jobs):
                results.append(result)
                if result.verdict.red:
                    print(f"[{result.verdict.kind}] {result.cell.name}  {result.verdict.detail}",
                          flush=True)
                if len(results) % SUMMARY_INTERVAL == 0:
                    written_summary()
        finally:
            print(written_summary(), end="")
    print(f"{time.monotonic() - start:.0f} s with {args.jobs} jobs")
    return 1 if any(result.verdict.red for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
