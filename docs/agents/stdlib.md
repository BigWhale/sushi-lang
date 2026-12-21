# Standard library: modules, homes and the rules for a change

This file holds the module list, the home module of each predefined enum, the re-export
chains, the I/O layering, the constructor vocabulary, and the rules for a change to the
stdlib or the toolchain tools. Read this file when you write a program that imports the
stdlib, or when you change `sushi_lang/sushi_stdlib/**` or `toolchain/`. The API of each
module is in `docs/stdlib/**`. The import tiers of methods (R1-R10) are in
`docs/agents/language-rules.md` (Extension visibility).

## Modules

Import syntax: `use <io/fs>`, `use <time>`. Available modules: `<default>`, `<time>`, `<time/date>`, `<math>`,
`<random>`, `<random/secure>`, `<sys/env>`, `<sys/process>`, `<io/buf>`, `<io/contracts>`, `<io/error>`,
`<io/files>`, `<io/fs>`, `<io/glob>`, `<io/path>`, `<collections/strings>`, `<collections/string_builder>`, `<collections/hashmap>`, `<collections/iter>`,
`<cli/args>`, `<cli/term>`, `<compression/zlib>`, `<crypto/hmac>`, `<crypto/sha2>`, `<encoding/base64>`, `<encoding/binary>`, `<encoding/crc32>`, `<encoding/hex>`, `<encoding/json>`, `<encoding/msgpack>`, `<encoding/toml>`, `<net/tcp>`, `<net/udp>`, `<net/dns>`,
`<net/ip>`, `<net/url>`, `<net/error>`, `<net/handle>`, `<text/ascii>`, `<toolchain/slib>`, `<toolchain/unicode>`. API details: `docs/stdlib/**`.
An import brings a module's NAMES; a method of a built-in type needs NO import (`s.len()`,
`s.lines()`, `xs.map(f)`, `b.is_ascii_digit()`, `.sort()`), see Extension visibility in
`docs/agents/language-rules.md`.

## Predefined enums and re-exports

