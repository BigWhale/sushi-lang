"""CLI entry point and argument parsing."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from sushi_lang.internals.diagnostics import InternalCompilerError, SushiError
from sushi_lang.internals.report import Reporter
from sushi_lang.internals.styling import COLOUR_CHOICES, set_colour_override
from sushi_lang.internals.version import print_banner
from sushi_lang.compiler.options import (
    DEFAULT_OPT_LEVEL,
    LTO_OPT_LEVELS,
    OPT_LEVELS,
    prints_only,
)
from sushi_lang.semantics.overflow_mode import OverflowMode


def _find_toolchain_tool(name: str) -> Optional[Path]:
    """Locate a built toolchain binary (repo checkouts only; a wheel has none).

    SUSHI_TOOLCHAIN=off (or 0) skips the tools; SUSHI_TOOLCHAIN_BIN overrides
    the toolchain/bin/ directory.
    """
    import os

    if os.environ.get("SUSHI_TOOLCHAIN", "").lower() in ("0", "off"):
        return None
    override = os.environ.get("SUSHI_TOOLCHAIN_BIN")
    if override:
        bin_dir = Path(override)
    else:
        import sushi_lang
        bin_dir = Path(sushi_lang.__file__).resolve().parent.parent / "toolchain" / "bin"
    tool = bin_dir / name
    if tool.is_file() and os.access(tool, os.X_OK):
        return tool
    return None


def library_info_command(library_path: Path, show_docs: bool = False,
                         color: str = "auto") -> int:
    """--lib-info: run the toolchain slib-info tool, or the Python fallback.

    The tool owns the report and its exit code propagates. Only a failure to
    execute the binary at all falls back to print_library_info.

    `--docs` and `--color` are spelled the same at both ends, so a switch travels as
    itself rather than being translated into a name only one side knows.
    """
    tool = _find_toolchain_tool("slib-info")
    if tool is not None:
        import subprocess
        cmd = [str(tool)]
        if show_docs:
            cmd.append("--docs")
        # `auto` is the default and says nothing, so it is not worth a word on the line.
        # The tool reads the same environment variables this process did.
        if color != "auto":
            cmd.append(f"--color={color}")
        cmd.append(str(library_path))
        try:
            return subprocess.run(cmd).returncode
        except OSError:
            pass
    from sushi_lang.compiler.lib_info import print_library_info
    return print_library_info(library_path, show_docs, color)


@dataclass
class Session:
    """Everything the top-level guard needs to render whatever went wrong."""
    args: argparse.Namespace
    reporter: Reporter = field(default_factory=Reporter)
    crash: Optional[BaseException] = None


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="compiler", description="Language compiler")
    ap.add_argument("source", nargs='?', help="Path to source file (.sushi)")
    ap.add_argument("--version", action="store_true", help="Show version and exit")
    ap.add_argument(
        "--explain",
        metavar="CODE",
        help="Explain a diagnostic code, for example CE2405, and exit",
    )
    ap.add_argument(
        "--color",
        choices=list(COLOUR_CHOICES),
        default="auto",
        help="When to use ANSI colour. 'auto' reads NO_COLOR, CLICOLOR_FORCE, TERM and "
             "whether the stream is a terminal.",
    )

    build = ap.add_argument_group("build")
    library = ap.add_argument_group(
        "library", "Read only by a --lib build; --docs only by --lib-info.")
    inspect = ap.add_argument_group("inspection")
    cache = ap.add_argument_group(
        "cache", "The incremental build of a program of more than one unit.")
    build.add_argument("-o", "--out", metavar="OUT",
                       help="Output binary path (default: source filename without extension)")
    build.add_argument(
        "--opt",
        choices=OPT_LEVELS,
        default=DEFAULT_OPT_LEVEL,
        help="Optimization level. 'mem2reg' promotes locals to SSA without a full pipeline.",
    )
    build.add_argument(
        "--lto",
        action="store_true",
        help="Optimize the program as one module, over the boundaries of its units. "
             "Needs --opt O1, O2 or O3 (CE3027); not with --lib (CE3028)",
    )
    build.add_argument(
        "--overflow",
        choices=[mode.value for mode in OverflowMode],
        help="What an integer + - * / %% or unary minus does with a result that its type "
             "cannot hold: 'wrap' (the default) loses the bits that leave the type, 'trap' "
             "stops the program (a check mode for tests). A division by zero stops the "
             "program in both modes.",
    )
    build.add_argument(
        "--no-verify",
        action="store_true",
        help="Disable LLVM IR verification (pre/post optimization).",
    )
    build.add_argument(
        "--keep-object",
        action="store_true",
        help="Keep the generated .o file after linking (not on the incremental build; "
             "add --no-incremental)",
    )
    build.add_argument(
        "--build-stdlib",
        action="store_true",
        help="Rebuild standard library from source",
    )
    build.add_argument(
        "--ignore-compiler-version",
        action="store_true",
        help="Load libraries whose requires_compiler excludes this compiler (CE3503)",
    )
    build.add_argument(
        "--warn-missing-docs",
        action="store_true",
        help="Warn about a declaration, a parameter, a return value, an error arm or a "
             "unit with no documentation (CW7002-CW7006)",
    )
    build.add_argument(
        "--warn-unused",
        action="store_true",
        help="Warn about a private declaration nothing in its unit reaches (CW1004) and "
             "an import whose unit names nothing it brings (CW3006)",
    )
    build.add_argument(
        "--dont-panic",
        action="store_true",
        help="Allow a function marked `dont_panic` in this build: each `[]` in its body "
             "emits no bounds check (CE0152 without the flag)",
    )
    build.add_argument(
        "-L",
        dest="link_dirs",
        action="append",
        metavar="DIR",
        help="Add DIR to the directories where the linker looks for the libraries of a "
             "`link` clause (repeatable)",
    )
    library.add_argument(
        "--lib",
        action="store_true",
        help="Compile to a source library, a .slib file (no main() required)",
    )
    library.add_argument(
        "--lib-version",
        metavar="X.Y.Z",
        help="Version of the library being built (must agree with the nori.toml "
             "in the current directory, when one exists)",
    )
    library.add_argument(
        "--lib-info",
        metavar="FILE",
        help="Display metadata from a .slib library file",
    )
    library.add_argument(
        "--docs",
        action="store_true",
        help="With --lib-info: print the documentation block of every symbol that has one",
    )
    inspect.add_argument("--dump-parse", action="store_true",
                         help="Print the raw Lark tree; with no -o, write no binary")
    inspect.add_argument("--dump-ast", action="store_true",
                         help="Print the AST; with no -o, write no binary")
    inspect.add_argument("--write-ll", action="store_true",
                         help="Write LLVM IR to <OUT>.ll file")
    inspect.add_argument("--dump-ll", action="store_true",
                         help="Print the generated LLVM IR; with no -o, write no binary")
    inspect.add_argument("--dump-shir", metavar="PATH",
                         help="Write the SHIR of each body to PATH ('-' for the terminal); "
                              "with no -o, write no binary")
    inspect.add_argument("--dump-slir", metavar="PATH",
                         help="Write the SLIR of each body to PATH ('-' for the terminal); "
                              "with no -o, write no binary")
    inspect.add_argument(
        "--traceback",
        action="store_true",
        help="Print full traceback on backend errors (for debugging)",
    )
    cache.add_argument(
        "--no-incremental",
        action="store_true",
        help="Force full rebuild, ignoring cached object files",
    )
    cache.add_argument(
        "--clean-cache",
        action="store_true",
        help="Remove __sushi_cache__/ directory and exit",
    )
    cache.add_argument(
        "--purge-old-cache",
        action="store_true",
        help="Remove the per-user cache entries that this compiler cannot use",
    )
    cache.add_argument(
        "--cache-report",
        action="store_true",
        help="Print the count of the stdlib modules read from the AST cache",
    )
    cache.add_argument(
        "--cache-dir",
        metavar="PATH",
        help="Custom cache directory location (default: __sushi_cache__/)",
    )
    return ap


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    return _build_parser().parse_args(argv)


COMMAND_LINE = "<command line>"

# (flag attribute, spelling, when it has no effect, why)
_NO_EFFECT: tuple[tuple[str, str, Callable[[argparse.Namespace], bool], str], ...] = (
    ("docs", "--docs", lambda a: not a.lib_info, "without --lib-info"),
    ("dont_panic", "--dont-panic", lambda a: a.lib_info,
     "with --lib-info: a report compiles no function"),
    ("lto", "--lto", lambda a: a.lib_info,
     "with --lib-info: a report compiles no function"),
    ("overflow", "--overflow", lambda a: a.lib_info,
     "with --lib-info: a report compiles no function"),
    ("dump_shir", "--dump-shir", lambda a: a.lib_info,
     "with --lib-info: a report compiles no function"),
    ("dump_slir", "--dump-slir", lambda a: a.lib_info,
     "with --lib-info: a report compiles no function"),
    ("lib_version", "--lib-version", lambda a: not a.lib, "without --lib"),
    ("keep_object", "--keep-object", lambda a: a.lib,
     "with --lib: a library build writes no object file"),
    ("keep_object", "--keep-object", lambda a: prints_only(a) and not a.lib,
     "with a dump flag and no -o: the build writes no object file"),
    ("link_dirs", "-L", lambda a: a.lib or a.lib_info,
     "with --lib or --lib-info: the build links no executable"),
    ("link_dirs", "-L", lambda a: prints_only(a) and not a.lib and not a.lib_info,
     "with a dump flag and no -o: the build links no executable"),
)


# The arguments that a run with `--explain` reads.
_READ_BY_EXPLAIN = frozenset({"help", "version", "explain", "color"})


def _validate_explain(args: argparse.Namespace, reporter: Reporter) -> None:
    """`--explain` takes a registered code (CE3029), and reads no argument of a build."""
    from sushi_lang.internals import errors as er

    code = args.explain.upper()
    if code not in er.REGISTRY:
        er.emit_with(reporter, er.ERR.CE3029, None, filename=COMMAND_LINE,
                     name=args.explain).help(
            "a code is two letters and four digits, as the diagnostic prints it: CE2405")
        return
    args.explain = code
    for action in _build_parser()._actions:
        if action.dest in _READ_BY_EXPLAIN:
            continue
        value = getattr(args, action.dest)
        if value != action.default:
            er.emit(reporter, er.ERR.CW0003, None, filename=COMMAND_LINE,
                    flag=action.option_strings[0] if action.option_strings else value,
                    reason="with --explain: an explanation compiles nothing")


def _validate_args(args: argparse.Namespace, reporter: Reporter) -> None:
    """Every flag-combination rule, read once after parsing (CW0003, CE3027-CE3029)."""
    from sushi_lang.internals import errors as er

    if args.explain is not None:
        _validate_explain(args, reporter)
        return
    for attr, flag, ignored, reason in _NO_EFFECT:
        if getattr(args, attr) and ignored(args):
            er.emit(reporter, er.ERR.CW0003, None, filename=COMMAND_LINE,
                    flag=flag, reason=reason)
    lto = args.lto and not args.lib_info
    if lto and args.opt not in LTO_OPT_LEVELS:
        er.emit(reporter, er.ERR.CE3027, None, filename=COMMAND_LINE, opt=args.opt)
    if lto and args.lib:
        er.emit(reporter, er.ERR.CE3028, None, filename=COMMAND_LINE)
    if args.overflow is None:
        args.overflow = OverflowMode.DEFAULT.value


def _run(session: Session) -> int:
    """Everything the compiler does. Raises; never reports."""
    from sushi_lang.compiler.loader import check_duplicate_uses, read_source
    from sushi_lang.compiler.options import BuildOptions
    from sushi_lang.compiler.pipeline import build_stdlib, compile_multi_file
    from sushi_lang.internals import errors as er
    from sushi_lang.internals.parser import parse_to_ast

    args = session.args
    options = BuildOptions.from_args(args)

    if args.clean_cache:
        from sushi_lang.compiler.cache import CacheManager
        root = Path(args.source).resolve().parent if args.source else Path.cwd()
        cm = CacheManager.for_run(options, root)
        if cm.cache_path.exists():
            cm.wipe()
            print(f"Removed cache: {cm.cache_path}")
        else:
            print("No cache found.")
        if not args.source:
            return 1 if session.reporter.has_warnings else 0

    if args.purge_old_cache:
        from sushi_lang.compiler.cache import purge_old_user_cache
        removed = purge_old_user_cache()
        for path in removed:
            print(f"Removed old cache: {path}")
        if not removed:
            print("No old cache found.")
        if not args.source:
            return 1 if session.reporter.has_warnings else 0

    if args.build_stdlib:
        print("Building standard library...")
        build_stdlib(rebuild=True)
        print()

        if not args.source:
            return 1 if session.reporter.has_warnings else 0

    if not args.source:
        er.emit(session.reporter, er.ERR.CE3018, None, filename=COMMAND_LINE)
        return 2

    src_path = Path(args.source).resolve()

    src = read_source(src_path, session.reporter)
    if src is None:
        return 2

    session.reporter.source = src
    session.reporter.filename = str(src_path)

    ast, _tree = parse_to_ast(src, dump_parse=args.dump_parse,
                              reporter=session.reporter)

    # The parse STAGE batches, and stops before the next one. A rule that recovered
    # put a substitute node in the tree, so a pass reading it would blame the user for
    # a value the builder invented (#641).
    if session.reporter.has_errors:
        return 2

    if args.dump_ast:
        print(ast)
        print()

    if src and not src.endswith('\n'):
        er.emit(session.reporter, er.ERR.CW0001, None)

    check_duplicate_uses(ast, session.reporter)

    return compile_multi_file(ast, src_path, session.reporter, options)


def _as_ice(exc: Exception) -> InternalCompilerError:
    """Wrap an unexpected exception as a reportable internal compiler error."""
    detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    ice = InternalCompilerError("CE0000", detail=detail)
    ice.__cause__ = exc
    return ice


def _report(session: Session, exc: SushiError) -> int:
    """Turn a raised diagnostic into a reported one. Always an error: exit 2."""
    from sushi_lang.internals import errors as er

    if isinstance(exc, InternalCompilerError):
        exc.note("this is a bug in the Sushi compiler, not in your program")
        if not session.args.traceback:
            exc.help("re-run with --traceback for the full Python traceback, "
                     "then please report it")

    er.emit_exception(session.reporter, exc)
    return 2


def _report_too_deep(session: Session) -> int:
    """A nest that is deeper than the compiler stack is CE0001, never CE0000. Exit 2."""
    from sushi_lang.internals import errors as er

    er.emit_with(session.reporter, er.ERR.CE0001, None).help(
        "split the nest into `let` steps: bind an inner part to a name, "
        "then use the name in the outer part")
    return 2


def _flush(session: Session) -> None:
    """Print the collected diagnostics, then the Python traceback if asked for."""
    session.reporter.print()
    print()

    if session.crash is not None and session.args.traceback:
        import traceback
        traceback.print_exception(session.crash)


def _enter_user_directory() -> None:
    """Start in the directory the user ran `sushic` from, which the wrapper names in
    SUSHI_CWD, so every relative path and default directory is the user's."""
    import os

    user_cwd = os.environ.get("SUSHI_CWD")
    if user_cwd:
        os.chdir(user_cwd)


