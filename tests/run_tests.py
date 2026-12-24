#!/usr/bin/env python3
"""Comprehensive test runner for Sushi language compiler."""

import argparse
import json
import re
import subprocess
import sys
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Set, TextIO, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sushi_lang.compiler.options import OPT_LEVELS  # noqa: E402
from sushi_lang.internals.report import SPELLING_GATE_ENV  # noqa: E402
from sushi_lang.semantics.shir.lower_nodes import STRICT_VARIABLE  # noqa: E402
from test_metadata import corpus_files  # noqa: E402


DEFAULT_JOBS = 4
JOBS_ENV_VAR = "SUSHI_TEST_JOBS"


@lru_cache(maxsize=1)
def default_jobs() -> int:
    """The parallel-job count: SUSHI_TEST_JOBS, or DEFAULT_JOBS when it is unset.

    Read once per process. Both parsers evaluate this default, and run_tests imports
    the enhanced runner rather than spawning it, so without the cache a rejected
    value announced itself twice.

    ONE reader, for every entry point. The default used to be a literal in four
    places, one of them a `!= 4` comparison on the hop from here to the enhanced
    runner -- so moving the number would have quietly stopped an explicit `-j 4`
    from being forwarded at all.

    A GitHub standard runner has 4 vCPU on Linux and 3 on macOS, so 4 is the number
    that suits CI. A development machine with more cores exports a bigger one.
    """
    raw = os.environ.get(JOBS_ENV_VAR)
    if raw is None:
        return DEFAULT_JOBS

    try:
        jobs = int(raw)
    except ValueError:
        jobs = 0

    if jobs < 1:
        # stderr: this runs before --json is read, and --json stdout is a report
        # the badge job parses.
        print(f"Ignoring {JOBS_ENV_VAR}={raw!r}: expected a positive integer. "
              f"Using {DEFAULT_JOBS}.", file=sys.stderr)
        return DEFAULT_JOBS

    return jobs


def build_stdlib(project_root: Path, verbose: bool = False) -> bool:
    """Build the standard library. Returns True on success."""
    if verbose:
        print("Building standard library...")

    try:
        result = subprocess.run(
            [sys.executable, str(project_root / "sushi_lang" / "sushi_stdlib" / "build.py")],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=120
        )
        if result.returncode != 0:
            print(f"Failed to build stdlib: {result.stderr}")
            return False
        if verbose:
            print(result.stdout)
        return True
    except subprocess.TimeoutExpired:
        print("Stdlib build timed out")
        return False
    except Exception as e:
        print(f"Error building stdlib: {e}")
        return False


def helper_sources(helpers_dir: Path) -> List[Path]:
    """The entry point of each helper library under `helpers_dir`.

    A SUBDIRECTORY is one MULTI-UNIT library: its entry point is the .sushi file that
    carries the directory's name, and the other .sushi files beside it are the units the
    entry imports (PL P0).
    """
    if not helpers_dir.exists():
        return []
    sources = list(helpers_dir.glob("*.sushi"))
    sources += [d / f"{d.name}.sushi" for d in helpers_dir.iterdir()
                if d.is_dir() and (d / f"{d.name}.sushi").exists()]
    return sorted(sources)


_LIBRARY_IMPORT = re.compile(r"^\s*(?:public\s+)?use\s+<lib/([A-Za-z0-9_]+)>", re.MULTILINE)
_UNIT_IMPORT = re.compile(r'^\s*(?:public\s+)?use\s+"([^"]*)"', re.MULTILINE)


def _directory_library_imports(directory: Path) -> Optional[Set[str]]:
    """Every `use <lib/NAME>` in a .sushi file under `directory`, or None when an import
    could reach a file outside it (a `..` step or an absolute unit path)."""
    names: Set[str] = set()
    for source in corpus_files(directory):
        text = source.read_bytes().decode("utf-8", errors="replace")
        for unit in _UNIT_IMPORT.findall(text):
            if unit.startswith("/") or ".." in Path(unit).parts:
                return None
        names.update(_LIBRARY_IMPORT.findall(text))
    return names


def helpers_for_selection(tests_dir: Path, fixtures: List[Path]) -> Optional[Set[str]]:
    """The helper libraries the selected fixtures can import, or None for all of them.

    A fixture reaches a helper only through a `use <lib/NAME>` line, in its own source or
    in a unit it imports. Every unit import in the corpus is a path relative to the
    fixture and goes down, so each .sushi file under the fixture's directory is read: its
    units, its `v2/` rebuild copy and its BUILD_LIB sources are all there. That is a
    superset of the reach. A unit import that can go up or out answers None, and the
    caller builds every helper.
    """
    helper_names = {s.stem for s in helper_sources(Path(tests_dir) / "libs" / "helpers")}
    needed: Set[str] = set()
    seen: Dict[Path, Optional[Set[str]]] = {}
    for fixture in fixtures:
        directory = Path(fixture).parent
        if directory not in seen:
            seen[directory] = _directory_library_imports(directory)
        names = seen[directory]
        if names is None:
            return None
        needed |= names & helper_names
    return needed


def _build_one_helper(sushic: Path, lib_file: Path, bin_dir: Path,
                      project_root: Path) -> Optional[str]:
    """Compile one helper library. Returns None on success, or the reason it failed."""
    name = lib_file.stem
    try:
        result = subprocess.run(
            # A .slib must state its own version (CE3505). These helpers are not
            # packages, so there is no nori.toml to read one from.
            [str(sushic), "--lib", "--lib-version", "0.0.0",
             str(lib_file), "-o", str(bin_dir / f"{name}.slib")],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=60
        )
    except subprocess.TimeoutExpired:
        return f"Compilation of {name} timed out"
    except Exception as e:
        return f"Error compiling {name}: {e}"
    if result.returncode != 0:
        return f"Failed to compile {name}: {result.stderr}"
    return None


@dataclass
class HelperBuild:
    """What the helper build did: the build message of each helper that did not build, by
    its name. It is true when every helper built."""
    failures: Dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return not self.failures


def failed_helpers_of(fixture: Path, failures: Dict[str, str]) -> Dict[str, str]:
    """The failed helpers that `fixture` can import (`helpers_for_selection`'s reach)."""
    if not failures:
        return {}
    names = _directory_library_imports(Path(fixture).parent)
    return {name: message for name, message in failures.items()
            if names is None or name in names}


def build_test_helpers(project_root: Path, verbose: bool = False, jobs: int = 1,
                       only: Optional[Set[str]] = None,
                       out: Optional[TextIO] = None) -> HelperBuild:
    """Build the test helper libraries, `jobs` at a time.

    `only` names the helpers a selection needs (`helpers_for_selection`); None builds
    every helper. A helper outside `only` has its `.slib` removed, so that a library from
    an earlier run cannot answer for this one: a need that was not read fails loudly.
    Every failure is printed to `out` (stdout by default), and the `.slib` of a helper that
    did not build is removed for the same reason. The run goes on: a fixture that needs
    the helper fails on its own, with the build message (`failed_helpers_of`).
    """
    helpers_dir = project_root / "tests" / "libs" / "helpers"
    bin_dir = project_root / "tests" / "libs" / "bin"
    sushic = project_root / "sushic"

    helper_files = helper_sources(helpers_dir)
    if not helper_files:
        if verbose:
            print("No test helper libraries found, skipping...")
        return HelperBuild()

    bin_dir.mkdir(parents=True, exist_ok=True)
    if only is not None:
        for lib_file in helper_files:
            if lib_file.stem not in only:
                (bin_dir / f"{lib_file.stem}.slib").unlink(missing_ok=True)
        helper_files = [f for f in helper_files if f.stem in only]

    if verbose:
        print(f"Building {len(helper_files)} test helper libraries...")

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        reasons = list(pool.map(
            lambda f: _build_one_helper(sushic, f, bin_dir, project_root), helper_files))
    built = HelperBuild({f.stem: reason for f, reason in zip(helper_files, reasons, strict=True)
                         if reason is not None})

    for name, reason in built.failures.items():
        (bin_dir / f"{name}.slib").unlink(missing_ok=True)
        print(reason, file=out or sys.stdout)

    if verbose and built:
        print(f"  Libraries compiled to {bin_dir}")

    return built


DOC_GATE_MODULES_ENV = "SUSHI_DOC_GATE_MODULES"
# `path[:line:col]: warning|error [CODE]: ...` -- the head line of one diagnostic.
_DIAGNOSTIC_HEAD = re.compile(
    r"^(?P<path>[^:\s][^:]*?)(?::\d+:\d+)?: (?:warning|error) \[(?P<code>C[EW]\d{4})\]")
