"""The per-user cache of the parsed AST of each bundled stdlib module.

A warm build reads the AST of a stdlib module from this cache and does not parse the
source again. One file holds one module: `<cache>/ast/<module with "/" as "__">.ast`. Its
first line is the key, then the pickle of the `Program`. The key is the digest of the
compiler sources, the Python version, the module path and the source text, so an edit to
any of them names another key, and the file is written again.

The file is a pickle, so it is read only from a directory and a file that the user owns
and that no other user can write (the rule of the grammar cache, `internals/parser.py`).
Each failure is a miss, and a failed write leaves the cache as it was.
"""
from __future__ import annotations

import hashlib
import os
import pickle
import stat
import sys
import tempfile
from pathlib import Path
from typing import Optional

from sushi_lang.internals.user_cache import compiler_cache_dir, owned_by_me
from sushi_lang.semantics.ast import Program

#: The directory of the cache under `~/.sushi/cache/compiler/`.
AST_DIR = "ast"
#: The suffix of a cache file.
AST_SUFFIX = ".ast"


def ast_file_name(module_path: str) -> str:
    """The name of the cache file of one module: `io/fs` gives `io__fs.ast`."""
    return module_path.replace("/", "__") + AST_SUFFIX


def ast_key(module_path: str, source: str) -> str:
    """The key of the AST of `module_path` with this `source`, for this compiler."""
    from sushi_lang.compiler.fingerprint import compute_compiler_source_fingerprint
    hasher = hashlib.sha256()
    for part in (compute_compiler_source_fingerprint(),
                 "%d.%d" % sys.version_info[:2], module_path, source):
        hasher.update(part.encode("utf-8"))
        hasher.update(b"\0")
    return hasher.hexdigest()


def _read_key(f) -> Optional[str]:
    """The key line of an open cache file that the user owns, or None."""
    st = os.fstat(f.fileno())
    if not stat.S_ISREG(st.st_mode) or not owned_by_me(st):
        return None
    try:
        return f.readline().decode("ascii").rstrip("\n")
    except UnicodeDecodeError:
        return None


def current_ast_file(path: Path) -> bool:
    """Whether `path` is the cache file of a stdlib module with the key of its current
    source. `--purge-old-cache` deletes each other file."""
    from sushi_lang.semantics.stdlib_registry import SOURCE_STDLIB_MODULES
    modules = {ast_file_name(module): module for module in SOURCE_STDLIB_MODULES}
    module = modules.get(path.name)
    if module is None:
        return False
    try:
        source = SOURCE_STDLIB_MODULES[module].read_text(encoding="utf-8")
        with open(path, "rb") as f:
            return _read_key(f) == ast_key(module, source)
    except OSError:
        return False


def load_stdlib_ast(module_path: str, source: str) -> Optional[Program]:
    """The cached AST of `module_path` for `source`, or None on any miss."""
    directory = compiler_cache_dir(AST_DIR)
    if directory is None:
        return None
    try:
        with open(directory / ast_file_name(module_path), "rb") as f:
            if _read_key(f) != ast_key(module_path, source):
                return None
            program = pickle.load(f)
    except Exception:
        return None
    return program if isinstance(program, Program) else None


def store_stdlib_ast(module_path: str, source: str, program: Program) -> None:
    """Write the AST of `module_path` to a temporary file, then rename it over the cache
    file. The rename is atomic, so a parallel build reads the old file or the new one."""
    directory = compiler_cache_dir(AST_DIR)
    if directory is None:
        return
    try:
        data = pickle.dumps(program, protocol=pickle.HIGHEST_PROTOCOL)
        fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=".ast-", suffix=".tmp")
    except Exception:
        return
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(ast_key(module_path, source).encode("ascii") + b"\n")
            f.write(data)
        os.replace(tmp_name, directory / ast_file_name(module_path))
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
