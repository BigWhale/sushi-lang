"""Cache management for incremental compilation."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import threading
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from sushi_lang.backend.platform_detect import default_triple

from sushi_lang import __version__ as compiler_version
from sushi_lang.internals.user_cache import compiler_cache_dir, compiler_cache_root, owned_by_me
from sushi_lang.semantics.overflow_mode import OverflowMode

if TYPE_CHECKING:
    from sushi_lang.compiler.options import BuildOptions


CACHE_DIR_NAME = "__sushi_cache__"
# Where a source library's units are written out, so that a diagnostic can read a
# unit's source off disk to render a caret.
LIBSRC_DIR = "libsrc"
UNITS_DIR = "units"
STDLIB_DIR = "stdlib"
REUSE_DIR = "reuse"

_KEY_LEN = 12


def publish_atomically(path: Path, data: bytes) -> Path:
    """Write `data` to `path` so that a concurrent reader sees the old file or the new
    one, never a torn one."""
    from sushi_lang.backend.driver import writing_output

    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with writing_output(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_bytes(data)
            os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return path


class CacheManager:
    """Manages the incremental compilation cache directory."""

    def __init__(self, project_root: Path, opt_level: str = "mem2reg",
                 cache_dir: Optional[Path] = None,
                 overflow: OverflowMode = OverflowMode.DEFAULT, lto: bool = False) -> None:
        self.opt_level = opt_level
        self.overflow = overflow
        self.lto = lto
        # An LTO build caches the bitcode of each unit before optimization (U8).
        self.artifact_suffix = ".bc" if lto else ".o"
        self.cache_path = cache_dir or (project_root / CACHE_DIR_NAME)
        self.units_path = self.cache_path / UNITS_DIR
        self.libsrc_path = self.cache_path / LIBSRC_DIR
        self._target_triple = default_triple()

    @classmethod
    def for_run(cls, options: "BuildOptions", project_root: Path) -> "CacheManager":
        """The cache of one compilation: `--cache-dir` when given, made absolute
        against the user's directory, else `__sushi_cache__/` in `project_root`."""
        cache_dir = Path(options.cache_dir).resolve() if options.cache_dir else None
        return cls(project_root, opt_level=options.opt, cache_dir=cache_dir,
                   overflow=options.overflow, lto=options.lto)

    @property
    def global_key(self) -> str:
        """Digest of the settings every cached object depends on."""
        from sushi_lang.compiler.fingerprint import compute_compiler_source_fingerprint
        material = (
            f"{compiler_version}|{self._target_triple}|{self.opt_level}|{self.overflow.value}"
            f"|lto={self.lto}"
            f"|{compute_compiler_source_fingerprint()}"
        )
        return hashlib.sha1(material.encode("utf-8")).hexdigest()[:_KEY_LEN]

    @cached_property
    def user_stdlib_path(self) -> Optional[Path]:
        """`~/.sushi/cache/compiler/stdlib/<global key>/`: the objects that depend only on
        the compiler and the settings, shared by each project. None when the per-user root
        is not the user's alone."""
        root = compiler_cache_dir(STDLIB_DIR)
        return None if root is None else root / self.global_key

    @property
    def library_reuse_path(self) -> Path:
        """`__sushi_cache__/reuse/<global key>/`: the object and the record of each reused
        source library unit."""
        return self.cache_path / REUSE_DIR / self.global_key

    @property
    def stdlib_path(self) -> Path:
        """Where the objects of the stdlib generators are: the per-user cache, else the
        project cache."""
        return self.user_stdlib_path or self.cache_path / STDLIB_DIR

    def prepare(self) -> None:
        """Ready the cache directory for a compile."""
        self.ensure_dirs()

    def ensure_dirs(self) -> None:
        """Create the cache directory structure if it doesn't exist."""
        from sushi_lang.backend.driver import writing_output

        for path in (self.units_path, self.libsrc_path):
            with writing_output(path):
                path.mkdir(parents=True, exist_ok=True)

    def wipe(self) -> None:
        """Remove the entire cache directory."""
        shutil.rmtree(self.cache_path, ignore_errors=True)

    def unit_object_path(self, unit_name: str, fingerprint: str) -> Path:
        """Cached .o path for a source unit (mirrors the source tree)."""
        return self._object_path(self.units_path, unit_name, fingerprint)

    def stdlib_object_path(self, stdlib_unit: str, fingerprint: str) -> Path:
        """Cached .o path for a generated stdlib unit (``io/stdio`` -> ``io_stdio.*.o``)."""
        name = stdlib_unit.replace("/", "_")
        if self.user_stdlib_path is None:
            return self._object_path(self.stdlib_path, name, fingerprint)
        return self.user_stdlib_path / f"{name}.{fingerprint[:_KEY_LEN]}{self.artifact_suffix}"

    def library_source_dir(self, lib_name: str) -> Path:
        """Directory holding one source library's materialized units."""
        return self.libsrc_path / lib_name.replace("/", "_")

    def has_cached_unit(self, unit_name: str, fingerprint: str) -> bool:
        return self.unit_object_path(unit_name, fingerprint).exists()

    def has_cached_stdlib(self, stdlib_unit: str, fingerprint: str) -> bool:
        return self.stdlib_object_path(stdlib_unit, fingerprint).exists()

    def store_unit_object(self, unit_name: str, obj_bytes: bytes, fingerprint: str) -> Path:
        return self._store(self.unit_object_path(unit_name, fingerprint), obj_bytes)

    def store_stdlib_object(self, stdlib_unit: str, obj_bytes: bytes, fingerprint: str) -> Path:
        return self._store(self.stdlib_object_path(stdlib_unit, fingerprint), obj_bytes)

    def _object_path(self, section: Path, name: str, fingerprint: str) -> Path:
        return (section
                / f"{name}.{self.global_key}.{fingerprint[:_KEY_LEN]}{self.artifact_suffix}")

    def _store(self, obj_path: Path, obj_bytes: bytes) -> Path:
        return publish_atomically(obj_path, obj_bytes)