_DOC_CODE = re.compile(r"^C[EW]70\d\d$")
# A synthetic module is not in the registry, so the compiler must be told about it. This
# bootstrap adds it to the registry of ONE compiler process and runs that compiler; the
# SUSHI_DOC_GATE_MODULES override and a fixture's STDLIB_MODULE directive use it.
_OVERRIDE_BOOTSTRAP = """\
import json, sys
from pathlib import Path
from sushi_lang.semantics.stdlib_registry import SOURCE_STDLIB_MODULES
from sushi_lang.backend.stdlib_linker import StdlibLinker
for name, path in json.loads(sys.argv[1]).items():
    SOURCE_STDLIB_MODULES[name] = Path(path)
    StdlibLinker._virtual_units.add(name)
sys.argv = ["sushic", *sys.argv[2:]]
from sushi_lang.compiler import main
sys.exit(main())
"""


@dataclass
class DocGateResult:
    """What the stdlib doc-block gate or the dead-code gate found, or why it did not run."""
    modules: List[str] = field(default_factory=list)
    failures: Dict[str, List[str]] = field(default_factory=dict)
    skip_reason: Optional[str] = None
    duration: float = 0.0
    title: str = "Stdlib doc-block gate"
    noun: str = "module(s)"

    @property
    def ran(self) -> bool:
        return self.skip_reason is None

    @property
    def passed(self) -> bool:
        return not self.failures

    def as_json(self) -> dict:
        return {"ran": self.ran, "skip_reason": self.skip_reason,
                "modules": self.modules, "failures": self.failures,
                "duration_seconds": round(self.duration, 2)}

    def report(self) -> List[str]:
        """The lines the text report prints."""
        if not self.ran:
            return [f"{self.title} SKIPPED: {self.skip_reason}."]
        lines = [f"{self.title}: {len(self.modules)} {self.noun}, "
                 f"{len(self.failures)} failed ({self.duration:.2f}s)"]
        for name, findings in sorted(self.failures.items()):
            lines.append(f"  {name}: {len(findings)} finding(s)")
            lines.extend(f"    {f}" for f in findings)
        return lines


def stdlib_override_command(project_root: Path, modules: Dict[str, Path],
                            compiler_args: List[str]) -> Tuple[List[str], Dict[str, str]]:
    """A compiler command that first registers `modules` as Sushi-source stdlib modules,
    and the environment it needs on top of the caller's."""
    command = [sys.executable, "-c", _OVERRIDE_BOOTSTRAP,
               json.dumps({n: str(p) for n, p in modules.items()}), *compiler_args]
    env = {"PYTHONPATH": os.pathsep.join(
        [str(project_root), *filter(None, [os.environ.get("PYTHONPATH")])])}
    return command, env


def doc_gate_modules() -> Tuple[Dict[str, Path], bool]:
    """The modules the doc-block gate checks, and whether they are the test override.

    The default is SOURCE_STDLIB_MODULES. The override is a list of `.sushi` paths
    separated by `os.pathsep`, each module named `doc_gate/<file stem>`. Only the runner
    tests set it.
    """
    override = os.environ.get(DOC_GATE_MODULES_ENV)
    if override:
        paths = [Path(p).resolve() for p in override.split(os.pathsep) if p]
        return {f"doc_gate/{p.stem}": p for p in paths}, True
    from sushi_lang.semantics.stdlib_registry import SOURCE_STDLIB_MODULES
    return dict(SOURCE_STDLIB_MODULES), False


def _spelled_path(path: Path, project_root: Path) -> str:
    """A path as a `--filter` reads it: relative to the project root when it is under it."""
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def fixtures_only(args: argparse.Namespace) -> Optional[str]:
    """The spelling of a selector that names fixtures and nothing else, or None.

    `--list` names fixtures by path, and `--bless` selects the golden fixtures, so each
    selects no stdlib module, no library-reader check and no toolchain program: each of
    those runner steps prints its skip.
    """
    if getattr(args, "list", None):
        return f"--list {args.list}"
    if getattr(args, "bless", False):
        return "--bless"
    return None


def _doc_gate_selection(modules: Dict[str, Path], project_root: Path,
                        filter_pattern: Optional[str], leaks_only: bool,
                        fixtures_only: Optional[str] = None
                        ) -> Tuple[Dict[str, Path], Optional[str]]:
    """The modules a narrowed run checks, and the skip reason when it checks none.

    A `--filter` selects a module when the pattern is a substring of its registry name
    or of its path under the project root. `--leaks-only` selects no module, because the
    gate asserts no leak, and a selector that names fixtures only selects none either.
    """
    if fixtures_only:
        return {}, f"{fixtures_only} selects no stdlib module"
    if leaks_only:
        return {}, "--leaks-only selects no stdlib module"
    if not filter_pattern:
        return modules, None

    chosen = {name: path for name, path in modules.items()
              if filter_pattern in name or filter_pattern in _spelled_path(path, project_root)}
    if not chosen:
        return {}, f"--filter {filter_pattern!r} selects no stdlib module"
    return chosen, None


def doc_gate_program(modules: Dict[str, Path]) -> str:
    """ONE program that imports every module, each behind an alias so no bare name clashes."""
    uses = [f"use <{name}> as dg_{name.replace('/', '_')}" for name in sorted(modules)]
    return "\n".join(["##: Imports every module the stdlib doc-block gate checks. :##", "",
                      *uses, "", "fn main() i32:", "    return 0", ""])


def _doc_findings(output: str, cwd: Path, modules: Dict[str, Path],
                  codes: re.Pattern = _DOC_CODE) -> Dict[str, List[str]]:
    """Every diagnostic of `codes` whose location is one of the checked module files.

    The compiler prints the location of a bundled stdlib module as `<name>`
    (`display_filename`), and any other file relative to its working directory, so `cwd`
    must hold every such file; outside it the compiler prints the bare file name.
    """
    owner = {path.resolve(): name for name, path in modules.items()}
    found: Dict[str, List[str]] = {}
    for line in output.splitlines():
        head = _DIAGNOSTIC_HEAD.match(line.strip())
        if head is None or not codes.match(head["code"]):
            continue
        where = head["path"]
        if where.startswith("<") and where.endswith(">"):
            name = where[1:-1] if where[1:-1] in modules else None
        else:
            name = owner.get((cwd / where).resolve())
        if name is not None:
            found.setdefault(name, []).append(line.strip())
    return found


def stdlib_doc_gate(project_root: Path, filter_pattern: Optional[str] = None,
                    leaks_only: bool = False,
                    fixtures_only: Optional[str] = None) -> DocGateResult:
    """Check the doc blocks of every bundled Sushi-source stdlib module (#953).

    The compiler does not lint an injected stdlib unit, and a stdlib module is never
    built alone. So the gate compiles ONE program that imports every module, with
    SUSHI_STDLIB_DOC_GATE set: the `docs` pass then checks the bundled units too.
    """
    from sushi_lang.semantics.semantic_analyzer import STDLIB_DOC_GATE_ENV

    every, is_override = doc_gate_modules()
    chosen, skip = _doc_gate_selection(every, project_root, filter_pattern, leaks_only,
                                       fixtures_only)
    if skip is not None:
        return DocGateResult(skip_reason=skip)

    start = time.time()
    result = DocGateResult(modules=sorted(chosen))
    with tempfile.TemporaryDirectory(prefix="sushi_doc_gate_") as tmp:
        program = Path(tmp) / "doc_gate.sushi"
        program.write_text(doc_gate_program(chosen), encoding="utf-8")
        flags = ["--warn-missing-docs", str(program), "-o", str(Path(tmp) / "doc_gate"),
                 "--cache-dir", str(Path(tmp) / "cache")]
        env = {**os.environ, STDLIB_DOC_GATE_ENV: "1"}
        cwd = project_root
        if is_override:
            command, extra = stdlib_override_command(project_root, chosen, flags)
            env.update(extra)
        else:
            command = [str(project_root / "sushic"), *flags]
        try:
            done = subprocess.run(command, cwd=cwd, capture_output=True,
                                  text=True, timeout=600, env=env)
        except subprocess.TimeoutExpired:
            result.failures["(the gate program)"] = ["the compilation timed out"]
            result.duration = time.time() - start
            return result
    output = done.stdout + done.stderr
    result.failures.update(_doc_findings(output, cwd, chosen))
    if done.returncode not in (0, 1):
        # A program that does not compile is a program whose doc blocks were not all checked.
        errors = [line.strip() for line in output.splitlines() if " error [" in line]
        result.failures["(the gate program)"] = [
            f"the compilation failed with exit {done.returncode}: "
            f"{errors[0] if errors else 'no diagnostic printed'}"]
    result.duration = time.time() - start
    return result


