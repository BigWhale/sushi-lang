"""The bundled stdlib modules: where each source module lives, and what it brings."""
from __future__ import annotations
import functools
from pathlib import Path
from typing import TYPE_CHECKING, AbstractSet, Any, Optional, Dict, Sequence
import re

from sushi_lang.internals.host import host_key

if TYPE_CHECKING:
    from sushi_lang.semantics.ast import Program
    from sushi_lang.semantics.slir.function import SlirFunction
    from sushi_lang.semantics.visibility import StdlibReach


# Bundled Sushi-SOURCE stdlib modules: `use <path>` maps to a .sushi file that is
# parsed and merged as an ordinary compilation unit (no .bc). Its generic free
# functions are collected and monomorphized like any user generic -- nothing is
# emitted unless a program instantiates one. Distinct from the .bc virtual-unit table
# in stdlib_linker.
_SRC_SUSHI_ROOT = Path(__file__).resolve().parent.parent / "sushi_stdlib" / "src_sushi"

# A module whose file differs per platform and architecture (#1089). The compiler has
# no conditional compilation: it selects a FILE, one per host, and every file declares
# the same names. The key is `<os>_<arch>` as `host_key()` spells the host.
PLATFORM_SOURCE_MODULES: Dict[str, Dict[str, Path]] = {
    "sys/platform": {
        key: _SRC_SUSHI_ROOT / "_platform" / f"{key}.sushi"
        for key in ("darwin_arm64", "linux_x86_64")
    },
}


def platform_source(module_path: str) -> Optional[Path]:
    """The file of a per-platform module for this host, or None when it has none."""
    return PLATFORM_SOURCE_MODULES[module_path].get(host_key())


SOURCE_STDLIB_MODULES: Dict[str, Path] = {
    "cli/args": _SRC_SUSHI_ROOT / "cli" / "args.sushi",
    "cli/term": _SRC_SUSHI_ROOT / "cli" / "term.sushi",
    "cli/unicode_tables": _SRC_SUSHI_ROOT / "cli" / "unicode_tables.sushi",
    "collections/iter": _SRC_SUSHI_ROOT / "collections" / "iter.sushi",
    "collections/sort": _SRC_SUSHI_ROOT / "collections" / "sort.sushi",
    "collections/strings": _SRC_SUSHI_ROOT / "collections" / "strings.sushi",
    "compression/zlib": _SRC_SUSHI_ROOT / "compression" / "zlib.sushi",
    "crypto/hmac": _SRC_SUSHI_ROOT / "crypto" / "hmac.sushi",
    "crypto/sha2": _SRC_SUSHI_ROOT / "crypto" / "sha2.sushi",
    "encoding/base64": _SRC_SUSHI_ROOT / "encoding" / "base64.sushi",
    "encoding/binary": _SRC_SUSHI_ROOT / "encoding" / "binary.sushi",
    "encoding/crc32": _SRC_SUSHI_ROOT / "encoding" / "crc32.sushi",
    "encoding/hex": _SRC_SUSHI_ROOT / "encoding" / "hex.sushi",
    "encoding/msgpack": _SRC_SUSHI_ROOT / "encoding" / "msgpack.sushi",
    "io/buf": _SRC_SUSHI_ROOT / "io" / "buf.sushi",
    "io/contracts": _SRC_SUSHI_ROOT / "io" / "contracts.sushi",
    "io/error": _SRC_SUSHI_ROOT / "io" / "error.sushi",
    "io/files": _SRC_SUSHI_ROOT / "io" / "files.sushi",
    "io/fs": _SRC_SUSHI_ROOT / "io" / "fs.sushi",
    "io/glob": _SRC_SUSHI_ROOT / "io" / "glob.sushi",
    "io/path": _SRC_SUSHI_ROOT / "io" / "path.sushi",
    "math": _SRC_SUSHI_ROOT / "math.sushi",
    "math/int": _SRC_SUSHI_ROOT / "math" / "int.sushi",
    "net/dns": _SRC_SUSHI_ROOT / "net" / "dns.sushi",
    "net/error": _SRC_SUSHI_ROOT / "net" / "error.sushi",
    "net/handle": _SRC_SUSHI_ROOT / "net" / "handle.sushi",
    "net/ip": _SRC_SUSHI_ROOT / "net" / "ip.sushi",
    "net/socket": _SRC_SUSHI_ROOT / "net" / "socket.sushi",
    "net/tcp": _SRC_SUSHI_ROOT / "net" / "tcp.sushi",
    "net/udp": _SRC_SUSHI_ROOT / "net" / "udp.sushi",
    "net/url": _SRC_SUSHI_ROOT / "net" / "url.sushi",
    "random": _SRC_SUSHI_ROOT / "random.sushi",
    "random/secure": _SRC_SUSHI_ROOT / "random" / "secure.sushi",
    "sys/env": _SRC_SUSHI_ROOT / "sys" / "env.sushi",
    "sys/process": _SRC_SUSHI_ROOT / "sys" / "process.sushi",
    "text/ascii": _SRC_SUSHI_ROOT / "text" / "ascii.sushi",
    "time": _SRC_SUSHI_ROOT / "time.sushi",
    "time/date": _SRC_SUSHI_ROOT / "time" / "date.sushi",
    "toolchain/slib": _SRC_SUSHI_ROOT / "toolchain" / "slib.sushi",
    "toolchain/unicode": _SRC_SUSHI_ROOT / "toolchain" / "unicode.sushi",
}
# A per-platform module is an ordinary source module on a host that has its file. On
# any other host the name stays known, and the injector says the host has no file.
SOURCE_STDLIB_MODULES.update({
    module: platform_source(module) or _SRC_SUSHI_ROOT / "_platform" / f"{host_key()}.sushi"
    for module in PLATFORM_SOURCE_MODULES
})


