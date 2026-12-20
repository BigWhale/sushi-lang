# sushi_stdlib

Standard library implementation. Two unrelated delivery mechanisms live here —
know which one your change belongs to before you start.

## 1. Compiled IR generators (`src/`)

The one bitcode unit left, `collections/strings`, is Python code under `src/` that
builds LLVM IR directly with `llvmlite.ir` (see e.g. `src/collections/strings/methods/search.py`). These are
NOT interpreted at compile time per-program — `build.py` runs them once to produce
per-platform bitcode:

```
sushi_stdlib/
  src/            generators: collections/, _platform/
  src_sushi/      bundled real-Sushi source modules (see section 2)
  dist/<platform>/  precompiled .bc, organized by module (e.g. dist/darwin/collections/strings.bc)
                    plus symbols.json: what those .bc files DEFINE
  build.py        drives src/ -> dist/<platform>/*.bc
```

`symbols.json` is read by CE5013, which refuses an `unsafe external "C"` that names a
symbol this build defines. A generated symbol is in no semantic table, so the list is
harvested where the bitcode is written and never kept by hand (#472). The three symbols
the backend emits INLINE are in no `.bc` at all; they are named in
`sushi_lang/semantics/externs_manifest.py`.

`dist/` is a build artifact (not authoritative — regenerate, don't hand-edit).
`sushi_lang/backend/stdlib_builder.py` keeps it fresh automatically: it hashes all
generator sources via `compute_stdlib_source_fingerprint()`
(`sushi_lang/compiler/fingerprint.py`) against a per-platform marker and rebuilds
on mismatch, or when `symbols.json` is absent, so editing a generator is picked up on the next `./sushic` invocation
with no manual step. `./sushic --build-stdlib` forces a rebuild regardless of the
fingerprint.

Only `darwin` and `linux` are built today (`dist/` currently has only `darwin/`
present locally). `src/_platform/` splits OS-specific declarations into
`darwin/` and `linux/`, dispatched via `get_platform_module()`; no
`windows/` yet (future work).

## 2. Bundled Sushi-source modules (`src_sushi/`)

A small second class of stdlib module ships as plain `.sushi` source, parsed and
compiled like user code instead of precompiled to bitcode. Among them:

- `collections/iter` (`src_sushi/collections/iter.sushi`) — generic combinators
  (`map`/`filter`/`fold`); nothing is emitted unless a program instantiates one.
- `encoding/msgpack` (`src_sushi/encoding/msgpack.sushi`) — a MessagePack
  decoder, and the first source module with CONCRETE public functions: an
  injected module is an ordinary compilation unit, so `public fn` exports work
  exactly as they do between user units.
- `toolchain/slib` (`src_sushi/toolchain/slib.sushi`) — a `.slib` metadata
  reader on top of the decoder, and the first source module that imports
  another source module (`encoding/msgpack`) plus a `.bc` module (`io/files`);
  the injection fixpoint in `compiler/pipeline.py` resolves both.
- `toolchain/unicode` (`src_sushi/toolchain/unicode.sushi`) — the reader of the
  Unicode Character Database files and the writer of `cli/unicode_tables` and of the
  conformance fixture of `graphemes`. `toolchain/bin/unicode-tables` uses it.
- `compression/zlib` (`src_sushi/compression/zlib.sushi`) — DEFLATE and the
  zlib container, and the first source module that both READS and WRITES a
  binary format. It is validated differentially against Python `zlib` in both
  directions, which is what makes a
  hand-written codec safe to trust.
- `io/path` (`src_sushi/io/path.sushi`) — lexical path algebra (`join`,
  `basename`, `dirname`, `extension`, `normalize`), mirroring Python's
  `posixpath`. The
  first source module that depends on a `.bc` string unit
  (`collections/strings`).
- `collections/strings` (`src_sushi/collections/strings.sushi`) — the Sushi
  half of the string module, a module with TWO halves: its built-in
  methods are the `.bc` unit of the same name, and this file adds the methods
  that are written in Sushi (the strict parses, the number formatters). One
  `use <collections/strings>` loads both. It is not in `_virtual_units`, because
  it has a `.bc`. It re-exports `collections/string_builder` with `public use`.
- `collections/string_builder` (`src_sushi/collections/string_builder.sushi`) —
  `StringBuilder`. It imports no I/O module and no other stdlib module, so a
  module that needs only the builder loads only this unit.
- `math` (`src_sushi/math.sushi`) — all of `<math>`: the `f64` functions (each
  one calls an LLVM intrinsic or the C library through an `unsafe external`
  block), the constants `PI`, `E` and `TAU`, and the methods `abs`, `min`, `max`
  and `divmod` on the number types. It has no `.bc`, so it is in `_virtual_units`.
- `math/int` (`src_sushi/math/int.sushi`) — the integer helpers on the eight
  integer types: `gcd`, `lcm`, `checked_lcm`, the `pow` family, `clamp` and
  `swap_bytes`. They are methods of built-in types, so
  a program loads the module only when it calls one. It has no `.bc`, so it is
  in `_virtual_units`.
- `random` (`src_sushi/random.sushi`) — all of `<random>`: `rand`, `rand_f64`,
  `rand_range` and `srand`, over `random()` and `srandom()` of the C library
  through an `unsafe external` block. It has no `.bc`, so it is in `_virtual_units`.
- `random/secure` (`src_sushi/random/secure.sushi`) — all of `<random/secure>`:
  `fill_secure`, `secure_bytes` and `secure_u64`, over `getentropy()` of the C library
  through an `unsafe external` block. It has no `.bc`, so it is in `_virtual_units`.
- `time` (`src_sushi/time.sushi`) — all of `<time>`: `sleep`, `now`,
  `monotonic_ns`, `now_ns`, `Duration` and `Instant`, over `nanosleep()` and
  `clock_gettime()` of the C library through an `unsafe external` block. It
  reads the clock ids, the `timespec` size and `EINTR` from `<sys/platform>`. It
  has no `.bc`, so it is in `_virtual_units`.
- `time/date` (`src_sushi/time/date.sushi`) — all of `<time/date>`: `DateTime`
  (UTC only), `Weekday` and `DateError`. It imports `<time>` for `Duration` and
  `now_ns()`, and calls no C function. It has no `.bc`, so it is in
  `_virtual_units`.
- `sys/env` (`src_sushi/sys/env.sushi`) — all of `<sys/env>`: `getenv` and
  `setenv`, over `getenv()` and `setenv()` of the C library through an
  `unsafe external` block. It reads `ENOMEM` from `<sys/platform>`. It has no
  `.bc`, so it is in `_virtual_units`.
- `sys/process` (`src_sushi/sys/process.sushi`) — all of `<sys/process>`:
  `run`, `exit`, `getpid`, `getuid`, `chdir` and `getcwd` call the C library
  through an `unsafe external` block, and the module declares `ProcessError`
  and `ProcessOutput`. `chdir` and `getcwd` answer `FileError` through
  `FileError.from_errno` of `io/error`. `getcwd` reads `PATH_MAX`, and `run`
  reads `EINTR`, the `fseek` whences, `POINTER_SIZE` and
  `SPAWN_FILE_ACTIONS_SIZE`, from `<sys/platform>`. It has no
  `.bc`, so it is in `_virtual_units`.
- `cli/args` (`src_sushi/cli/args.sushi`) — a command-line parser with the GNU rules:
  a `Command` table, `parse` and `parse_or_exit`, `Matches`, the generated help and the
  usage errors.
- `cli/term` (`src_sushi/cli/term.sushi`) — the terminal: `Term` (the colour decision,
  `paint`, and the size of the window with `ioctl(TIOCGWINSZ)` from `<sys/platform>`),
  `Style` and `Colour`, and `graphemes`, `width`, `width_cjk`, `visible_width`,
  `truncate`, `truncate_with`, `pad_right` and `pad_left`. It reads its Unicode data from
  `cli/unicode_tables`. It has no `.bc`, so it is in `_virtual_units`.
- `cli/unicode_tables` (`src_sushi/cli/unicode_tables.sushi`) — GENERATED by
  `toolchain/bin/unicode-tables`; data only. Only `cli/term` uses it. Do not edit it by
  hand: `tests/unit/test_unicode_table_hash.py` fails on a hand edit.
- `crypto/hmac` (`src_sushi/crypto/hmac.sushi`) — HMAC-SHA-256 and HMAC-SHA-512 of
  RFC 2104, and `tags_equal` for a check of two tags with no early exit.
- `crypto/sha2` (`src_sushi/crypto/sha2.sushi`) — the SHA-256 and SHA-512 digests of
  FIPS 180-4, one-shot and in pieces.
- `encoding/binary` (`src_sushi/encoding/binary.sushi`) — fixed-width
  unsigned integers in a `u8[]` and back, in either byte order, as extension
  methods on `u8[]`.
- `encoding/bytes` (`src_sushi/encoding/bytes.sushi`) — the byte helpers that the text
  decoders share. Only `encoding/json` and `encoding/toml` use it.
- `encoding/crc32` (`src_sushi/encoding/crc32.sushi`) — the CRC-32 of gzip, zip and
  PNG, from a 256-entry table.
- `encoding/hex` and `encoding/base64` (`src_sushi/encoding/hex.sushi`,
  `src_sushi/encoding/base64.sushi`) — the two text codecs of bytes.
- `io/fs` (`src_sushi/io/fs.sushi`) — composed file-system operations:
  `stat()` into a `FileStat` struct, recursive `walk`, `mkdir_all`,
  `remove_all`. Builds on `io/files` and `io/path`; the first source module
  that exports a `public struct`.
- `io/files` (`src_sushi/io/files.sushi`) — all of `<io/files>`: every function calls the C
  library through an `unsafe external` block and reads platform values from
  `<sys/platform>`. `fd_write_str` writes the string's bytes through `as_bytes()` with no
  copy (#1359). It has no `.bc`, so it is in `_virtual_units`.
- `text/ascii` (`src_sushi/text/ascii.sushi`) — the home of the page of the
  ASCII methods of `u8`. The methods are built in
  (`backend/types/primitives/chars.py`), so the module declares nothing.

A bundled module must compile WARNING-FREE: its diagnostics surface in every
program that imports it, and there is no per-unit suppression. CW2409 was
deleted from the compiler for exactly this reason (see
`internals/errors/warnings.py`).

Registration is two entries per module: `SOURCE_STDLIB_MODULES`
(`sushi_lang/semantics/stdlib_registry.py`) maps the import path to the bundled
file, and `_virtual_units` (`sushi_lang/backend/stdlib_linker.py`) tells the
linker the module has no `.bc`. Use this path for stdlib code that is generic
(an IR generator would hand-emit a monomorphization scheme the generic pipeline
does for free) or that is simply better written in Sushi than in llvmlite calls.

## Registry (`sushi_lang/semantics/stdlib_registry.py`)

`use <module_path>` becomes importable as a source module: add an entry to
`SOURCE_STDLIB_MODULES` pointing at the `.sushi` file. A module with one file per
platform and architecture (`<sys/platform>`, under `src_sushi/_platform/`) is an entry
in `PLATFORM_SOURCE_MODULES`; the compiler selects the host's file.

The compiler keeps no registry of free functions: every free function of the stdlib is
Sushi source, and a call of one is the call of a function of a unit. The one bitcode
unit, `collections/strings`, declares methods; their rows are `METHOD_SPECS`.