# The stdlib Python-line gate (#1318): the Python generators and their committed line count.
STDLIB_PYTHON_SRC = Path("sushi_lang/sushi_stdlib/src")
STDLIB_PYTHON_BASELINE = Path("tests/stdlib_python_lines.baseline")


def stdlib_python_line_count(src: Path) -> int:
    """The lines of every `*.py` file under `src`, `__pycache__` excluded, as `wc -l` counts."""
    return sum(path.read_bytes().count(b"\n") for path in src.rglob("*.py")
               if "__pycache__" not in path.relative_to(src).parts)


@dataclass
class PythonLineGateResult:
    """The count of Python lines in the stdlib against the committed baseline."""
    count: int
    baseline: Optional[int]
    baseline_file: Path

    @property
    def passed(self) -> bool:
        return self.count == self.baseline

    def as_json(self) -> dict:
        return {"count": self.count, "baseline": self.baseline, "passed": self.passed}

    def report(self) -> List[str]:
        """The lines the text report prints."""
        title = "Stdlib Python-line gate"
        where = _spelled_path(self.baseline_file, Path.cwd())
        if self.baseline is None:
            return [f"{title} FAILED: {where} is not one number. Write the count "
                    f"({self.count}) in it."]
        if self.passed:
            return [f"{title}: {self.count} line(s), equal to the baseline."]
        if self.count > self.baseline:
            return [f"{title} FAILED: {self.count} line(s), the baseline is {self.baseline}.",
                    "  The Python stdlib must not grow: write the new stdlib function in Sushi.",
                    f"  If the Python lines are necessary, set {where} to {self.count} in the "
                    "same PR, and give the reason in the PR text."]
        return [f"{title} FAILED: {self.count} line(s), the baseline is {self.baseline}.",
                f"  Lower the baseline in {where} to {self.count} in the same PR, so that "
                "the gain stays."]


def stdlib_python_line_gate(src: Path, baseline_file: Path) -> PythonLineGateResult:
    """Count the Python lines under `src` and compare them with the number in `baseline_file`."""
    try:
        text = baseline_file.read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    baseline = int(text) if text.isdigit() else None
    return PythonLineGateResult(stdlib_python_line_count(src), baseline, baseline_file)


# The dead-code gate (#959, ruling 5): the two `--warn-unused` codes.
_DEAD_CODE = re.compile(r"^CW(?:1004|3006)$")
# A list of program paths, separated by `os.pathsep`, that replaces the programs under
# `toolchain/src/`. Only the runner tests set it.
DEAD_GATE_PROGRAMS_ENV = "SUSHI_DEAD_GATE_PROGRAMS"


def dead_gate_programs(project_root: Path) -> List[Path]:
    """The programs the dead-code gate compiles: each `toolchain/src/` file with a main."""
    override = os.environ.get(DEAD_GATE_PROGRAMS_ENV)
    if override is not None:
        return [Path(p).resolve() for p in override.split(os.pathsep) if p]
    return sorted(path for path in (project_root / "toolchain" / "src").glob("*.sushi")
                  if re.search(r"^fn main\(", path.read_text(encoding="utf-8"), re.M))


def _dead_gate_compile(command: List[str], cwd: Path, env: Dict[str, str],
                       label: str, result: DocGateResult) -> str:
    """One compilation of the dead-code gate; its output, and a failure when it did not build."""
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                              timeout=600, env=env)
    except subprocess.TimeoutExpired:
        result.failures[label] = ["the compilation timed out"]
        return ""
    output = done.stdout + done.stderr
    if done.returncode not in (0, 1):
        # A program that does not compile is a program the lint did not finish.
        errors = [line.strip() for line in output.splitlines() if " error [" in line]
        result.failures[label] = [
            f"the compilation failed with exit {done.returncode}: "
            f"{errors[0] if errors else 'no diagnostic printed'}"]
    return output


def stdlib_dead_code_gate(project_root: Path, filter_pattern: Optional[str] = None,
                          leaks_only: bool = False,
                          fixtures_only: Optional[str] = None) -> DocGateResult:
    """Fail on a `--warn-unused` finding in the bundled stdlib or in `toolchain/src/` (#959).

    The facts come from the compiler. The gate compiles the program that imports every
    stdlib module with SUSHI_STDLIB_DEAD_GATE set, so the lint checks the bundled units
    too, and each toolchain program; a finding located in a checked file fails the run.
    """
    from sushi_lang.semantics.semantic_analyzer import STDLIB_DEAD_GATE_ENV

    result = DocGateResult(title="Dead-code gate", noun="module(s) and program(s)")
    every, is_override = doc_gate_modules()
    chosen, _ = _doc_gate_selection(every, project_root, filter_pattern, leaks_only,
                                    fixtures_only)
    programs = [] if leaks_only or fixtures_only else [
        path for path in dead_gate_programs(project_root)
        if not filter_pattern or filter_pattern in _spelled_path(path, project_root)]
    if not chosen and not programs:
        selector = (fixtures_only or ("--leaks-only" if leaks_only
                                      else f"--filter {filter_pattern!r}"))
        result.skip_reason = f"{selector} selects no stdlib module or toolchain program"
        return result

    start = time.time()
    result.modules = [*sorted(chosen), *(p.name for p in programs)]
    with tempfile.TemporaryDirectory(prefix="sushi_dead_gate_") as tmp:
        if chosen:
            program = Path(tmp) / "dead_gate.sushi"
            program.write_text(doc_gate_program(chosen), encoding="utf-8")
            flags = ["--warn-unused", str(program), "-o", str(Path(tmp) / "dead_gate"),
                     "--cache-dir", str(Path(tmp) / "cache")]
            env = {**os.environ, STDLIB_DEAD_GATE_ENV: "1"}
            cwd = project_root
            if is_override:
                command, extra = stdlib_override_command(project_root, chosen, flags)
                env.update(extra)
            else:
                command = [str(project_root / "sushic"), *flags]
            output = _dead_gate_compile(command, cwd, env, "(the stdlib program)", result)
            result.failures.update(_doc_findings(output, cwd, chosen, _DEAD_CODE))
        for index, path in enumerate(programs):
            flags = ["--warn-unused", str(path), "-o", str(Path(tmp) / f"program_{index}"),
                     "--cache-dir", str(Path(tmp) / "cache")]
            output = _dead_gate_compile([str(project_root / "sushic"), *flags], path.parent,
                                        dict(os.environ), path.name, result)
            units = {p.name: p for p in path.parent.glob("*.sushi")}
            result.failures.update(_doc_findings(output, path.parent, units, _DEAD_CODE))
    result.duration = time.time() - start
    return result


LIB_READER_GATE_PATH = "stdlib/slib/lib_reader/"
# A directory that holds a `slib-info` to run in place of the one the gate builds. Only
# the runner tests set it, to show that the gate fails a tool that prints no code.
LIB_READER_TOOL_ENV = "SUSHI_LIB_READER_GATE_TOOL_BIN"

_GATE_LIBRARY = """\
##: The library the library-reader gate damages. :##

##:
Adds two numbers.

- Parameter a: The first addend.
- Parameter b: The second addend.
- Returns: The sum.
:##
public fn add(i32 a, i32 b) i32:
    return a + b

##:
Gives its argument back.

- Parameter value: The value.
- Returns: The value.
:##
public fn same@(T)(nom T value) T:
    return value

##: A box that holds one value. :##
public struct Box@(T):
    ##: The value. :##
    T item

##: The answer. :##
public const i32 ANSWER = 42
"""

_GATE_CONSUMER = """\
use <lib/{name}>

fn main() i32:
    let i32 n = add(40, 2)
    println(same(nom n))
    return 0
"""


def _slib_manifest(raw: bytes) -> Tuple[dict, int]:
    """The metadata map of a `.slib` image, and the offset where its metadata ends."""
    import msgpack
    import struct

    meta_len = struct.unpack("<Q", raw[44:52])[0]
    return msgpack.unpackb(raw[52:52 + meta_len], raw=False), 52 + meta_len