# Every walk of the compiler (the AST builder, the semantic passes, the backend) recurses
# once or more for each level of a source nest. The whole compile runs on one thread with
# this stack and this Python recursion limit, so a deep nest has room in every walk.
_COMPILER_STACK_BYTES = 512 * 1024 * 1024
_COMPILER_RECURSION_LIMIT = 100_000


def main(argv: list[str] | None = None) -> int:
    """Main compiler entry point: run the compile on a thread with a deep stack."""
    import sys
    import threading

    outcome: list[int] = []
    failure: list[BaseException] = []

    def compile_on_deep_stack() -> None:
        try:
            outcome.append(_main(argv))
        except BaseException as exc:  # a usage error is a SystemExit from argparse
            failure.append(exc)

    previous_limit = sys.getrecursionlimit()
    previous_stack = threading.stack_size(_COMPILER_STACK_BYTES)
    try:
        sys.setrecursionlimit(max(previous_limit, _COMPILER_RECURSION_LIMIT))
        worker = threading.Thread(target=compile_on_deep_stack, name="sushic", daemon=True)
        worker.start()
    finally:
        threading.stack_size(previous_stack)
    try:
        worker.join()
    except KeyboardInterrupt:
        return 130
    finally:
        sys.setrecursionlimit(previous_limit)
    if failure:
        raise failure[0]
    return outcome[0]


