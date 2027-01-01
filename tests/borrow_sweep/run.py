"""Compiles and runs the programs of the cells, and writes the summary."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .cells import Cell
from .programs import Programs, programs
from .verdict import (
    KNOWN,
    KNOWN_CELLS,
    REFUSED,
    VERDICTS,
    Compiled,
    Known,
    Outcome,
    Ran,
    Verdict,
    judge,
    with_known,
)

COMPILE_TIMEOUT = 120
RUN_TIMEOUT = 20


@dataclass(frozen=True)
class Result:
    cell: Cell
    programs: Programs
    view: Outcome
    twin: Outcome | None
    verdict: Verdict


@dataclass(frozen=True)
class Bench:
    """One compiler, one interposer, and one directory for everything that the sweep writes."""
    sushic: Path
    interposer: Path
    directory: Path

    def compile(self, source: Path, binary: Path) -> Compiled:
        command = [str(self.sushic), "--cache-dir", str(self.directory / "cache"),
                   "-o", str(binary), str(source)]
        try:
            done = subprocess.run(command, capture_output=True, text=True, errors="replace",
                                  cwd=source.parent, timeout=COMPILE_TIMEOUT,
                                  env={**os.environ, "NO_COLOR": "1"})
        except subprocess.TimeoutExpired:
            return Compiled(-1, "the compiler did not end")
        return Compiled(done.returncode, done.stderr)

    def run(self, binary: Path) -> Ran:
        preload = "DYLD_INSERT_LIBRARIES" if sys.platform == "darwin" else "LD_PRELOAD"
        env = {**os.environ, preload: str(self.interposer), "SUSHI_LEAKCHECK_GUARD": "1"}
        process = subprocess.Popen([str(binary)], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   errors="replace", env=env, cwd=binary.parent,
                                   start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=RUN_TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
            return Ran(None, stdout, stderr)
        return Ran(process.returncode, stdout, stderr)

    def outcome(self, text: str, source: Path) -> Outcome:
        source.write_text(text, encoding="utf-8")
        binary = source.with_suffix("")
        compiled = self.compile(source, binary)
        return Outcome(compiled, self.run(binary) if compiled.accepted else None)

    def result(self, number: int, cell: Cell, *, always_twin: bool = False) -> Result:
        """The twin is compiled for an accepted program only: a refusal needs no truth."""
        written = programs(cell)
        place = self.directory / f"cell_{number}"
        place.mkdir(parents=True)
        try:
            view = self.outcome(written.view, place / f"view_{number}.sushi")
            twin = None
            if view.ran is not None or always_twin:
                twin = self.outcome(written.twin, place / f"twin_{number}.sushi")
        finally:
            shutil.rmtree(place, ignore_errors=True)
        return Result(cell, written, view, twin,
                      with_known(cell, judge(cell, view, twin)))

    def results(self, cells: Iterable[Cell], jobs: int) -> Iterator[Result]:
        """In the order of the cells. The first cell runs alone: it builds the stdlib."""
        numbered = list(enumerate(cells))
        for number, cell in numbered[:1]:
            yield self.result(number, cell)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            yield from pool.map(lambda pair: self.result(*pair), numbered[1:])


def _ran_text(outcome: Outcome | None) -> str:
    if outcome is None:
        return "(not compiled)\n"
    if outcome.ran is None:
        return f"exit {outcome.compiled.exit} of the compiler\n{outcome.compiled.stderr}"
    fault = outcome.ran.fault
    return outcome.ran.stdout + (f"({fault})\n" if fault else "")


def described(result: Result) -> str:
    """A cell in full: the two programs and the two outputs."""
    issue = f" (#{result.verdict.issue})" if result.verdict.issue else ""
    return "\n".join([
        f"=== {result.cell.name}",
        f"verdict: {result.verdict.kind}{issue}  {result.verdict.detail}".rstrip(),
        "--- program", result.programs.view,
        "--- twin", result.programs.twin,
        "--- output of the program", _ran_text(result.view),
        "--- output of the twin", _ran_text(result.twin),
    ])


def unused_known(results: list[Result], known: tuple[Known, ...] = KNOWN_CELLS) -> list[int]:
    """The issues of the list that no cell of the run shows."""
    seen = {result.verdict.issue for result in results}
    return sorted({entry.issue for entry in known} - seen)


def summary(results: list[Result], *, whole: bool) -> str:
    """The counts, the red cells in full, and the names of the refused and the known cells."""
    counts = Counter(result.verdict.kind for result in results)
    lines = [described(result) for result in results if result.verdict.red]
    lines += ["Known cells (each has an open issue):"] if counts[KNOWN] else []
    lines += [f"  {result.cell.name}  #{result.verdict.issue}  {result.verdict.detail}"
              for result in results if result.verdict.kind == KNOWN]
    lines += ["Refused cells:"] if counts[REFUSED] else []
    lines += [f"  {result.cell.name}  {result.verdict.detail}"
              for result in results if result.verdict.kind == REFUSED]
    red = [result for result in results if result.verdict.red]
    lines += ["Red cells:"] if red else []
    lines += [f"  {result.cell.name}  {result.verdict.kind}: {result.verdict.detail}"
              for result in red]
    if whole:
        lines += [f"No cell shows #{issue}. If its fix is merged, remove its entry from "
                  f"KNOWN_CELLS." for issue in unused_known(results)]
    lines.append(f"{len(results)} cells: "
                 + ", ".join(f"{counts[kind]} {kind}" for kind in VERDICTS))
    return "\n".join(lines) + "\n"
