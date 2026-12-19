"""Standard library linking utilities."""
from __future__ import annotations
from typing import AbstractSet, Iterable, TYPE_CHECKING
from pathlib import Path

import llvmlite.binding as llvm


if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen
    from sushi_lang.semantics.decl_table import DeclTable


def linked_stdlib_paths(imports: Iterable[str], methods: AbstractSet[str],
                        char_scans: bool) -> list[str]:
    """Every stdlib module that a build links, each once, in a stable order.

    Each stdlib module of `imports` (the `use <...>` of each unit, in order), then the
    bitcode of each method of a built-in type in `methods`. Such a method needs no import
    (`docs/design/extension-visibility.md` R1). `char_scans` adds the bitcode of the UTF-8
    scans (`CHAR_SCANS`). A module under a directory in the list is left out: the directory
    links its bitcode.
    """
    from sushi_lang.semantics.stdlib_registry import CHAR_SCANS, builtin_type_method_bitcode
    names = (methods | {CHAR_SCANS}) if char_scans else methods
    paths = dict.fromkeys([*imports, *sorted(builtin_type_method_bitcode(names))])
    return [path for path in paths
            if not any("/".join(path.split("/")[:depth]) in paths
                       for depth in range(1, path.count("/") + 1))]


def table_stdlib_paths(decls: DeclTable) -> list[str]:
    """The stdlib modules that the program of the declaration table links."""
    units = list(decls.units.values())
    return linked_stdlib_paths(
        [path for unit in units for path in unit.stdlib_imports],
        frozenset().union(*(unit.method_names for unit in units)),
        any(unit.char_scans for unit in units))


class StdlibLinker:
    """Manages stdlib module linking."""

    def __init__(self, codegen: LLVMCodegen):
        """Initialize the stdlib linker."""
        self.codegen = codegen
        self.stdlib_dir = Path(__file__).parent.parent / "sushi_stdlib" / "dist"
        self.platform = self._detect_platform()

    def _detect_platform(self) -> str:
        """Detect current platform for stdlib selection."""
        from sushi_lang.backend.platform_detect import get_current_platform

        platform = get_current_platform()
        if platform.is_darwin:
            return "darwin"
        elif platform.is_linux:
            return "linux"
        else:
            return "unknown"

    def link_stdlib_modules(self, llmod: llvm.ModuleRef, decls: DeclTable) -> None:
        """Link the stdlib .bc files that the program of `decls` needs into one LLVM IR module.

        The whole build's units arrive together and each .bc is linked ONCE. The
        monolithic path gives every unit the SAME module, so linking per unit linked
        one module's globals twice as soon as two units named the same import (#493).
        """
        seen: set[Path] = set()
        bc_files: list[Path] = []
        for unit_path in table_stdlib_paths(decls):
            for bc_path in self._resolve_stdlib_unit(unit_path):
                if bc_path not in seen:
                    seen.add(bc_path)
                    bc_files.append(bc_path)

        for bc_path in bc_files:
            with open(bc_path, 'rb') as f:
                bc_data = f.read()
                try:
                    stdlib_mod = llvm.parse_bitcode(bc_data)
                    llmod.link_in(stdlib_mod, preserve=True)
                except Exception as e:
                    # A stdlib .bc is compiler-produced; if it will not link, the build
                    # cannot succeed. Failing here beats printing a warning to stdout and
                    # continuing into an incoherent `cc` undefined-symbol error.
                    from sushi_lang.internals.errors import raise_internal_error
                    raise_internal_error(
                        "CE0007", detail=f"failed to link stdlib unit {bc_path}: {e}")

    # Virtual stdlib units that don't have .bc files (generic types emitted inline).
    # collections/iter is a bundled Sushi-SOURCE module (see stdlib_registry
    # SOURCE_STDLIB_MODULES): it is merged as a compilation unit and monomorphized
    # inline, so like the generic-provider units it resolves to no .bc.
    _virtual_units = {
        "cli/args",
        "cli/term",
        "cli/unicode_tables",
        "collections/hashmap",
        "collections/iter",
        "collections/sort",
        "collections/string_builder",
        "compression/zlib",
        "crypto/hmac",
        "crypto/sha2",
        "default",
        "encoding/base64",
        "encoding/binary",
        "encoding/bytes",
        "encoding/crc32",
        "encoding/hex",
        "encoding/json",
        "encoding/msgpack",
        "encoding/toml",
        "io/buf",
        "io/contracts",
        "io/error",
        "io/files",
        "io/fs",
        "io/glob",
        "io/path",
        "math",
        "math/int",
        "net/dns",
        "net/error",
        "net/handle",
        "net/ip",
        "net/socket",
        "net/tcp",
        "net/udp",
        "net/url",
        "random",
        "random/secure",
        "sys/env",
        "sys/platform",
        "sys/process",
        "text/ascii",
        "time",
        "time/date",
        "toolchain/slib",
        "toolchain/unicode",
    }

    def _resolve_stdlib_unit(self, unit_path: str) -> list[Path]:
        """Resolve stdlib unit path to .bc file(s)."""
        # Virtual units have no .bc files - they're emitted inline during codegen
        if unit_path in self._virtual_units:
            return []

        platform_dir = self.stdlib_dir / self.platform

        has_virtual_children = any(u.startswith(f"{unit_path}/") for u in self._virtual_units)
        dir_path = platform_dir / unit_path
        if dir_path.is_dir():
            bc_files = sorted(dir_path.glob("*.bc"))
            if bc_files:
                return bc_files
            if has_virtual_children:
                return []
            raise FileNotFoundError(
                f"Stdlib directory exists but contains no .bc files: <{unit_path}>\n"
                f"Platform: {self.platform}\n"
                f"The stdlib may not be built. Try running: ./sushic --build-stdlib"
            )

        if has_virtual_children:
            return []

        bc_path = platform_dir / f"{unit_path}.bc"
        if bc_path.exists():
            return [bc_path]

        available_units = self._list_available_stdlib_units(platform_dir)
        if available_units:
            available_str = ', '.join(f"<{u}>" for u in sorted(available_units))
            raise FileNotFoundError(
                f"Stdlib unit not found: <{unit_path}>\n"
                f"Platform: {self.platform}\n"
                f"Available units: {available_str}\n"
                f"Note: Use angle brackets like 'use <io/stdio>' for stdlib imports\n"
                f"Hint: Try running './sushic --build-stdlib' to build stdlib for your platform"
            )
        else:
            raise FileNotFoundError(
                f"Stdlib unit not found: <{unit_path}>\n"
                f"No stdlib units are available. Try running: ./sushic --build-stdlib"
            )

    def _list_available_stdlib_units(self, stdlib_dist: Path) -> list[str]:
        """List all available stdlib units for error messages."""
        available = []

        available.extend(self._virtual_units)

        for bc_file in stdlib_dist.rglob("*.bc"):
            rel_path = bc_file.relative_to(stdlib_dist)
            unit_path = str(rel_path.with_suffix('')).replace('\\', '/')
            available.append(unit_path)

        for subdir in stdlib_dist.iterdir():
            if subdir.is_dir() and list(subdir.glob("*.bc")):
                available.append(subdir.name)

        return available