def _edited_slib(raw: bytes, edit) -> bytes:
    """A copy of a `.slib` image whose metadata map `edit` changed in place."""
    import msgpack
    import struct

    meta, end = _slib_manifest(raw)
    edit(meta)
    blob = msgpack.packb(meta, use_bin_type=True)
    return raw[:44] + struct.pack("<Q", len(blob)) + blob + raw[end:]


def _drop(*keys):
    """An edit that deletes the key at the end of a path of keys and list indices."""
    def edit(meta):
        node = meta
        for key in keys[:-1]:
            node = node[key]
        del node[keys[-1]]
    return edit


def _put(value, *keys):
    """An edit that sets the key at the end of a path of keys and list indices."""
    def edit(meta):
        node = meta
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value
    return edit


def _write_bytes(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def _half_payload(source: Path) -> bytes:
    """A copy cut in the middle of the sections after the metadata, so the metadata is whole."""
    raw = source.read_bytes()
    _meta, end = _slib_manifest(raw)
    return raw[:end + (len(raw) - end) // 2]


def _meta_len(source: Path, length: int) -> bytes:
    """A copy whose header declares a metadata section of `length` bytes."""
    import struct

    raw = source.read_bytes()
    return raw[:44] + struct.pack("<Q", length) + raw[52:]


def _container_version(source: Path, version: int) -> bytes:
    """A copy whose header states container `version`."""
    import struct

    raw = source.read_bytes()
    return raw[:16] + struct.pack("<I", version) + raw[20:]


def _oversize(source: Path, target: Path) -> Path:
    """A whole library followed by a hole, one byte past the 1 GiB limit (sparse)."""
    from sushi_lang.backend.library_format import LibraryFormat

    target.write_bytes(source.read_bytes())
    with open(target, "r+b") as f:
        f.truncate(LibraryFormat.MAX_FILE_SIZE + 1)
    return target


def _write_edit(source: Path, case_dir: Path, edit) -> Path:
    return _write_bytes(case_dir / source.name, _edited_slib(source.read_bytes(), edit))


# (case, expected code or None for a clean run, how the input is made). A maker takes
# the directory of the built libraries and the case's own directory, and gives the path
# the command reads. `--lib-info` runs each case in both halves.
# The version before the bare-function change: its signatures without `| E` meant
# `| StdError`, so a reader must refuse it rather than read it as bare.
_OLD_CONTAINER = 4
# The last version with a bitcode section after the source section.
_BITCODE_CONTAINER = 5

LIB_INFO_CASES = (
    ("a whole library", None, lambda libs, d: libs / "gate_lib.slib"),
    ("no library_name", "CE3512", lambda libs, d: _write_edit(
        libs / "gate_lib.slib", d, _drop("library_name"))),
    ("templates is a string", "CE3512", lambda libs, d: _write_edit(
        libs / "gate_lib.slib", d, _put("x", "templates"))),
    ("a function record with no name", "CE3512", lambda libs, d: _write_edit(
        libs / "gate_lib.slib", d, _drop("public_functions", 0, "name"))),
    ("a function record that does not state its channel", "CE3512",
     lambda libs, d: _write_edit(
        libs / "gate_lib.slib", d, _drop("public_functions", 0, "has_channel"))),
    ("a parameter type that is a number", "CE3512", lambda libs, d: _write_edit(
        libs / "gate_lib.slib", d, _put(7, "public_functions", 0, "params", 0, "type"))),
    ("a bad magic", "CE3508", lambda libs, d: _write_bytes(
        d / "gate_lib.slib", b"NOTASLIB" * 8)),
    ("no such file", "CE3515", lambda libs, d: d / "gate_lib.slib"),
    ("not a .slib name", "CE3516", lambda libs, d: _write_bytes(
        d / "gate_lib.txt", (libs / "gate_lib.slib").read_bytes())),
    ("the source section cut to half", "CE3506", lambda libs, d: _write_bytes(
        d / "gate_lib.slib", _half_payload(libs / "gate_lib.slib"))),
    ("a short file with a bad magic", "CE3508", lambda libs, d: _write_bytes(
        d / "gate_lib.slib", b"hello!")),
    ("a metadata length past the end", "CE3510", lambda libs, d: _write_bytes(
        d / "gate_lib.slib", _meta_len(libs / "gate_lib.slib", 1 << 40))),
    ("a file past MAX_FILE_SIZE", "CE3513", lambda libs, d: _oversize(
        libs / "gate_lib.slib", d / "gate_lib.slib")),
    ("an older container version", "CE3509", lambda libs, d: _write_bytes(
        d / "gate_lib.slib", _container_version(libs / "gate_lib.slib", _OLD_CONTAINER))),
    ("the container with a bitcode section", "CE3509", lambda libs, d: _write_bytes(
        d / "gate_lib.slib", _container_version(libs / "gate_lib.slib", _BITCODE_CONTAINER))),
)

# (case, expected code or None, the edit of the library's manifest). A consumer that
# imports the edited library is compiled for each case.
CONSUMER_CASES = (
    ("a whole library", None, None),
    ("a generic function record with no name", "CE3512",
     _drop("templates", "generic_functions", 0, "name")),
    ("no library_name", "CE3512", _drop("library_name")),
    ("templates is a string", "CE3512", _put("x", "templates")),
)


@dataclass
class ReaderGateResult:
    """What the library-reader gate found, or why it did not run."""
    checks: int = 0
    failures: List[str] = field(default_factory=list)
    skip_reason: Optional[str] = None
    duration: float = 0.0
    title: str = "Library-reader gate"

    @property
    def ran(self) -> bool:
        return self.skip_reason is None

    @property
    def passed(self) -> bool:
        return not self.failures

    def as_json(self) -> dict:
        return {"ran": self.ran, "skip_reason": self.skip_reason, "checks": self.checks,
                "failures": self.failures, "duration_seconds": round(self.duration, 2)}

    def report(self) -> List[str]:
        """The lines the text report prints."""
        if not self.ran:
            return [f"{self.title} SKIPPED: {self.skip_reason}."]
        lines = [f"{self.title}: {self.checks} check(s), "
                 f"{len(self.failures)} failed ({self.duration:.2f}s)"]
        lines.extend(f"  {f}" for f in self.failures)
        return lines


def _gate_verdict(done: subprocess.CompletedProcess, code: Optional[str]) -> Optional[str]:
    """Why one run is wrong, or None. A clean run exits 0; a fault exits 2 with its code."""
    output = done.stdout + done.stderr
    if "Traceback" in output:
        return "printed a Python traceback"
    if code is None:
        return None if done.returncode == 0 else f"exit {done.returncode}, expected 0"
    if done.returncode != 2:
        return f"exit {done.returncode}, expected 2 with {code}"
    if f"error [{code}]" not in done.stderr:
        heads = [line.strip() for line in done.stderr.splitlines() if " [C" in line]
        got = heads[0] if heads else done.stderr.strip()[:160]
        return f"no {code} on stderr (got: {got})"
    for stray in ("CE0000", "CE6001"):
        if stray != code and f"[{stray}]" in output:
            return f"also printed {stray}"
    return None


def _gate_skip(result: ReaderGateResult, filter_pattern: Optional[str],
               leaks_only: bool, fixtures_only: Optional[str] = None
               ) -> Optional[ReaderGateResult]:
    """The result that says why a library-reader step does not run, or None."""
    if fixtures_only:
        result.skip_reason = f"{fixtures_only} selects no library-reader check"
    elif leaks_only:
        result.skip_reason = "--leaks-only selects no library-reader check"
    elif filter_pattern and filter_pattern not in LIB_READER_GATE_PATH:
        result.skip_reason = f"--filter {filter_pattern!r} selects no library-reader check"
    return result if result.skip_reason is not None else None


def _gate_run(command: List[str], cwd: Path,
              env: Dict[str, str]) -> subprocess.CompletedProcess:
    """One command of a library-reader step, with the toolchain choice left to `env`."""
    base_env = {k: v for k, v in os.environ.items()
                if k not in ("SUSHI_TOOLCHAIN", "SUSHI_TOOLCHAIN_BIN")}
    try:
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                              timeout=120, env={**base_env, **env})
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, -1, "", "timed out after 120s")


