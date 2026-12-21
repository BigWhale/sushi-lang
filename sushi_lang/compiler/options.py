"""The build settings the pipeline reads, taken once from the parsed command line."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from sushi_lang.semantics.overflow_mode import OverflowMode

if TYPE_CHECKING:
    from sushi_lang.semantics.semantic_analyzer import Lints

# The values of `--opt`, and the level of a build that does not spell it.
OPT_LEVELS = ("none", "mem2reg", "O1", "O2", "O3")
DEFAULT_OPT_LEVEL = "mem2reg"
# The levels that run the optimizer, the only ones that `--lto` accepts (U8).
LTO_OPT_LEVELS = ("O1", "O2", "O3")
# The levels where a program of one own unit takes the LTO build with no `--lto`. A bundled
# stdlib module is not an own unit, with a `use` line or without one
# (`pipeline.one_own_unit`). `O1` gains no inlined call from it.
AUTO_LTO_OPT_LEVELS = ("O2", "O3")


def prints_only(args: argparse.Namespace) -> bool:
    """A run with a dump flag (`--dump-parse`, `--dump-ast`, `--dump-shir`, `--dump-slir`,
    `--dump-ll`) and no `-o`: it checks and compiles the program, and writes no binary and
    no object file."""
    dumps = (args.dump_parse or args.dump_ast or args.dump_ll
             or args.dump_shir is not None or args.dump_slir is not None)
    return dumps and not args.out


@dataclass(frozen=True)
class BuildOptions:
    """What one compilation was asked to do. The pipeline never sees the `Namespace`."""
    out: Optional[str]
    opt: str
    overflow: OverflowMode
    no_verify: bool
    keep_object: bool
    ignore_compiler_version: bool
    warn_missing_docs: bool
    warn_unused: bool
    lib: bool
    lib_version: Optional[str]
    write_ll: bool
    dump_ll: bool
    dump_shir: Optional[str]
    dump_slir: Optional[str]
    no_incremental: bool
    cache_dir: Optional[str]
    cache_report: bool
    dont_panic: bool
    lto: bool
    # True when the pipeline chose the LTO build, with no `--lto`: the link keeps the
    # linkage of each symbol, as the build of one module does.
    auto_lto: bool = False
    # False for a run of `prints_only`: the program is checked and compiled, not linked.
    links: bool = True
    # `-L`: the search directories of the link, each resolved against the user's
    # directory (`cli.py:main()` changed into it).
    link_dirs: tuple[Path, ...] = ()

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> "BuildOptions":
        return cls(
            out=args.out,
            opt=args.opt,
            overflow=OverflowMode(args.overflow),
            no_verify=args.no_verify,
            keep_object=args.keep_object,
            ignore_compiler_version=args.ignore_compiler_version,
            warn_missing_docs=args.warn_missing_docs,
            warn_unused=args.warn_unused,
            lib=args.lib,
            lib_version=args.lib_version,
            write_ll=args.write_ll,
            dump_ll=args.dump_ll,
            dump_shir=args.dump_shir,
            dump_slir=args.dump_slir,
            no_incremental=args.no_incremental,
            cache_dir=args.cache_dir,
            cache_report=args.cache_report,
            dont_panic=args.dont_panic,
            lto=args.lto,
            links=not prints_only(args),
            link_dirs=tuple(Path(d).resolve() for d in args.link_dirs or ()),
        )

    @property
    def lints(self) -> "Lints":
        """The warning-control flags, as the one object the analyzer takes."""
        from sushi_lang.semantics.semantic_analyzer import Lints
        return Lints(missing_docs=self.warn_missing_docs, unused=self.warn_unused)