# The source modules that declare methods on the built-in types. A method of a built-in
# type needs no import (`docs/design/extension-visibility.md` R1), so a program that
# names one of these methods loads its module with no `use`. The load brings no name
# (R2): a name of the module still needs the import.
BUILTIN_TYPE_METHOD_MODULES = frozenset({
    "collections/iter", "collections/sort", "collections/strings", "encoding/binary",
    "math", "math/int", "text/ascii",
})


def stdlib_imports(program: 'Program') -> tuple[str, ...]:
    """The stdlib module of each `use <...>` of one unit, as written and in order. The
    parent directory of a path is not an import of it (#501)."""
    return tuple(use_stmt.path for use_stmt in program.uses if use_stmt.is_stdlib)


#: The need of the UTF-8 scans of `<collections/strings>` (`llvm_utf8_count`,
#: `llvm_utf8_char_range`), which the compiler calls outside a string method. It is no
#: identifier, so no method has this name.
CHAR_SCANS = "<char scans>"


def needs_char_scans(function: 'SlirFunction') -> bool:
    """Whether the backend calls a UTF-8 scan for this function or a function cut from it:
    a `CharRange` (a slice or an index of a string), or a `Len` that counts characters.
    SLIR comes after the typecheck, so a slice of an array needs no scan (#1395)."""
    from sushi_lang.semantics.slir import rvalues as r
    from sushi_lang.semantics.slir.statements import Assign
    return any(isinstance(stmt, Assign) and (isinstance(stmt.rvalue, r.CharRange)
                                             or (isinstance(stmt.rvalue, r.Len)
                                                 and stmt.rvalue.chars))
               for block in function.blocks for stmt in block.statements) \
        or any(needs_char_scans(lifted) for lifted in function.lifted)


def named_methods(program: 'Program') -> frozenset:
    """Every method name that one unit calls, or declares as an extension.

    A declaration counts, so that an extension which takes the name of a stdlib method
    on a built-in type meets that method and its refusal (C2).
    """
    from sushi_lang.semantics.ast import DotCall, ExtendDef, MethodCall
    from sushi_lang.semantics.ast_walk import walk_nodes

    names: set = set()

    def visit(node) -> bool:
        if isinstance(node, (MethodCall, DotCall)):
            names.add(node.method)
        elif isinstance(node, ExtendDef):
            names.add(node.name)
        return True

    walk_nodes(program, visit)
    return frozenset(names)


def builtin_type_method_bitcode(names: AbstractSet[str]) -> frozenset:
    """The stdlib modules whose bitcode holds a method of a built-in type named in
    `names`: the generator half of `<collections/strings>`. A build links such a module
    with no `use`, for the reason of R1. `CHAR_SCANS` links it too: it defines the UTF-8
    scans."""
    from sushi_lang.sushi_stdlib.src.collections.strings import METHOD_SPECS
    return (frozenset({"collections/strings"})
            if CHAR_SCANS in names or not names.isdisjoint(METHOD_SPECS) else frozenset())


# One `public extend` line: the target as written, then the method name, after `static`.
_DECLARED_METHOD = re.compile(
    r"public extend(?:@\([^)]*\))?\s+((?:[^\s(]*\([^)]*\)|[^\s(]+)(?:\[\w*\])*)"
    r"\s+(?:static\s+)?([A-Za-z_]\w*)\s*[@(]")
# A type that a module declares.
_DECLARED_TYPE = re.compile(
    r"^(?:public (?:opaque )?)?(?:struct|enum|error) ([A-Za-z_]\w*)", re.M)