def _gate_tool(project_root: Path, tmp: Path, result: ReaderGateResult) -> str:
    """The directory of the `slib-info` a step runs: `LIB_READER_TOOL_ENV`, or one built here."""
    tool_bin = os.environ.get(LIB_READER_TOOL_ENV)
    if tool_bin:
        return tool_bin
    (tmp / "bin").mkdir()
    built = _gate_run([str(project_root / "sushic"),
                       str(project_root / "toolchain" / "src" / "slib_info.sushi"),
                       "-o", str(tmp / "bin" / "slib-info"), "--cache-dir", str(tmp / "cache")],
                      project_root, {})
    if built.returncode != 0:
        result.failures.append(f"the slib-info tool does not build: "
                               f"{built.stderr.strip()[:200]}")
    return str(tmp / "bin")


def lib_reader_gate(project_root: Path, filter_pattern: Optional[str] = None,
                    leaks_only: bool = False,
                    fixtures_only: Optional[str] = None) -> ReaderGateResult:
    """Run `--lib-info` in both halves, and a consumer, over damaged `.slib` files.

    A fixture cannot use `--lib-info`, and a damaged library cannot be a helper, so the
    gate builds the library, damages copies of it, and reads each copy. The
    Sushi half is the `slib-info` tool built here from `toolchain/src/`; the Python half
    is the same command with SUSHI_TOOLCHAIN=off.
    """
    skipped = _gate_skip(ReaderGateResult(), filter_pattern, leaks_only, fixtures_only)
    if skipped is not None:
        return skipped

    start = time.time()
    result = ReaderGateResult()
    sushic = str(project_root / "sushic")
    run = _gate_run

    with tempfile.TemporaryDirectory(prefix="sushi_lib_reader_gate_") as tmp_name:
        tmp = Path(tmp_name)
        cache = str(tmp / "cache")
        libs = tmp / "libs"
        libs.mkdir()
        (tmp / "gate_lib.sushi").write_text(_GATE_LIBRARY, encoding="utf-8")
        tool_bin = _gate_tool(project_root, tmp, result)
        built = run([sushic, "--lib", "--lib-version", "1.0.0",
                     str(tmp / "gate_lib.sushi"), "-o", str(libs / "gate_lib.slib"),
                     "--cache-dir", cache], tmp, {})
        if built.returncode != 0:
            result.failures.append(f"the gate library does not build: "
                                   f"{built.stderr.strip()[:200]}")
        if result.failures:
            result.duration = time.time() - start
            return result

        halves = (("tool", {"SUSHI_TOOLCHAIN_BIN": tool_bin}),
                  ("python", {"SUSHI_TOOLCHAIN": "off"}))
        for index, (case, code, make) in enumerate(LIB_INFO_CASES):
            case_dir = tmp / f"info_{index}"
            case_dir.mkdir()
            path = make(libs, case_dir)
            for half, env in halves:
                done = run([sushic, "--lib-info", str(path)], case_dir, env)
                result.checks += 1
                fault = _gate_verdict(done, code)
                if fault:
                    result.failures.append(f"--lib-info ({half}), {case}: {fault}")

        for index, (case, code, edit) in enumerate(CONSUMER_CASES):
            case_dir = tmp / f"use_{index}"
            case_dir.mkdir()
            raw = (libs / "gate_lib.slib").read_bytes()
            (case_dir / "gate_lib.slib").write_bytes(
                raw if edit is None else _edited_slib(raw, edit))
            program = case_dir / "main.sushi"
            program.write_text(_GATE_CONSUMER.format(name="gate_lib"), encoding="utf-8")
            done = run([sushic, str(program), "-o", str(case_dir / "main"),
                        "--cache-dir", cache], case_dir, {"SUSHI_LIB_PATH": str(case_dir)})
            result.checks += 1
            fault = _gate_verdict(done, code)
            if fault:
                result.failures.append(f"a consumer, {case}: {fault}")
    result.duration = time.time() - start
    return result


_REPORT_LIBRARY = """\
use <collections/strings>

unsafe external "C" link "z" as zlib because "the report prints the libraries":
    fn crc32(u64 crc, string buf, u32 len) u64 = "crc32"

##: A colour. :##
public enum Colour:
    ##: No payload. :##
    Red
    ##: Two payloads. :##
    Blue(string, i32)

##: A fault. :##
public error ReportFault:
    ##: No payload. :##
    Missing
    ##: One payload. :##
    Bad(i32)

##: A fault that holds a fault. :##
public error ReportWrap:
    ##: The fault it holds. :##
    Held(ReportFault)

##: Wraps a fault. :##
extend ReportFault as ReportWrap:
    return ReportWrap.Held(self)

##:
Checks that a number is even.

- Parameter n: The number.
- Returns: `n`.
- Errors: `ReportFault.Bad` for an odd number.
:##
public fn even(i32 n) i32 | ReportFault:
    if (n % 2 == 1):
        return Result.Err(ReportFault.Bad(n))
    return Result.Ok(n)

##: A fault that carries a value. :##
public error ReportDecode@(T):
    ##: The value. :##
    Bad(T)
    ##: No payload. :##
    Truncated

##: A thing with a name. :##
public perk Named:
    ##:
    The name.

    - Returns: The name.
    :##
    fn name() string

##:
Takes a value with two constraints.

- Parameter x: The value.
- Returns: The length of its name.
:##
public fn both@(T: Hashable + Named)(T x) i32:
    return x.name().len() as i32

##:
A blue colour.

- Parameter n: The number it carries.
- Returns: The colour.
:##
public fn paint(i32 n) Colour:
    return Colour.Blue("blue", n)

##:
The first number of an array.

- Parameter xs: The numbers.
- Returns: The first number.
:##
public fn head(i32[] xs) i32 dont_panic because "the caller passes a non-empty array":
    return xs[0]

##:
A blue colour that carries the first code.

- Parameter codes: The codes.
- Returns: The colour.
:##
public extend Colour static pick(i32[] codes) Colour dont_panic because "the caller passes a \\"non-empty\\" array":
    return Colour.Blue("pick", codes[0])

##:
The code at the last position of an array.

- Parameter xs: The values.
- Parameter codes: The codes.
- Returns: The code.
:##
public fn code_at@(T)(T[] xs, i32[] codes) i32 dont_panic because "codes is as long as xs":
    return codes[xs.len() - 1]

##:
Halves an even number.

- Parameter n: The number.
- Returns: Half of `n`.
- Errors: `StdError.Error` for an odd number.
:##
public fn half(i32 n) i32 | StdError:
    if (n % 2 == 1):
        return Result.Err(StdError.Error)
    return Result.Ok(n / 2)

##:
Splits a number in two halves.

- Parameter n: The number.
- Returns: The halves, as a tuple with a nested tuple.
:##
public fn split(i32 n) ((i32, i32), string):
    return ((n / 2, n - n / 2), "split")

##:
Counts a pack.

- Parameter args: The values.
- Returns: One.
:##
public fn lcount@(...Ts: Display)(...Ts args) i32:
    return 1

##:
Takes a value before a pack.

- Parameter first: The leading value.
- Parameter rest: The values.
- Returns: Two.
:##
public fn lead@(T, ...Ts: Display)(T first, ...Ts rest) i32:
    if (false):
        return lead(first)
    return 2

##: A crate that holds one value. :##
public struct Crate@(T):
    ##: The value. :##
    T value

##:
Tells the crate of a clonable value.

- Returns: One.
:##
extend@(T: Clone) Crate@(T) clone_count() i32:
    return 1

##:
The first code.

- Parameter codes: The codes.
- Returns: The code.
:##
public extend@(T) Crate@(T) first_code(i32[] codes) i32 dont_panic because "the caller passes a non-empty array":
    return codes[0]

##:
The first two numbers of an array, with no copy.

- Parameter xs: The numbers.
- Returns: A view of `xs`.
:##
public fn front(i32[] xs) peek i32[]:
    return xs[0..2]

##:
The value of the crate, with no copy.

- Returns: A view of the value.
:##
public extend@(T) Crate@(T) value_view() peek T:
    return self.value

##: A crate of a hashable value has a name. :##
extend@(T: Hashable) Crate@(T) with Named:
    ##:
    The name.

    - Returns: The name.
    :##
    fn name() string:
        return "crate"
"""