def _main(argv: list[str] | None) -> int:
    """The compile: parse the arguments, run the stages, print the diagnostics."""
    _enter_user_directory()
    # The banner is a coloured line, so it comes AFTER the flag that decides its colour.
    # A usage error now prints argparse's message alone, with no banner above it.
    args = _parse_args(argv)
    set_colour_override(args.color)
    print_banner()

    if args.version:
        return 0

    session = Session(args=args)
    if args.lib_info and args.explain is None:
        # The library is named on the command line, and every diagnostic names its path.
        session.reporter.filename = COMMAND_LINE
    _validate_args(args, session.reporter)
    if session.reporter.has_errors:
        _flush(session)
        return 2

    try:
        if args.explain is not None:
            from sushi_lang.compiler.explain import print_explanation
            rc = print_explanation(args.explain)
        elif args.lib_info:
            rc = library_info_command(Path(args.lib_info), args.docs, args.color)
        else:
            rc = _run(session)
    except KeyboardInterrupt:
        return 130
    except SushiError as exc:
        session.crash = exc
        rc = _report(session, exc)
    except RecursionError as exc:
        session.crash = exc
        rc = _report_too_deep(session)
    except Exception as exc:
        session.crash = exc
        rc = _report(session, _as_ice(exc))

    if (args.lib_info or args.explain is not None) and session.crash is None:
        # The report is the whole output on stdout. A flag warning (CW0003) goes to
        # stderr, and it makes the exit status 1, as on a build.
        if session.reporter.has_warnings:
            session.reporter.print()
            return rc or 1
        return rc
    _flush(session)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