def may_declare_methods(source: str, names: AbstractSet[str]) -> bool:
    """Can the stdlib module with this source text declare a method on a built-in type
    that is named in `names`? A quick answer that is never a wrong "no", so that a build
    parses a module only when the answer can be "yes". `builtin_type_method_names`
    gives the exact answer.

    A public extension starts its line with `public extend`, and a template goes on with
    its `@(...)` list (`public extend@(T) T[] map...`, #1442). A line whose method name
    this does not find answers "yes". A line whose target is a type that the module
    declares, with no type argument and no array suffix, is not on a built-in type.
    """
    own_types = set(_DECLARED_TYPE.findall(source))
    for line in source.splitlines():
        if not line.startswith("public extend"):
            continue
        declared = _DECLARED_METHOD.match(line)
        if declared is None:
            return True
        target, method = declared.groups()
        if target not in own_types and method in names:
            return True
    return False


def builtin_type_method_names(module: 'Program') -> frozenset:
    """The names of the public methods that one parsed stdlib module declares on the
    built-in types (R1)."""
    from sushi_lang.semantics.visibility import is_builtin_type
    return frozenset(
        extension.name
        for extension in [*module.extensions, *module.generic_extensions]
        if extension.is_public and is_builtin_type(extension.target_type))


def keep_builtin_type_methods(module: 'Program') -> None:
    """Reduce a parsed stdlib module to its methods on the built-in types (R1).

    A build loads a module for its methods when no unit imports it. That load brings no
    name (R2). So the types and the perks of the module are removed, with the methods,
    the perk implementations and the conversions that are declared on them, and its
    functions and constants become private. Nothing of the module then takes a name
    from a unit of the program, or hides one.
    """
    from sushi_lang.semantics.type_walk import spelled_names
    removed = {decl.name for decl in [*module.structs, *module.enums, *module.perks]}

    def keeps(decl) -> bool:
        spelled = {*spelled_names(decl.target_type),
                   *(spelled_names(decl.ret) if getattr(decl, "is_conversion", False)
                     else ())}
        return removed.isdisjoint(spelled) and getattr(decl, "perk_name", None) not in removed

    module.structs, module.enums, module.perks = [], [], []
    module.extensions = [decl for decl in module.extensions if keeps(decl)]
    module.generic_extensions = [decl for decl in module.generic_extensions if keeps(decl)]
    module.perk_impls = [decl for decl in module.perk_impls if keeps(decl)]
    module.generic_perk_impls = [decl for decl in module.generic_perk_impls if keeps(decl)]
    for decl in [*module.functions, *module.constants]:
        decl.is_public = False


def is_source_stdlib_module(module_path: str) -> bool:
    """True if `use <module_path>` resolves to a bundled Sushi-source module."""
    return module_path in SOURCE_STDLIB_MODULES


def resolve_source_stdlib_path(module_path: str) -> Optional[Path]:
    """Return the bundled .sushi Path for a source stdlib module, or None."""
    return SOURCE_STDLIB_MODULES.get(module_path)


@functools.lru_cache(maxsize=1)
def _source_stdlib_modules_by_path() -> Dict[Path, str]:
    """Each bundled source stdlib file, resolved one time, and its module."""
    return {path.resolve(): name for name, path in SOURCE_STDLIB_MODULES.items()}


def source_stdlib_module_of(filename: str) -> Optional[str]:
    """The source stdlib module whose bundled file is `filename`, or None."""
    try:
        resolved = Path(filename).resolve()
    except OSError:
        return None
    return _source_stdlib_modules_by_path().get(resolved)


def flat_stdlib_reach(units: Sequence[Any]) -> "StdlibReach":
    """The bundled stdlib units that the flat scope of each unit of the build reaches.

    A flat `use <m>` reaches `m`, and what `m` re-exports with a `public use`, to the end
    of the chain.
    """
    from sushi_lang.semantics.visibility import StdlibReach

    by_name = {unit.name: unit for unit in units}
    stdlib = frozenset(unit.name for unit in units
                       if unit.provenance is not None and not unit.from_library)

    def reexports(module_path: str) -> list:
        unit = by_name.get(module_path)
        if unit is not None and unit.ast is not None:
            return [use.path for use in unit.ast.uses if use.is_stdlib and use.is_public]
        return []

    flat = {}
    for unit in units:
        todo = ([use.path for use in unit.ast.uses if use.is_stdlib and use.alias is None]
                if unit.ast is not None else [])
        seen: set = set()
        while todo:
            module_path = todo.pop()
            if module_path not in seen:
                seen.add(module_path)
                todo.extend(reexports(module_path))
        flat[unit.name] = frozenset(seen)
    return StdlibReach(stdlib_units=stdlib, flat=flat)