_REPORT_CONSUMER = """\
use <lib/{name}>

fn wrapped(i32 n) i32 | ReportWrap:
    let i32 v = even(n)??
    return Result.Ok(v)

fn main() i32:
    match paint(42):
        Colour.Blue(s, n) -> println("{{s}} {{n}}")
        Colour.Red -> println("red")
    match Colour.Blue("made", 7):
        Colour.Blue(s, n) -> println("{{s}} {{n}}")
        Colour.Red -> println("red")
    println(half(8).realise(-1))
    println(half(7).realise(-1))
    println(head(from([5, 6])))
    match Colour.pick(from([9])):
        Colour.Blue(s, n) -> println("{{s}} {{n}}")
        Colour.Red -> println("red")
    println(code_at(from([true, false]), from([3, 4])))
    println(Crate(1).first_code(from([8])))
    println(front(from([1, 2, 3])).len())
    println(Crate("view").value_view())
    match wrapped(3):
        Result.Ok(v) -> println("ok {{v}}")
        Result.Err(e) -> println("{{e}}")
    return 0
"""

# Whole lines the `--lib-info` report of `_REPORT_LIBRARY` must hold, in both halves (#966);
# the fifth is a tuple, which neither half may print in its interned `$Tuple<...>` form, the
# sixth and the seventh keep the `...` of a type pack (#1164), the eighth and the ninth
# print the keyword `error` for a concrete and for a generic error type, the tenth is a
# conversion, which the consumer calls through `??`, the next one puts a bound in a
# target (#1070), the next two print the `public` marker of a static and of a template
# that the consumer calls (docs/design/extension-visibility.md R9), and the last four are `dont_panic` declarations with
# their reasons (docs/design/dont-panic.md, D10), each after its unit: a function, a
# static, a generic function and a method of a generic type. The two lines after them
# print the mode of a borrowed return (#1229), on a function and on a template method.
REPORT_LINES = (
    "  fn both@(T: Hashable + Named)(T x) i32",
    "    Blue(string, i32)",
    "  fn paint(i32 n) Colour",
    "  fn half(i32 n) i32 | StdError",
    "  fn split(i32 n) ((i32, i32), string)",
    "  fn lcount@(...Ts: Display)(...Ts args) i32",
    "  fn lead@(T, ...Ts: Display)(T first, ...Ts rest) i32",
    "  error ReportFault:",
    "  error ReportDecode@(T):",
    "  extend ReportFault as ReportWrap",
    "  extend@(T: Hashable) Crate@(T) with Named:",
    "  public extend Colour static pick(i32[] codes) Colour",
    "  public extend@(T) Crate@(T) first_code(i32[] codes) i32",
    '  report_lib: head dont_panic because "the caller passes a non-empty array"',
    '  report_lib: Colour.pick dont_panic because "the caller passes a \\"non-empty\\" array"',
    '  report_lib: code_at dont_panic because "codes is as long as xs"',
    '  report_lib: Crate@(T).first_code dont_panic because "the caller passes a non-empty array"',
    "  fn front(i32[] xs) peek i32[]",
    "  public extend@(T) Crate@(T) value_view() peek T",
)
# The prefixes of the lines that neither half may print: the container has no kind and
# no bitcode section, and the manifest has no platform. A report that exits 0 is checked.
REPORT_ABSENT = ("Kind:", "Platform:", "Bitcode:")
# Whole lines of `_REPORT_LIBRARY` that neither half may print: the index lists only what a
# consumer can see, so the private extension template `clone_count` does not print. A
# report that exits 0 is checked.
REPORT_ABSENT_LINES = ("  extend@(T: Clone) Crate@(T) clone_count() i32",)
REPORT_CONSUMER_STDOUT = ("blue 42\nmade 7\n4\n-1\n5\npick 9\n4\n8\n2\nview\n"
                          "ReportWrap.Held(ReportFault.Bad(3))\n")
# The consumer passes `--dont-panic` (D9). It instantiates the two marked templates of
# `_REPORT_LIBRARY`, and the consumer's build compiles the library's source.
REPORT_CONSENT = ("--dont-panic",)


@dataclass(frozen=True)
class ReportCase:
    """One extra library of the report gate, and the whole line both halves must print.

    `name` names the directory and the failures. `also` holds more whole lines that both
    halves must print; a case with a missing line fails one time for each half. `absent`
    holds whole lines that neither half may print; each one that prints is a failure.
    """
    name: str
    library: str
    line: str
    also: tuple[str, ...] = ()
    absent: tuple[str, ...] = ()


# The extra report cases. Each is a POSITIVE check, so a tool that prints no report fails
# each one time (the runner test derives its count from this table). A negative check is
# not a row here: a silent tool does not fail it.
#
# A library with a public native variadic function (`...T`).
REPORT_EXTRA_CASES = (
    ReportCase(name="variadic",
               library=("public fn total(string label, ...i32 nums) i32:\n"
                        "    println(label)\n"
                        "    return nums.len() as i32\n"),
               line="  fn total(string label, ...i32 nums) i32"),
    # The index lists only what a consumer can see: a private perk, its implementation,
    # a private generic struct, an extension on a private type and a private extension
    # do not print. A public perk and its implementation print.
    ReportCase(name="visibility",
               library=("perk Folded:\n"
                        "    fn folds() i32\n"
                        "\n"
                        "public perk Shown:\n"
                        "    fn show() string\n"
                        "\n"
                        "public struct Towel:\n"
                        "    i32 size\n"
                        "\n"
                        "struct Hidden:\n"
                        "    i32 n\n"
                        "\n"
                        "struct Bag@(T):\n"
                        "    T item\n"
                        "\n"
                        "extend Towel with Folded:\n"
                        "    fn folds() i32:\n"
                        "        return 2\n"
                        "\n"
                        "extend Towel with Shown:\n"
                        "    fn show() string:\n"
                        "        return \"towel\"\n"
                        "\n"
                        "extend Hidden twice() i32:\n"
                        "    return self.n * 2\n"
                        "\n"
                        "extend Towel inner() i32:\n"
                        "    return self.size\n"
                        "\n"
                        "public extend Towel size2() i32:\n"
                        "    return self.size * 2\n"
                        "\n"
                        "public fn make() i32:\n"
                        "    let Bag@(i32) b = Bag(1)\n"
                        "    let Hidden h = Hidden(3)\n"
                        "    let Towel t = Towel(1)\n"
                        "    return b.item + h.twice() + t.folds() + t.inner()\n"),
               line="  perk Shown:",
               also=("  extend Towel with Shown:", "  public extend Towel size2() i32"),
               absent=("  perk Folded:", "  extend Towel with Folded:",
                       "  public extend Towel folds() i32", "  struct Bag@(T):",
                       "  extend Hidden twice() i32", "  extend Towel inner() i32")),
    # An implementation on a concrete instance of a generic type prints when the perk,
    # the generic type and each type argument are public. A private perk on an instance,
    # or an instance with a private type argument, does not print.
    ReportCase(name="instance_impl",
               library=("public struct Box@(T):\n"
                        "    T value\n"
                        "\n"
                        "public perk Describe:\n"
                        "    fn describe() string\n"
                        "\n"
                        "perk Count:\n"
                        "    fn count() i32\n"
                        "\n"
                        "struct Hidden:\n"
                        "    i32 n\n"
                        "\n"
                        "extend Box@(string) with Describe:\n"
                        "    fn describe() string:\n"
                        "        return self.value.clone()\n"
                        "\n"
                        "extend Box@(i32) with Count:\n"
                        "    fn count() i32:\n"
                        "        return self.value\n"
                        "\n"
                        "extend Box@(Hidden) with Describe:\n"
                        "    fn describe() string:\n"
                        "        return \"hidden\"\n"),
               line="  extend Box@(string) with Describe:",
               absent=("  extend Box@(i32) with Count:",
                       "  extend Box@(Hidden) with Describe:")),
    # A static perk method prints its marker, in the contract and in the implementation
    # (#1475).
    ReportCase(name="perk_static",
               library=("public perk Default:\n"
                        "    static fn default() Self\n"
                        "\n"
                        "public struct Towel:\n"
                        "    i32 size\n"
                        "\n"
                        "extend Towel with Default:\n"
                        "    static fn default() Towel:\n"
                        "        return Towel(1)\n"),
               line="    static fn default() Self",
               also=("    static fn default() Towel",)),
    # A perk method with a default body prints `(default)` in the contract (#1476). The
    # implementation that omits it lists only the method it writes.
    ReportCase(name="perk_default",
               library=("public perk Describe:\n"
                        "    fn label() string\n"
                        "    fn describe() string:\n"
                        "        return \"<{self.label()}>\"\n"
                        "\n"
                        "public struct Towel:\n"
                        "    i32 size\n"
                        "\n"
                        "extend Towel with Describe:\n"
                        "    fn label() string:\n"
                        "        return \"towel\"\n"),
               line="    fn describe() string (default)",
               also=("    fn label() string", "  extend Towel with Describe:"),
               absent=("    fn describe() string",)),
    # A contract method prints `Self` in a parameter, in the return and nested in a type
    # (#1473).
    ReportCase(name="perk_self",
               library=("public perk Merge:\n"
                        "    fn merge(Self other) Self\n"
                        "    fn pick(Self[] options) Maybe@(Self)\n"),
               line="    fn merge(Self other) Self",
               also=("    fn pick(Self[] options) Maybe@(Self)",)),
    # A perk prints its superperks as the library writes them, the qualifier of a
    # superperk of another unit included (#1474).
    ReportCase(name="perk_superperk",
               library=("use <io/contracts> as io\n"
                        "\n"
                        "public perk Named:\n"
                        "    fn name() string\n"
                        "\n"
                        "public perk Loud: Named:\n"
                        "    fn shout() string\n"
                        "\n"
                        "public perk Source: io.Reader:\n"
                        "    fn origin() string\n"),
               line="  perk Loud: Named:",
               also=("  perk Source: io.Reader:",),
               absent=("  perk Source: Reader:",)),
    # A bundle and its header-only implementation print with no last colon (#1474).
    ReportCase(name="perk_bundle",
               library=("public perk Key: Hashable + Eq\n"
                        "\n"
                        "public struct Towel:\n"
                        "    i32 size\n"
                        "\n"
                        "extend Towel with Key\n"),
               line="  perk Key: Hashable + Eq",
               also=("  extend Towel with Key",),
               absent=("  perk Key: Hashable + Eq:", "  extend Towel with Key:")),
    # One perk with `Self`, a superperk, a static and a default: the library of
    # `tests/libs/perks/` in one unit (#1477).
    ReportCase(name="perk_contract",
               library=("public perk Named:\n"
                        "    fn name() string\n"
                        "\n"
                        "public perk Shape: Named:\n"
                        "    fn grow(Self other) Self\n"
                        "    static fn unit() Self\n"
                        "    fn describe() string:\n"
                        "        return \"<{self.name()}>\"\n"
                        "\n"
                        "public fn grown@(T: Shape)(T x) T:\n"
                        "    return x.grow(T.unit())\n"),
               line="  perk Shape: Named:",
               also=("    fn grow(Self other) Self", "    static fn unit() Self",
                     "    fn describe() string (default)",
                     "  fn grown@(T: Shape)(T x) T")),
)