def purge_old_user_cache() -> list[Path]:
    """`--purge-old-cache`: delete the entries of the per-user compiler cache that this
    compiler cannot make, and give their paths.

    A `stdlib/<key>/` directory stays when its key is the key of this compiler for one
    `--opt` value, one `--overflow` value and `--lto` on or off. A concurrent build writes only into such a
    directory. A grammar file stays when it is the file of the current grammar. Nothing
    outside `~/.sushi/cache/compiler/` is deleted, and an entry that is not the user's
    alone stays. An AST file stays when its key is the key of the current source of its
    module (`compiler/ast_cache.py`).
    """
    from sushi_lang.compiler.options import LTO_OPT_LEVELS, OPT_LEVELS
    from sushi_lang.compiler.ast_cache import AST_DIR, current_ast_file
    from sushi_lang.internals.parser import GRAMMAR_DIR, grammar_cache_file_name

    root = compiler_cache_root()
    if root is None or not hasattr(os, "geteuid"):
        return []
    keys = {CacheManager(root, opt_level=opt, overflow=mode, lto=lto).global_key
            for opt in OPT_LEVELS for mode in OverflowMode
            for lto in ((False, True) if opt in LTO_OPT_LEVELS else (False,))}
    grammar_file = grammar_cache_file_name()
    removed = _purge(root / STDLIB_DIR, stat.S_ISDIR, lambda entry: entry.name not in keys)
    removed += _purge(root / GRAMMAR_DIR, stat.S_ISREG,
                      lambda entry: entry.suffix == ".lark" and entry.name != grammar_file)
    removed += _purge(root / AST_DIR, stat.S_ISREG,
                      lambda entry: not current_ast_file(entry))
    return removed


def _purge(directory: Path, kind: Callable[[int], bool],
           old: Callable[[Path], bool]) -> list[Path]:
    """Delete each entry of `directory` of the `kind` that `old` selects. A directory
    that is missing or that is not the user's alone is not read."""
    try:
        st = os.lstat(directory)
    except OSError:
        return []
    if not stat.S_ISDIR(st.st_mode) or not owned_by_me(st):
        return []
    removed = []
    for entry in sorted(directory.iterdir()):
        try:
            st = os.lstat(entry)
            if not kind(st.st_mode) or not owned_by_me(st) or not old(entry):
                continue
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(entry)
            else:
                entry.unlink()
        except OSError:
            continue
        removed.append(entry)
    return removed