**A predefined enum has a HOME, and the import gates the bare name (#574, Ruling 3)**:
`FileMode` -> `<io/fs>`; `IoError` -> `<io/error>`; `SeekFrom` -> `<io/contracts>`.
`StdError` stays global. The alias
holds it (`fs.FileMode.Read()`); the bare name with no import is an unknown-type error with the import
in the help, the `HashMap` rule. `FileError` (`src_sushi/io/error.sushi`), `NetError`
(`src_sushi/net/error.sushi`), `EnvError` (`src_sushi/sys/env.sushi`) and `ProcessError`
(`src_sushi/sys/process.sushi`) are no predefined enums: each is a `public error` declaration
of its module, and the ordinary unit rules apply. The import brings the name, and the help of
a missing import names the module only when the build loads its unit. A conversion into one
is declared only in its module (CE2519 names the module). The four predefined enums (`FileMode`, `SeekFrom`, `IoError`,
`StdError`) stay synthesized from `PREDEFINED_ENUMS` (`semantics/predefined_types.py`) in
`passes/collect/enums.py`. The three with a home are stamped (`EnumType.home_module`), and
the `namespaces` pass reads the stamp; `StdError` has no home. **The
home is reached through a `public use` (#586)**: `<io/contracts>` re-exports `<io/error>`;
`<io/fs>` and `<io/buf>` re-export `<io/contracts>`; `<net/tcp>` re-exports `<net/error>`,
`<net/handle>`, `<net/ip>` and `<io/contracts>`; `<net/udp>` re-exports `<net/error>`,
`<net/handle>` and `<net/ip>` (every address that leaves the net modules is an `IpAddr`:
`peer_ip()` answers `IpAddr | NetError`, `Datagram.peer` is one; `IpAddr.from_words` makes it from the numbers of `<net/socket>`, and `Datagram` is a struct of `<net/udp>`, not a predefined one); `<net/dns>` and `<net/ip>` re-export `<net/error>`;
`<io/files>` re-exports `<io/error>` (`public use` in its Sushi half). So `use <io/fs>` alone writes `| IoError`, `IoError.NotFound`,
`SeekFrom.Start` and `FileError.NotFound`, `fs.IoError` holds behind the alias, and
`use <net/tcp>` alone matches `IoError` from a read. `<sys/env>` and `<sys/process>` stay
their own homes. `<sys/process>` re-exports `<io/error>` (`public use` in its Sushi half),
because `chdir` and `getcwd` answer `FileError`. The conversions `FileError as IoError` and `NetError as
IoError` live in `io/error.sushi`, which imports `<net/error>` with a plain `use`: `use <io/fs>`
loads the `<net/error>` unit and does not bring the name `NetError`.
`close_socket` (the one guarded `sock_close`) and the perk `Socket` (`descriptor`, `static adopt`, and the
defaults `is_open`, `local_port`, `set_timeouts`, `share`) live in `<net/handle>`, not in `<net/error>`.
`TcpStream`, `TcpListener` and `UdpSocket` implement it and are opaque structs.

## I/O layering

**`<io/fs>` is the handle module**: `File`, `open()`, every File method, and the three
console handles `stdin`/`stdout`/`stderr` as `File` unit variables over descriptors 0, 1 and
2. `File` is a `public opaque struct`: outside `<io/fs>` no code constructs it with fields
or reads one (CE3025). `File.adopt(fd)` takes the ownership of an open descriptor, and
`descriptor()` gives the number and keeps the ownership. `<io/files>` is the layer under it -- path utilities and the `fd_*` primitives.
There is no `<io/stdio>` module, and `file`, `stdin`, `stdout` and `stderr` are not
keywords. **Positional and shared I/O**: `read_at(offset, count)` and
`write_at(offset, data)` take the offset as an ARGUMENT and move nothing, so they are the
answer for concurrent reads of one file. `share()` on a `File` and on each socket handle is
`dup(2)`: a plain-borrow receiver, and the answer is a second OWNER over a SHARED open
file description, so the offset is shared and each handle closes on its own drop. It is
concrete on `File`, and a default method of the perk `Socket` (`<net/handle>`) on the sockets. There is no
`Share` perk over the two: no generic needs it. The socket primitive is `sock_dup`, beside `fd_dup`.

**`<io/buf>` is the buffered layer, and it owns LINE ITERATION.** `BufReader@(R)` over
any `Reader`, `BufWriter@(W)` over any `Writer`, one system call per WINDOW. Both
constructors are statics named `new` (`BufReader.new(nom f, 8192)`,
`BufWriter.new(nom f, 8192)`) that TAKE the handle, and `R`/`W` come from the handle
argument in every position (#573), so `BufReader.new(nom f, 4096).lines()` needs no
annotation. Neither can fail, so neither carries a channel (no `??` at the call); the structs are declared `BufReader@(R: Reader)` and `BufWriter@(W: Writer)`.
`finish()` is `BufWriter`'s checked last drain and CONSUMES, a dropped one flushes and
loses the error. `r.lines()` takes the reader and answers `Lines@(R)`, whose `next()`
answers `Maybe@(Result@(string, IoError))` -- so `foreach(line?? in r.lines())` is the
line loop, and a `File` has none. Both buffered types implement the contract they wrap:
the contracts take `poke self` (ruling on #546), so a generic written over `Reader` takes
a `BufReader@(File)` and a `File` alike.

**`<io/contracts>` is what a handle can DO**: three perks and nothing else -- `Reader`
(`read`, `read_bytes`, and the DEFAULT methods `read_text` and `read_all`, which call
`read_bytes` and never `read`, so a `read()` that calls `self.read_text(max)` makes no
loop), `Writer` (`write`, `write_bytes`, `flush`) and `Seek` (`seek`).
`File` implements all three, `TcpStream` implements `Reader` and `Writer`, `TcpListener`
none. **Every contract method answers `IoError`**, and it must: a contract carries ONE
signature, `| Self` is refused and there is no associated type, so a method cannot answer `FileError` here and `NetError`
there. **A name has exactly one home** -- a perk method beside a concrete method of the
same name on one type is an error -- so `read`, `write`, `flush` and `seek` are the
contract's and not `File`'s. The line for the channel: a read, a write, a seek, `open()`
and `close()` answer `IoError`; construction, addressing and options keep the domain enum
(`connect`, `accept`, `peer_ip`, `set_timeouts`), and so do the path utilities
(`stat`, `walk`, `read_dir`) and the `fd_*` primitives. The conversions
`FileError as IoError` and `NetError as IoError` (`<io/error>`) turn those into `IoError`: the
stdlib calls them with `??`, and a user body that answers `IoError` may `??` either too. A contract WRITE
answers `~` and never a count: the primitives loop past a short write, and a discarded
value Result gets a warning at every bare-statement call site.

## Two results

**A stdlib function with two results answers a TUPLE** (PR #1142): the method `a.divmod(b)` (`<math>`,
each integer type, a bare `(T, T)`; a divisor of 0 traps, the same as `/`), `split_once` / `rsplit_once` (`Maybe@((string, string))`),
`enumerate` / `zip` / `partition` / `unzip` (`<collections/iter>`), HashMap `.pairs()`
(`Iterator@((K, V))`, beside `.entries()`), `<io/path>` `split` / `split_extension`,
`TcpStream.peer()`, `BufReader.into_parts()`, `decode_prefix`, `inflate_raw_prefix`. Two
BREAKING changes: `TcpListener.accept()` answers `(TcpStream, IpAddr) | NetError`, and
`MsgValue.Map` holds `(MsgValue, MsgValue)[]`. A generator row may name a tuple inside a
`Result`/`Maybe` (`get_tuple_type`, `type_definitions.py`, is the one layout; an unmappable
row type is CE0145); a BARE tuple answered by a generator is not supported -- a
`src_sushi/` function returns one with no restriction.

## Rules for a change to the stdlib
- **The constructor vocabulary (#571)**: a function that builds a value of a type from its
  arguments and allocates for it is a STATIC named `new` (`List.new()`, `BufReader.new(nom
  f, 8192)`); a function that DOES something -- opens, connects, decodes, reads a header --
  is a FREE FUNCTION named by its verb, with NO unit prefix (`connect`, not `tcp_connect`;
  the module is the namespace, `use <m> as m` tells two verbs apart, and a bare
  clash is an error). A verb's OBJECT stays (`parse_ip`, `parse_url`), and so do the `fd_*`/`sock_*`
  LAYER and `zlib_*` FORMAT prefixes.
- Editing `src/**`: `./sushic --build-stdlib` rebuilds at once; it is not needed for
  correctness (the compiler-source digest covers `src/`, and `ensure_stdlib_built`
  rebuilds a stale marker; the build writes only the marker and an empty symbol list). A `src_sushi` module is in the cache key through the dependency graph.
- A `string` argument of a C function crosses as a C string: the CALL SITE of the extern
  marshals it through `emit_cstr_arg` (the one seam — see the table above). Do not marshal
  inside a generated body.
- **`<math>` is Sushi source**: `src_sushi/math.sushi` (a `SOURCE_STDLIB_MODULES` row and a
  `BUILTIN_TYPE_METHOD_MODULES` row) holds the `f64` free functions and the constants
  (`PI`, `E`, `TAU`), which need `use <math>`, and the methods on the number types
  (`abs`, `min`, `max`, `divmod`), which need no import. `abs`, `min` and `max` are NOT free
  functions: there is no alias. `abs` of the smallest signed value follows `--overflow`
  (RE2032 under `trap`). The checked (`Maybe@(T)`), saturating and wrapping methods of the
  integer types (#1449) do NOT follow `--overflow`: they never trap, so their bodies never
  use an operator that can overflow (a guard before the operator, a 64-bit compute and an
  `as` cast, or a `llvm.*.sat` or `llvm.*.fix.sat` intrinsic of the `llvm` extern block).
- **`<random>` is Sushi source**: `src_sushi/random.sushi` (a `SOURCE_STDLIB_MODULES` row and
  a `_virtual_units` row) calls `random()` and `srandom()` of the C library through an
  `unsafe external` block. `rand()` gives 64 bits, `rand_f64()` gives `[0, 1)` with 53 bits,
  and `rand_range(min, max)` gives `[min, max)` with no bias (rejection sampling). When
  `min >= max`, `rand_range` stops with RE2026 (an `assert` in the module).
- **`<random/secure>` is Sushi source**: `src_sushi/random/secure.sushi` (a
  `SOURCE_STDLIB_MODULES` row and a `_virtual_units` row) calls `getentropy()` of the C
  library through a private `unsafe external` block. `getentropy()` gives at most 256 bytes
  for each call, so `fill_secure` fills a 256-byte scratch buffer for each chunk and copies it
  into the target. A negative count and a failure of `getentropy()` give `StdError.Error`.
- **`<default>` is Sushi source**: `src_sushi/default.sushi` (a `SOURCE_STDLIB_MODULES` row
  and a `_virtual_units` row) declares `public perk Default: static fn default() Self` and
  implements it for the ten number types (0), `bool` (`false`), `char` (`'\0'`), `string`
  (`""`), `T[]`, `Maybe@(T)` (`None`), `List@(T)` and `HashMap@(K, V)` (empty), and `StringBuilder` (empty). The generic
  implementations have no bound. The module imports `<collections/hashmap>` and
  `<collections/string_builder>`. `<cli/term>`, `<crypto/sha2>`, `<encoding/msgpack>` and
  `<encoding/crc32>` import `<default>` and implement it for their own types; never put
  `use <default>` in `<collections/string_builder>`. There is no
  derive, and `Default` is not a predefined perk. Without `use <default>`, `i32.default()`
  is CE2102, or CE3022 when another unit of the build imports `<default>`: a perk method
  on a concrete type needs the implementing unit in reach (R8, #1522).
- **`<time>` is Sushi source**: `src_sushi/time.sushi` (a `SOURCE_STDLIB_MODULES` row and a
  `_virtual_units` row) calls `nanosleep()` and `clock_gettime()` of the C library through an
  `unsafe external` block, and reads the clock ids, `TIMESPEC_SIZE` and `EINTR` from
  `<sys/platform>`. It is the first source module that imports `<sys/platform>`; the import
  stays in its unit, so a program with its own `EINTR` gets no clash. `sleep(Duration)` is
  the one sleep; a sleep stopped by a signal answers the remaining `Duration` (no retry). When
  `clock_gettime()` fails, `now`, `now_ns`, `monotonic_ns` and `Instant.now` stop with RE2026
  (an `assert` in the module). `Duration` (signed `i64` nanoseconds) and `Instant` are
  opaque structs; the `Duration` arithmetic saturates.
- **`<time/date>` is Sushi source**: `src_sushi/time/date.sushi` (a `SOURCE_STDLIB_MODULES`
  row and a `_virtual_units` row). `time` is a module and also the directory of
  `time/date`. It declares `DateTime` (UTC only), `Weekday` and `public error DateError`,
  and imports `<time>` for `Duration` and `now_ns()`. It calls no C function.
- **`<sys/env>` is Sushi source**: `src_sushi/sys/env.sushi` (a `SOURCE_STDLIB_MODULES` row
  and a `_virtual_units` row) calls `getenv()` and `setenv()` of the C library through an
  `unsafe external` block. `getenv` returns the `Maybe@(string)` of the extern: the
  boundary gives `None` for NULL and an owned copy for a value. `setenv` always overwrites.
  It reads `errno()` directly after the C call: `ENOMEM` (from `<sys/platform>`) stops with
  RE2026 (an `assert` in the module), and any other failure gives `EnvError.InvalidValue`.
  `EnvError` is a `public error` declaration of the module.
- **`<sys/process>` is Sushi source**: `src_sushi/sys/process.sushi` (a
  `SOURCE_STDLIB_MODULES` row and a `_virtual_units` row) holds `run`, `exit`, `getpid`,
  `getuid`, `chdir` and `getcwd`, and declares `ProcessError` (an `error` enum with
  `SpawnFailed`, `SignalReceived` and `InvalidUtf8(i64)`) and `ProcessOutput` (a `public struct`). The functions
  call the C library through an `unsafe external` block. `exit` is `public fn exit(i32 code) !`
  over the extern `fn exit(i32 code) ! = "exit"` (docs/design/never-return.md). `chdir` and `getcwd` answer `FileError`, with
  the variant from `errno()` through `FileError.from_errno` (`<io/error>`, the ONE
  errno-to-`FileError` map). `getcwd` uses a buffer of `PATH_MAX` bytes
  (`<sys/platform>`). `run(string cmd, ...string args) ProcessOutput | ProcessError` is a
  native `...T` (a bloom lends its source). It spawns with `posix_spawnp` and the extern
  variable `environ`, captures stdout and stderr in two `tmpfile()` streams, and retries
  `waitpid` on `EINTR`. A non-zero exit is data in `Ok`. A `tmpfile()` failure gives
  `SpawnFailed`; a failure of `fseek`, `ftell` or `fread` on a capture stream stops with
  RE2026 (an `assert` in the module). An own `exit`, `getpid`, `getuid`, `chdir` or
  `getcwd` beside a flat `use <sys/process>` gets CW3002.
- **`<io/files>` is Sushi source**: `src_sushi/io/files.sushi` (a `SOURCE_STDLIB_MODULES`
  row and a `_virtual_units` row) holds all path and descriptor functions, including
  `fd_write_str` (over `data.as_bytes()`, #1359). They call the C library through an
  `unsafe external` block, read platform values from `<sys/platform>`, and give errors
  through `FileError.from_errno`. An own function with the name of a function of
  `<io/files>`, beside a flat `use <io/files>`, gets CW3002. `<io/files>` compiles only
  on the hosts of `<sys/platform>` (macOS arm64, Linux x86_64).
- **`<net/socket>` is Sushi source**: `src_sushi/net/socket.sushi` (a `SOURCE_STDLIB_MODULES`
  row and a `_virtual_units` row) holds every `sock_*` function. It calls the C library
  through an `unsafe external` block, reads the socket constants and the struct layouts
  from `<sys/platform>`, and gives errors through `NetError.from_errno`. No Python
  generator and no `.bc` unit is left for it, and the compiler has no registry of free
  functions: every free function of the stdlib is Sushi source.
- **`<collections/strings>` is Sushi source, and the back end emits twelve methods**: the
  rows of `METHOD_SPECS` (`semantics/string_methods.py`) are `len`, `size`, `is_ascii`,
  `trim`, `tleft`, `tright`, `concat`, `strip_prefix`, `strip_suffix`, `get(a, b)`,
  `split_once` and `rsplit_once`. `backend/runtime/string_methods.py` emits `len`, `size`
  and `is_ascii` inline, and each other one as a function with internal linkage in the
  module that calls it. The stdlib has no `.bc` unit.
  `src_sushi/collections/strings.sushi` (a `SOURCE_STDLIB_MODULES` row, in
  `_virtual_units`) holds the methods written in Sushi (`parse_*`,
  `to_hex`/`to_bin`/`to_fixed`, the `trim_*_matches` and `trim_*_chars` methods,
  `find_from`, `ieq`, `upper`, `lower`, `cap`, `reverse`, `to_bytes`, `starts_with`,
  `ends_with`, `to_i32`, `to_i64`, `to_f64`, `sleft`, `sright`, `repeat`, `pad_left`,
  `pad_right`, `contains`, `find`, `find_last`, `count`, `replace`, and `join` of a
  `string[]`). A new string method goes in the Sushi file, and a name is in one place only
  (CE2097). A program that calls a
  method of the Sushi half loads the module as a unit with no `use`. A private `unsafe
  external` block declares the libc functions that the module calls: `snprintf` for
  `to_fixed` and `to_str_exact`, and `strtod`, `malloc` and `free` for `to_f64`. It
  re-exports `<collections/string_builder>` with `public use`, so the builder must not call
  a method of the Sushi half: that is an import cycle.
- **`<collections/string_builder>` is Sushi source**: `src_sushi/collections/string_builder.sushi`
  (a `SOURCE_STDLIB_MODULES` row and a `_virtual_units` row) holds `public opaque struct
  StringBuilder` and its six methods. It imports no I/O module and no other stdlib module.
  A stdlib module that needs only the builder imports this module, not `<collections/strings>`.
- Sushi-source modules go in `src_sushi/` + one `SOURCE_STDLIB_MODULES` entry + one
  `_virtual_units` entry; they are injected as ordinary units and need `public fn` on
  concrete exports and `public extend` on API methods. A module that declares methods on a
  built-in type is a row of `BUILTIN_TYPE_METHOD_MODULES` (`stdlib_registry.py`), so the build
  loads it when the program names one of its methods.
- **Toolchain tools** (Sushi programs that compile Sushi) live in top-level `toolchain/`
  (repo-only, never shipped): sources in `toolchain/src/`, built into `toolchain/bin/`
  (gitignored) by `./toolchain/build.py`. `sushic` delegates to a built tool when it
  exists (`--lib-info` → `slib-info`) and falls back to Python otherwise;
  `SUSHI_TOOLCHAIN=off` skips the tools, `SUSHI_TOOLCHAIN_BIN` overrides the directory.
  Contract: `toolchain/README.md`.