def _check_report_case(case: ReportCase, sushic: str, tmp: Path, cache: str,
                       tool_bin: str, result: ReaderGateResult) -> None:
    """Build the library of one extra case; both halves must print its line."""
    case_dir = tmp / f"case_{case.name}"
    case_dir.mkdir()
    source = case_dir / f"{case.name}_lib.sushi"
    source.write_text(case.library, encoding="utf-8")
    lib = case_dir / f"{case.name}_lib.slib"
    built = _gate_run([sushic, "--lib", "--lib-version", "1.0.0",
                       str(source), "-o", str(lib), "--cache-dir", cache], case_dir, {})
    result.checks += 1
    if built.returncode != 0:
        result.failures.append(f"the {case.name} library does not build: "
                               f"{built.stderr.strip()[:200]}")
        return
    for half, env in (("tool", {"SUSHI_TOOLCHAIN_BIN": tool_bin}),
                      ("python", {"SUSHI_TOOLCHAIN": "off"})):
        done = _gate_run([sushic, "--lib-info", str(lib)], case_dir, env)
        lines = done.stdout.splitlines()
        result.checks += 1
        missing = [line for line in (case.line, *case.also) if line not in lines]
        if done.returncode != 0 or missing:
            shown = missing[0] if missing else case.line
            result.failures.append(f"--lib-info ({half}), {case.name}: no line "
                                   f"{shown!r} (exit {done.returncode})")
        for line in case.absent:
            result.checks += 1
            if done.returncode == 0 and line in lines:
                result.failures.append(f"--lib-info ({half}), {case.name}: printed {line!r}")


def _check_report(lib: Path, sushic: str, cache: str, tool_bin: str,
                  result: ReaderGateResult) -> None:
    """Read the report of `lib` in both halves, then build and run its consumer."""
    tmp = lib.parent
    for half, env in (("tool", {"SUSHI_TOOLCHAIN_BIN": tool_bin}),
                      ("python", {"SUSHI_TOOLCHAIN": "off"})):
        done = _gate_run([sushic, "--lib-info", str(lib)], tmp, env)
        lines = done.stdout.splitlines()
        for expected in REPORT_LINES:
            result.checks += 1
            if done.returncode != 0 or expected not in lines:
                result.failures.append(f"--lib-info ({half}): no line {expected!r} "
                                       f"(exit {done.returncode})")
        for prefix in REPORT_ABSENT:
            result.checks += 1
            stray = [line for line in lines if line.startswith(prefix)]
            if done.returncode == 0 and stray:
                result.failures.append(f"--lib-info ({half}): printed {stray[0]!r}")
        for absent in REPORT_ABSENT_LINES:
            result.checks += 1
            if done.returncode == 0 and absent in lines:
                result.failures.append(f"--lib-info ({half}): printed {absent!r}")
    program = tmp / "main.sushi"
    program.write_text(_REPORT_CONSUMER.format(name="report_lib"), encoding="utf-8")
    done = _gate_run([sushic, str(program), "-o", str(tmp / "main"), *REPORT_CONSENT,
                      "--cache-dir", cache], tmp, {"SUSHI_LIB_PATH": str(tmp)})
    result.checks += 1
    if done.returncode != 0:
        result.failures.append(f"a consumer: exit {done.returncode}: "
                               f"{done.stderr.strip()[:200]}")
        return
    ran = _gate_run([str(tmp / "main")], tmp, {})
    if ran.stdout != REPORT_CONSUMER_STDOUT:
        result.failures.append(f"a consumer: printed {ran.stdout!r}")


def lib_info_report_gate(project_root: Path, filter_pattern: Optional[str] = None,
                         leaks_only: bool = False,
                         fixtures_only: Optional[str] = None) -> ReaderGateResult:
    """Read the `--lib-info` report of one library in both halves, and use the library.

    A fixture cannot use `--lib-info`. The step builds `_REPORT_LIBRARY`, asks both
    halves for its report, looks for each of `REPORT_LINES` and for no line that starts
    with one of `REPORT_ABSENT`, then compiles and runs a consumer that binds both
    payloads of a variant and calls the conversion of the library through `??`.
    """
    result = ReaderGateResult(title="Library-report gate")
    if _gate_skip(result, filter_pattern, leaks_only, fixtures_only) is not None:
        return result

    start = time.time()
    sushic = str(project_root / "sushic")
    with tempfile.TemporaryDirectory(prefix="sushi_lib_report_gate_") as tmp_name:
        tmp = Path(tmp_name)
        cache = str(tmp / "cache")
        tool_bin = _gate_tool(project_root, tmp, result)
        (tmp / "report_lib.sushi").write_text(_REPORT_LIBRARY, encoding="utf-8")
        (tmp / "report").mkdir()
        lib = tmp / "report" / "report_lib.slib"
        built = _gate_run([sushic, "--lib", "--lib-version", "1.0.0", "--dont-panic",
                           str(tmp / "report_lib.sushi"), "-o", str(lib),
                           "--cache-dir", cache], tmp, {})
        if built.returncode != 0:
            result.failures.append(f"the report library does not build: "
                                   f"{built.stderr.strip()[:200]}")
        else:
            _check_report(lib, sushic, cache, tool_bin, result)
        for case in REPORT_EXTRA_CASES:
            _check_report_case(case, sushic, tmp, cache, tool_bin, result)
    result.duration = time.time() - start
    return result


def leakcheck_platform() -> Optional[str]:
    """The interposer's platform key, or None where leak checking is not supported.

    Two platforms, named explicitly. Mapping "not macOS" to Linux meant an unsupported
    platform looked for `bin/linux/leakcheck.so`, did not find it, and reported the leak
    check as "interposer not built" -- a reason that is not the real one (#275).
    """
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("linux"):
        return "linux"
    return None


def leakcheck_lib_path(project_root: Path) -> Optional[Path]:
    """Path to the precompiled malloc-interposer, or None on an unsupported platform."""
    plat = leakcheck_platform()
    if plat is None:
        return None
    ext = "dylib" if plat == "darwin" else "so"
    return project_root / "tests" / "leakcheck" / "bin" / plat / f"leakcheck.{ext}"


