"""The stdlib modules, and the list of them that a build links."""
from __future__ import annotations
from typing import Iterable


def linked_stdlib_paths(imports: Iterable[str]) -> list[str]:
    """Every stdlib module that a build links, each once, in a stable order: each stdlib
    module of `imports` (the `use <...>` of each unit, in order). A module under a
    directory in the list is left out.
    """
    paths = dict.fromkeys(imports)
    return [path for path in paths
            if not any("/".join(path.split("/")[:depth]) in paths
                       for depth in range(1, path.count("/") + 1))]


class StdlibLinker:
    """The table of the stdlib modules."""

    # The stdlib modules. None has a `.bc` file. A generic type is emitted inline, and
    # a bundled Sushi-SOURCE module (see stdlib_registry SOURCE_STDLIB_MODULES) is merged
    # as a compilation unit.
    _virtual_units = {
        "cli/args",
        "cli/term",
        "cli/unicode_tables",
        "collections/hashmap",
        "collections/iter",
        "collections/sort",
        "collections/string_builder",
        "collections/strings",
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

    @classmethod
    def is_known_unit(cls, unit_path: str) -> bool:
        """True if `unit_path` is a stdlib module, or a directory of stdlib modules."""
        return unit_path in cls._virtual_units or any(
            unit.startswith(f"{unit_path}/") for unit in cls._virtual_units)