def build_leakcheck(project_root: Path, verbose: bool = False) -> bool:
    """Compile the malloc-interposer the leak gate preloads (macOS + Linux)."""
    out = leakcheck_lib_path(project_root)
    if out is None:
        print(f"Leak checking is not supported on {sys.platform}")
        return False

    src = project_root / "tests" / "leakcheck" / "leakcheck.c"
    if not src.exists():
        print(f"Leak-check source not found: {src}")
        return False

    out.parent.mkdir(parents=True, exist_ok=True)

    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return True

    if leakcheck_platform() == "darwin":
        cmd = ["cc", "-dynamiclib", "-O1", "-o", str(out), str(src)]
    else:
        cmd = ["cc", "-shared", "-fPIC", "-O1", "-o", str(out), str(src), "-ldl"]

    if verbose:
        print(f"Building leak-check interposer: {' '.join(cmd)}")

    try:
        result = subprocess.run(cmd, cwd=project_root, capture_output=True,
                                text=True, timeout=60)
        if result.returncode != 0:
            print(f"Failed to build leak-check interposer: {result.stderr}")
            return False
        return True
    except subprocess.TimeoutExpired:
        print("Leak-check interposer build timed out")
        return False
    except Exception as e:
        print(f"Error building leak-check interposer: {e}")
        return False


# Tests that expose a known compiler crash (ICE / assertion failure in the
# backend) rather than a user-visible compilation error. These fail compilation
# with exit 2 despite being named test_*.sushi, so they cannot satisfy the
# "expect exit 0" rule until the underlying bug is fixed.
# Each entry links to the tracking note in tests/enhanced_test_runner.py.
COMPILATION_QUARANTINE: set[str] = set()



def arm_spelling_gate() -> None:
    """Turn the diagnostic spelling gate on for every compiler the run spawns (#734).

    The gate refuses an interned type name (`List<i32>`) in a diagnostic, where the
    source spelling is `List@(i32)`. It is off in the compiler by default, because a
    cosmetic fault must never become a user-facing crash. A test run is exactly the
    place that wants it loud.

    Both runners call this through `arm_check_variables`, and both also read the
    compiler's stderr for the gate's own name: the gate raises, the process dies with a
    traceback, and an exit code that happens to match the fixture's expectation must not
    read as a pass.
    """
    os.environ[SPELLING_GATE_ENV] = "1"


def arm_check_variables() -> None:
    """Arm the variables that every compile of a run checks with, before it starts one.

    The spelling gate, and SHIR strict mode: under SUSHI_SHIR_STRICT=1 a hole that
    lowering records in a correct program is an internal error, so a run proves
    that lowering is total. A child of the fork-server and a fresh process both take the
    environment of the run. No flag turns either off, and a value that the caller gives
    is replaced. A user who starts `sushic` by hand gets neither.
    """
    arm_spelling_gate()
    os.environ[STRICT_VARIABLE] = "1"


def spelling_gate_tripped(stderr: str) -> bool:
    """Did the spelling gate refuse a diagnostic this compiler printed?"""
    return f"{SPELLING_GATE_ENV}:" in (stderr or "")



def build_parser() -> argparse.ArgumentParser:
    """The front end's options. Each one SELECTS fixtures or shapes the report; none weakens a check."""
    # allow_abbrev=False: with --leaks deleted, argparse would otherwise accept it as a
    # unique prefix of --leaks-only and silently narrow a full run to the leak subset.
    # A removed flag has to fail, not quietly mean something else.
    parser = argparse.ArgumentParser(description="Run Sushi language compiler tests",
                                     allow_abbrev=False)
    parser.add_argument("-v", "--verbose", action="store_true",
                       help="Show detailed output for each test")
    parser.add_argument("-j", "--jobs", type=int, default=default_jobs(),
                       help=f"Number of parallel test jobs (default: {DEFAULT_JOBS}, "
                            f"or ${JOBS_ENV_VAR})")
    parser.add_argument("--filter", type=str,
                       help="Only run tests whose path under tests/ contains this string")
    parser.add_argument("--list", metavar="FILE",
                       help="Only run the fixtures that FILE names, one repository-relative "
                            "path for each line. A path that names no fixture fails the run")
    parser.add_argument("--enhanced", action="store_true",
                       help="Accepted and does nothing: every run is the enhanced run. "
                            "Kept so the CI lines and a typed habit keep working")
    parser.add_argument("--bless", action="store_true",
                       help="Run only the fixtures that compare a golden dump, and write "
                            "each dump to its golden file. A run without it never writes one")
    parser.add_argument("--json", action="store_true",
                       help="Output results in JSON format")
    parser.add_argument("--json-out", metavar="PATH",
                       help="Write the JSON report to PATH and keep the human output "
                            "on stdout")
    parser.add_argument("--skip-build", action="store_true",
                       help="Skip building stdlib and test helpers")
    parser.add_argument("--leaks-only", action="store_true",
                       help="Run only the tests declaring EXPECT_NO_LEAKS (a selector; "
                            "the assertion is enforced by every run)")
    parser.add_argument("--allow-leak-skips", action="store_true",
                       help="Report a pass even though leak assertions were not "
                            "evaluated. Only for a platform that cannot check at all")
    parser.add_argument("--compile-only", action="store_true",
                       help="Run only the fixtures that never execute a binary (every "
                            "test_err_ and most test_warn_). A selector, not a weaker "
                            "check: what it selects is asserted in full")
    parser.add_argument("--fresh-processes", action="store_true",
                       help="Start a fresh sushic process for every compile, not a child "
                            "of the fork-server. An execution strategy: the answer is "
                            "the same, and every check runs")
    parser.add_argument("--opt", choices=OPT_LEVELS,
                       help="Build each fixture at this optimization level, unless it "
                            "spells --opt or has NO_OPT_FLAG. At a level other than the "
                            "compiler default, a fixture that checks the IR of a named "
                            "function is not applicable")

    return parser


def main():
    """The front end: build what a run needs, then hand it to the ONE runner.

    `run_tests.py` used to carry a second runner of its own that compiled every fixture
    and checked the compiler's exit status alone -- it read no `EXPECT_*` directive, so a
    `test_err_` fixture passed it whatever diagnostic the compiler printed (#760). It was
    not the compile HALF of the suite; it was the whole suite with the assertions turned
    off, and it bought no speed for them: over `tests/diagnostics/`, where almost nothing
    runs a binary, it measured 6.95s against the enhanced runner's 6.85s.

    What remains here is what both halves always shared -- the stdlib and helper builds,
    the leak interposer and the armed variables -- plus the argument
    parsing. `enhanced_test_runner` runs the tests.
    """
    args = build_parser().parse_args()

    arm_check_variables()

    import enhanced_test_runner
    sys.argv = [sys.argv[0]]
    if args.verbose:
        sys.argv.append("--verbose")
    if args.filter:
        sys.argv.extend(["--filter", args.filter])
    if args.list:
        sys.argv.extend(["--list", args.list])
    sys.argv.extend(["--jobs", str(args.jobs)])
    if args.json:
        sys.argv.append("--json")
    if args.json_out:
        sys.argv.extend(["--json-out", str(Path(args.json_out).resolve())])
    if args.bless:
        sys.argv.append("--bless")
    if args.skip_build:
        sys.argv.append("--skip-build")
    if args.leaks_only:
        sys.argv.append("--leaks-only")
    if args.allow_leak_skips:
        sys.argv.append("--allow-leak-skips")
    if args.compile_only:
        sys.argv.append("--compile-only")
    if args.fresh_processes:
        sys.argv.append("--fresh-processes")
    if args.opt:
        sys.argv.extend(["--opt", args.opt])
    rc = enhanced_test_runner.main()

    # After the run, which builds the stdlib the gate's libraries import. The report
    # goes to stderr under --json, so stdout stays one JSON document.
    root = Path(__file__).resolve().parent.parent
    narrowing = dict(filter_pattern=args.filter, leaks_only=args.leaks_only,
                     fixtures_only=fixtures_only(args))
    gate = lib_reader_gate(root, **narrowing)
    report_gate = lib_info_report_gate(root, **narrowing)
    dead_gate = stdlib_dead_code_gate(root, **narrowing)
    for line in gate.report() + report_gate.report() + dead_gate.report():
        print(line, file=sys.stderr if args.json else sys.stdout)
    return rc or (0 if gate.passed and report_gate.passed and dead_gate.passed else 1)


if __name__ == "__main__":
    sys.exit(main())
