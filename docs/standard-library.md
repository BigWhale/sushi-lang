# Sushi Standard Library

Complete reference for Sushi's standard library modules and types.

## Table of Contents

### Core Types
- [Result@(T, E)](stdlib/core/result.md) - Error handling for fallible operations
- [Maybe@(T)](stdlib/core/maybe.md) - Optional values
- [Default](stdlib/core/default.md) - The perk `Default` (`static fn default() Self`) and its
  implementations for the standard types (`use <default>`)
- `Own@(T)` - One value on the heap, with one owner (`Own.alloc`, `get`, `destroy`,
  `clone`). No import is necessary. See [Memory Management](memory-management.md).

### Collections
- [List@(T)](stdlib/collections/list.md) - Dynamic growable array
- [HashMap@(K, V)](stdlib/collections/hashmap.md) - Hash table with open addressing
- [Arrays](stdlib/collections/arrays.md) - Fixed and dynamic array methods
- [Strings](stdlib/collections/strings.md) - String manipulation methods and the number formatters
- [StringBuilder](stdlib/collections/string_builder.md) - Collects text and makes one string at the end (`use <collections/string_builder>`)
- [Sorting](stdlib/collections/sort.md) - `sort`, `sort_by` and `binary_search` as methods on `T[]`
- [Iter combinators](stdlib/collections/iter.md) - `map`/`filter`/`fold` as methods on `List@(T)` and `T[]`, the free functions, `compose`, and the tuple combinators `enumerate`/`zip`/`partition`/`unzip`

### Text
- [ASCII bytes](stdlib/text/ascii.md) - ASCII classes and case maps on `u8` (`is_ascii_digit`, `is_ascii_alpha`, `to_ascii_lower`, `hex_value`, ...)

### Encoding and Compression
- [Compression (zlib)](stdlib/compression/zlib.md) - DEFLATE and the zlib container (RFC 1950/1951)
- [Base64](stdlib/encoding/base64.md) - Base64 text of bytes and back (RFC 4648)
- [Binary](stdlib/encoding/binary.md) - Fixed-width integers in a byte array, in either byte order
- [CRC-32](stdlib/encoding/crc32.md) - The CRC-32 check value of bytes (gzip, zip, PNG)
- [Hex](stdlib/encoding/hex.md) - Hexadecimal text of bytes and back
- [JSON](stdlib/encoding/json.md) - JSON decoder and encoder (RFC 8259), and the perks `ToJson` and `FromJson`
- [MessagePack](stdlib/encoding/msgpack.md) - MessagePack decoder and encoder
- [TOML](stdlib/encoding/toml.md) - TOML 1.1.0 decoder and encoder
- [Slib reader](stdlib/toolchain/slib.md) - `.slib` header and metadata reader

### Command line
- [Args](stdlib/cli/args.md) - A command-line parser with commands, flags, options, positionals, help and usage errors
- [Term](stdlib/cli/term.md) - Colour, the size of the window, and the width, truncation and padding of text on the screen

### Cryptography
- [HMAC](stdlib/crypto/hmac.md) - HMAC-SHA-256 and HMAC-SHA-512 tags (RFC 2104)
- [SHA-2](stdlib/crypto/sha2.md) - The SHA-256 and SHA-512 digests of bytes (FIPS 180-4)

### I/O Operations
- [Console I/O](stdlib/io/console.md) - println, print, stdin/stdout/stderr
- [File I/O](stdlib/io/files.md) - File operations with error handling
- [Path algebra](stdlib/io/path.md) - Lexical path manipulation (join, basename, dirname, extension, split, split_extension, normalize)
- [File-system ops](stdlib/io/fs.md) - stat, recursive walk, mkdir_all, remove_all
- [Glob](stdlib/io/glob.md) - Glob patterns (matches, glob)
- [I/O contracts](stdlib/io/contracts.md) - `Reader`, `Writer`, `Seek`: what a handle can do
- [I/O errors](stdlib/io/error.md) - `IoError` and `FileError`, the error vocabulary of the io modules
- [Buffered I/O](stdlib/io/buf.md) - `BufReader`, `BufWriter`: one system call per window

### Networking

- [Socket primitives](stdlib/net/socket.md) - the raw BSD calls
- [Net errors](stdlib/net/error.md) - `NetError`, the error vocabulary of the net modules
- [Socket handles](stdlib/net/handle.md) - `Socket`, the perk of every socket handle, and `close_socket`, the one release of a socket descriptor
- [TCP](stdlib/net/tcp.md) - `TcpStream` and `TcpListener`
- [UDP](stdlib/net/udp.md) - `UdpSocket`, send_to and recv_from
- [DNS](stdlib/net/dns.md) - a host name resolved into typed addresses
- [IP addresses](stdlib/net/ip.md) - `IpAddr`, parse and format, both families
- [URLs](stdlib/net/url.md) - lexical URL splitting

### System Modules
- [Math](stdlib/system/math.md) - Mathematical operations (abs, min, max, sqrt, pow, trig, the `divmod` method, and the integer helpers of `<math/int>`)
- [Random](stdlib/system/random.md) - Pseudo-random number generation (rand, rand_range, rand_f64, srand) and secure random bytes
- [Time](stdlib/system/time.md) - Sleep, the wall clock, the monotonic clock, `Duration` and `Instant`
- [Date](stdlib/system/date.md) - `DateTime`, an instant in UTC with its calendar date
- [Environment](stdlib/system/env.md) - Environment variables and system information
- [Process Control](stdlib/system/process.md) - Process management (getcwd, chdir, exit, getpid, getuid)
- [Platform](stdlib/system/platform.md) - Platform detection and OS-specific utilities

## Quick Reference

### Importing Modules

An import brings NAMES: functions, constants, types and perks. It never brings a method.
Every stdlib method on a built-in type (a primitive, `string`, an array, `List@(T)`,
`Own@(T)`, `Maybe@(T)`, `Result@(T, E)`) is available in every unit with no import:
`s.len()`, `s.lines()`, `n.to_hex()`, `xs.map(f)`, `xs.sort()`, `buf.read_u16_le(0)`,
`b.is_ascii_digit()`. A type that a module declares (`HashMap@(K, V)`, `File`,
`BufReader@(R)`) needs the import for its NAME and its static methods (`HashMap.new()`),
and its public methods travel with it: a unit that receives a value of the type calls
them with no import. The design record is
[Extension visibility](design/extension-visibility.md).

```sushi
use <cli/args>            # Command-line parser: commands, flags, options, help
use <cli/term>            # Colour, window size, text width, truncation and padding
use <collections/strings>  # StringBuilder, through a public use
use <collections/string_builder>  # StringBuilder, with no other module
use <collections/hashmap>  # HashMap@(K, V)
use <collections/iter>     # The free combinators (map/filter/fold/compose/enumerate/zip)
use <compression/zlib>     # DEFLATE and the zlib container
use <crypto/hmac>          # HMAC-SHA-256 and HMAC-SHA-512
use <crypto/sha2>          # SHA-256 and SHA-512 digests of bytes
use <default>              # The perk Default: T.default()
use <encoding/base64>      # Base64 encode and decode
use <encoding/crc32>       # CRC-32 of bytes
use <encoding/hex>         # Hex encode and decode
use <encoding/json>        # JSON decoder and encoder, ToJson, FromJson
use <encoding/msgpack>     # MessagePack decoder and encoder
use <encoding/toml>        # TOML 1.1.0 decoder and encoder
use <io/buf>               # BufReader, BufWriter: buffered over any handle
use <io/contracts>         # Reader, Writer, Seek (re-exports <io/error>)
use <io/error>             # IoError, FileError -- brought by <io/fs>, <io/buf>, <io/files>
use <io/files>             # the path utilities and the fd_* primitives
use <io/path>              # Lexical path manipulation
use <io/glob>              # Glob patterns: matches, glob
use <io/fs>                # File, open, stdin/stdout/stderr, stat, walk, mkdir_all
use <net/socket>           # the raw socket calls
use <net/error>            # NetError -- brought by <net/tcp>, <net/udp>, <net/dns>, <net/ip>
use <net/tcp>              # TcpStream, TcpListener
use <net/udp>              # UdpSocket
use <net/dns>              # resolve a host name
use <net/ip>               # IpAddr, parse and format
use <net/url>              # split a URL
use <toolchain/slib>       # read the header and metadata of a .slib
use <math>                 # Math functions
use <random>               # Random number generation
use <random/secure>        # Random bytes from the operating system
use <time>                 # sleep, the clocks, Duration, Instant
use <time/date>            # DateTime in UTC
use <sys/env>              # Environment variables
use <sys/process>          # Process control
```

### Common Patterns

#### Error Handling

```sushi
use <io/fs>

# Using ?? operator for propagation. The channel is the one open() answers,
# so a read propagates through it with no conversion in the middle.
fn read_config() string | IoError:
    let File f = open("config.txt", FileMode.Read())??
    return Result.Ok(f.read_all()??)

# Using pattern matching
match parse_number("42"):
    Result.Ok(n) -> println("Got: {n}")
    Result.Err(_) -> println("Parse failed")

# Using .realise() for defaults
let i32 port = parse_number(text).realise(8080)
```

#### Optional Values

```sushi
# Safe array access
match arr.get(0):
    Maybe.Some(first) -> println("First: {first}")
    Maybe.None() -> println("Array empty")

# String searching
let string text = "hello world"
let Maybe@(i32) pos = text.find("world")
```

#### Collections

```sushi
use <collections/hashmap>

# List@(T) - no import required
let List@(i32) numbers = List.new()
numbers.push(1)
numbers.push(2)
numbers.push(3)

# HashMap@(K, V) - requires import
let HashMap@(string, i32) ages = HashMap.new()
ages.insert("Alice", 30)
match ages.get("Alice"):
    Maybe.Some(age) -> println("Age: {age}")
    Maybe.None() -> println("Not found")

# Arrays - built-in
let i32[] arr = from([1, 2, 3])
arr.push(4)
foreach(n in arr.iter()):
    println(n)
```

#### String Processing

```sushi
# A string method needs no import.
let string text = "  Hello World  "
let string clean = text.trim().lower()  # "hello world"

let List@(string) parts = "a,b,c".split(",").clone_each().collect()
let string joined = parts.join(",")  # "a,b,c"

let (key, value) = "port=8080".split_once("=").realise(("", ""))  # "port", "8080"

let string path = "/home/user/file.txt"
let string filename = path.strip_prefix("/home/user/")  # "file.txt"
```

#### File I/O

```sushi
use <io/fs>

# Reading files. A handle closes itself at the end of the arm, so nothing
# calls close(), and every read answers IoError. A read changes the handle,
# so the binding is `poke f`: a bare binding is a read-only view (CE2414).
match open("data.txt", FileMode.Read()):
    Result.Ok(poke f) ->
        match f.read_all():
            Result.Ok(content) -> println(content)
            Result.Err(_) -> println("Read failed")
    Result.Err(IoError.NotFound) ->
        println("File not found")
    Result.Err(_) ->
        println("Other error")

# Writing files
match open("output.txt", FileMode.Write()):
    Result.Ok(poke f) ->
        match f.writeln("Mostly Harmless"):
            Result.Ok(_) -> println("written")
            Result.Err(_) -> println("Failed to write")
    Result.Err(_) ->
        println("Failed to open")

```

A buffered writer is better when the loop is long: one system call per window, not one
per line. `BufWriter` comes from `<io/buf>`. Each call answers `IoError`, so `??` goes in
a function that has the `| IoError` channel, not in `main`: `main` is bare, and a `??`
there is [CE0131](error-catalog.md#ce0131):

```sushi
use <io/fs>
use <io/buf>

fn greet() ~ | IoError:
    let BufWriter@(File) out = BufWriter.new(nom stdout.share()??, 8192)
    out.writeln("Mostly Harmless")??
    out.finish()??
    return Result.Ok(~)
```

## Module Overview

### Collections

**List@(T)** - Generic dynamic array (built-in, no import required):
- Construction: `List.new()`, `List.with_capacity()`
- Access: `get()`, `len()`, `is_empty()`, `capacity()`
- Modification: `push()`, `pop()`, `insert()`, `remove()`, `clear()`
- Capacity: `reserve()`, `shrink_to_fit()`
- Iteration: `iter()` for foreach loops
- Copy and inspection: `clone()`, `debug()`
- Memory: `free()`, `destroy()`

**HashMap@(K, V)** - Generic hash table (`use <collections/hashmap>`):
- Construction: `HashMap.new()`
- Operations: `insert()`, `get()`, `get_or_insert()`, `remove()`, `contains_key()`
- Size: `len()`, `is_empty()`, `tombstone_count()`, `rehash()`
- Iteration: `keys()`, `values()`, `entries()`, `pairs()` (each item a `(K, V)` tuple)
- Automatic resizing at 0.75 load factor
- Copy and inspection: `clone()`, `debug()`
- Memory: `free()`, `destroy()`

**Arrays** - Built-in array support:
- Fixed arrays: `i32[10]`
- Dynamic arrays: `i32[]` with `from([...])`
- Literals: `from([1, 2, 3])`, a repeated element `[0; 8]`, a range element `[0..=4]`
- Reading: `len()`, `get()`, `first()`, `last()`, `contains()`, `index_of()`, `iter()`
- Growing and shrinking (dynamic only): `push()`, `pop()`, `clear()`, `truncate()`,
  `capacity()`, `extend()`, `extend_range()`
- In place: `fill()`, `reverse()`, `swap()`; `resize()` (dynamic only)
- Numeric reductions: `min()`, `max()`, `add_up()`
- Sorting (dynamic only): `sort()`, `sort_by()`, `binary_search()`
- Copies: `clone()`, `s(start, end)`, `ss(start, count)`; the hash: `hash()`
- Memory (dynamic only): `free()`, `destroy()`
- Safe access with `get()` returns `Maybe@(T)`
- Unsafe direct indexing: `arr[i]`
- Indexed assignment: `arr[i] := v` (bounds-checked; the element it replaces is freed)

**Strings** - methods on `string`, with no import:
- Inspection, slicing, transformation, padding, stripping
- Splitting/joining (`split_once`, `rsplit_once` answer a `Maybe` of a pair), case conversion, parsing
- UTF-8 aware where needed
- `use <collections/strings>` brings the `StringBuilder` type, not the methods. The home of
  the type is `<collections/string_builder>`, which imports no I/O module

**Iter combinators** - higher-order functions (the free functions need `use <collections/iter>`):
- Methods on `List@(T)` and on `T[]`, with no import: `xs.map(f)`, `xs.filter(pred)`, `xs.fold(init, f)`.
  Each is bare: it takes bare functions and answers the value itself, not a `Result`, so
  no `??` follows the call. `filter` accepts an owning element type: it clones each
  element that it keeps
- Free functions over `List@(T)`: `map(xs, f)`, `filter(xs, pred)`, `fold(xs, init, f)`,
  and `compose(nom g, nom f)`
- Tuple combinators: `enumerate`, `zip`, `partition` (free functions and methods) and
  `unzip` (a free function); each answers a `List` of tuples or a tuple of `List`s
- Written in Sushi (a source stdlib module, no bitcode)
- Pass a lambda with typed parameters (`|i32 x| ...`) or a function reference

### Compression (`use <compression/zlib>`)

**zlib** - DEFLATE and the RFC 1950 container, written in Sushi (no C library, no FFI):
- `zlib_compress(src, level)`, `zlib_uncompress(src)` - the container, with an Adler-32 trailer
- `deflate_raw(src, level)`, `inflate_raw(src)` - a bare RFC 1951 stream;
  `inflate_raw_prefix(src)` also answers the count of input bytes the stream used
- `adler32(data)`, `e.text()` on a `ZError` - the checksum, and one stable line per error
- The decoder reads stored, fixed and dynamic blocks; the encoder emits stored and fixed
  only, so its ratio is short of a full encoder's

### I/O (`use <io/fs>`, `use <io/files>`)

**Console I/O:**
- `println()`, `print()` - Output with/without newline
- `stdin.readln()` - `Result@(Maybe@(string), IoError)`: one line, `Maybe.None` at the
  end of input, or an `Err` when the read fails
- `stdin`, `stdout`, `stderr` - `File` unit variables (`public var`) over descriptors 0, 1 and 2

**File I/O:**
- `open()` - Open files with Read/Write/Append modes
- One read: `read(max)` / `read_bytes(max)`; one character: `readch()`; the whole file:
  `read_all()` / `read_all_bytes()`; one line: `readln()`; writing: `write()` /
  `write_bytes()` / `writeln()`; the position: `seek()` / `tell()`
- `close()` CONSUMES the handle, and is only needed where the failure has to be SEEN --
  a `File` closes itself when its owner leaves scope
- Every read, write, seek, `open()` and `close()` answers `IoError`; the path utilities
  and the `fd_*` primitives keep `FileError`
- `FileMode`, `FileError`, `IoError` and `SeekFrom` all come with `use <io/fs>`. The
  import of the module that declares a type (or is the home of a predefined enum) brings
  its name, and `<io/fs>` re-exports (`public use`) the modules of the other three

**Buffered I/O** (`use <io/buf>`):
- `BufReader.new(nom src, cap)` / `BufWriter.new(nom dst, cap)` - one system call per WINDOW
- `r.lines()` answers a `Lines@(R)`, which `foreach` walks:
  `foreach(line?? in r.lines())`
- `r.into_parts()` answers the handle and the buffered bytes that were not read

### Math (`use <math>`)

The module is Sushi source (`src_sushi/math.sushi`). The functions use one name each (no
type-suffixed variants):
- Absolute value / min / max: the methods `x.abs()`, `a.min(b)` and `a.max(b)` on the
  number types, with no import (the argument has the type of the receiver; `abs` has no
  unsigned form; `abs` of the smallest signed value follows `--overflow`; a float `min`
  and `max` ignore a NaN on one side)
- Integer division: the method `a.divmod(b)` answers `(a / b, a % b)` on each integer type,
  with no import; a divisor of 0 stops the program, the same as `/`
- Floating-point (f64): `sqrt()`, `pow()`, `floor()`, `ceil()`, `round()`, `trunc()`
- Trigonometry: `sin()`, `cos()`, `tan()`, `asin()`, `acos()`, `atan()`, `atan2()`
- Hyperbolic: `sinh()`, `cosh()`, `tanh()`
- Exponential / logarithm: `exp()`, `exp2()`, `log()`, `log2()`, `log10()`
- Utility: `hypot()`
- Constants: `PI`, `E`, `TAU`
- Integer helpers (`<math/int>`, no import): `a.gcd(b)`, `a.lcm(b)` and `a.checked_lcm(b)`
  (the result is the unsigned twin), `a.pow(e)` with `checked_pow`, `saturating_pow`
  and `wrapping_pow` (`e` is a `u32`), `a.clamp(lo, hi)` (the bounds are put in
  order first), `a.swap_bytes()`, and `a.rotate_left(n)` and `a.rotate_right(n)` (`n` is
  a `u32`, taken modulo the width) on each integer type; `a.clamp(lo, hi)` also on `f32`
  and `f64` (a NaN value or a NaN bound gives NaN)
- Integer limits (built-in, no import): `T.min_value()` and `T.max_value()` on each
  integer type, one constant at the call
- Signed saturating (built-in, no import): `a.saturating_neg()` and `a.saturating_abs()` on
  `i8` to `i64`; the smallest value gives the largest value
- Floor division (built-in, no import): `a.div_floor(b)` rounds the quotient toward
  negative infinity, and `a.rem_floor(b)` has the sign of `b`, on each integer type; a
  divisor of 0 stops the program, the same as `/`; `a.checked_div_floor(b)` and
  `a.checked_rem_floor(b)` give `Maybe.None()` there

### Time (`use <time>`)

The module is Sushi source (`src_sushi/time.sushi`).

Sleep:
- `sleep(Duration)` - Sleep for a duration, for example `sleep(Duration.from_millis(50))`

Clocks:
- `now()` - Wall-clock time, in seconds since the Unix epoch (`i64`)
- `now_ns()` - Wall-clock time, in nanoseconds since the Unix epoch (`i64`)
- `monotonic_ns()` - A monotonic clock in nanoseconds (`i64`), for intervals

Types:
- `Duration` - A signed span of time in `i64` nanoseconds. Make it with
  `Duration.zero()`, `from_secs`, `from_millis`, `from_micros` or `from_nanos`. Read it
  with `as_secs()`, `as_millis()`, `as_micros()`, `as_nanos()`, `subsec_nanos()`,
  `as_secs_f64()` and `is_negative()`. `plus`, `minus` and `times` saturate at the limits.
  `"{d}"` writes the seconds, for example `1.5s`
- `Instant` - A point on the monotonic clock: `Instant.now()`, `elapsed()`,
  `since(Instant)` and `plus(Duration)`

`sleep()` answers `Result@(Duration, StdError)`: `Duration.zero()` when the sleep is
complete, the remaining time when a signal stops it, and `StdError.Error` for a negative
duration. The clocks answer a bare `i64`. If `clock_gettime()` fails, the program stops
with `RE2026`.

See [Time](stdlib/system/time.md).

### Date (`use <time/date>`)

The module is Sushi source (`src_sushi/time/date.sushi`). A `DateTime` is an instant in
UTC: the unix seconds and the nanoseconds of the second. Local time zones are not in this
version.

- `DateTime.now()`, `DateTime.from_unix(i64)`, `DateTime.from_unix_nanos(i64)`
- `DateTime.from_civil(year, month, day, hour, minute, second, nanosecond)` - answers
  `Result@(DateTime, DateError)`; `DateError.OutOfRange` when a part is out of its range
- `unix()`, `nanosecond()`, `year()`, `month()`, `day()`, `hour()`, `minute()`,
  `second()`, `weekday()` - the parts of the instant
- `plus(Duration)`, `minus(Duration)`, `since(DateTime)` - saturate at the limits
- `to_rfc3339()` - the RFC 3339 text in UTC, for example `2026-12-09T20:55:00Z`; `"{t}"`
  gives the same text
- `DateTime.parse_rfc3339(string)` - answers `Result@(DateTime, DateError)` and converts
  an offset to UTC; `DateError.Syntax(at)` gives the byte offset of the first byte that
  does not fit
- `Weekday` - `Monday` to `Sunday`; `DateError` - `Syntax(i64)` and `OutOfRange`

See [Date](stdlib/system/date.md).

### Random (`use <random>`)

The module is Sushi source (`src_sushi/random.sushi`).

- `rand()` - A pseudo-random `u64`, with 64 random bits
- `rand_range(i32 min, i32 max)` - A pseudo-random `i32` in `[min, max)`, with no bias. When
  `min >= max`, the program stops with `RE2026`
- `rand_f64()` - A pseudo-random `f64` in `[0, 1)`, with 53 random bits
- `srand(u64 seed)` - Seed the generator
- `Rng` - A generator with its own state (xoshiro256**): `Rng.from_seed(u64)`, `next_u64`,
  `next_f64`, `range(i64 min, i64 max)` and `fill(poke u8[] buf)`. A seed gives a fixed
  sequence. Not safe for cryptography
- Each function answers a bare value, not a `Result`. See [Random](stdlib/system/random.md)

### Secure random (`use <random/secure>`)

The module is Sushi source (`src_sushi/random/secure.sushi`). The bytes come from
`getentropy()`, and they are safe for cryptography.

- `fill_secure(poke u8[] buf)` - Fill the buffer with random bytes; `StdError.Error` when `getentropy()` fails
- `secure_bytes(i64 n)` - An array of `n` random bytes; `StdError.Error` when `n` is negative or `getentropy()` fails
- `secure_u64()` - A random `u64` with 64 random bits; `StdError.Error` when `getentropy()` fails
- `secure_range(i64 min, i64 max)` - A random `i64` in [min, max) with no bias; `StdError.Error` when the range is empty or `getentropy()` fails

### Environment (`use <sys/env>`)

The module is Sushi source (`src_sushi/sys/env.sushi`).

- `getenv()` - Get environment variable
- `setenv()` - Set environment variable. A key that the C library refuses gives
  `EnvError.InvalidValue`. When no memory is free, the program stops with `RE2026`

### Encoding (`use <encoding/hex>`, `use <encoding/base64>`)

- `encode(u8[] data)` - Write bytes as text (two lower-case hex digits per byte, or padded Base64)
- `encode_upper(u8[] data)` - Write bytes as two upper-case hex digits per byte (`<encoding/hex>` only)
- `decode(string text)` - Read the text back as bytes; a `HexError` or a `Base64Error` when it does not decode
- Each module has `encode` and `decode`: import two of them with `as` (`use <encoding/base64> as b64`)

### Encoding (`<encoding/binary>`: methods on `u8[]`, no import)

- `read_u16_le(i64 at)` ... `read_u64_be(i64 at)` - Read a fixed-width unsigned integer from a `u8[]` at an offset, in either byte order; `Maybe.None()` when it does not fit
- `push_u16_le(v)` ... `push_u64_be(v)` - Append the bytes of a fixed-width unsigned integer to a `u8[]`, in either byte order
- `put_u16_le(i64 at, v)` ... `put_u64_be(i64 at, v)` - Write the bytes of a fixed-width unsigned integer into a `u8[]` at an offset, in place; `false` and no write when it does not fit

### Cryptography (`use <crypto/hmac>`)

- `hmac_sha256(u8[] key, u8[] message)` - The HMAC-SHA-256 tag, 32 bytes
- `hmac_sha512(u8[] key, u8[] message)` - The HMAC-SHA-512 tag, 64 bytes
- `tags_equal(u8[] a, u8[] b)` - Checks two tags with no early exit; do not compare a tag with `==`

### Cryptography (`use <crypto/sha2>`)

- `sha256(u8[] data)` - The SHA-256 digest of the bytes, 32 bytes
- `sha512(u8[] data)` - The SHA-512 digest of the bytes, 64 bytes
- `Sha256` and `Sha512`: `new()`, `update(u8[] data)`, `finish()` - The same digests, in pieces; `finish` consumes the value
- A digest is not a password hash. To compare a digest or a tag with a secret value, use `tags_equal` of `<crypto/hmac>`, never `==`.

### Encoding (`use <encoding/crc32>`)

- `crc32(u8[] data)` - The CRC-32 of the bytes (gzip, zip and PNG), as a `u32`
- `crc32_update(u32 crc, u8[] data)` - Continue a CRC-32 over more bytes; start with 0
- `Crc32`: `new()`, `update(u8[] data)`, `finish()` - The same CRC, in pieces; `finish` does not consume the value
- A CRC finds accidental changes. It is not a digest.

### Encoding (`use <encoding/json>`)

- `decode(string text)`, `decode_bytes(u8[] bytes)` - Decode a JSON text (RFC 8259) into a `JsonValue`
- `encode(JsonValue v)`, `encode_pretty(JsonValue v, i64 indent)` - Encode a `JsonValue` in the compact or the pretty form
- A `JsonObject` holds `(key, JsonValue)` pairs in the text order
- `get()`, `get_str()`, `get_int()`, `get_uint()`, `get_float()`, `get_bool()`, `get_arr()`, `get_obj()`, `at(path)` - Read a key
- The perks `ToJson` and `FromJson` convert a type to a `JsonValue` and back; `from_value@(T)(v)` reads a whole value, and `field@(T)(v, name)` and `optional_field@(T)(v, name)` read the fields of a struct
- `JsonError.position()` - The line and the column of a decode error; `JsonError.path()` - the path of a value that did not convert

### Encoding (`use <encoding/msgpack>`)

- `decode(u8[] buf)` - Decode MessagePack bytes into a `MsgValue` tree
- `decode_prefix(u8[] buf)` - Decode one value from the start, and answer the count of bytes it used
- `decode_with_depth(u8[] buf, i64 max_depth)` - Decode with a nesting limit of the caller (`MAX_DEPTH` is 128)
- `encode(peek MsgValue v)`, `encode_into(peek MsgValue v, poke u8[] out)` - Encode a tree in the smallest wire form
- A `MsgValue.Map` holds `(key, value)` pairs; `Ext` and `Timestamp` hold extensions
- `map_get()`, `map_index()`, `map_get_str()`, `map_get_bool()`, `map_get_int()`,
  `map_get_uint()`, `map_get_float()`, `map_get_bin()` - Read a map entry
- `MsgValue.text()` - Render a `MsgValue` as text; `Display` gives the same text

### Encoding (`use <encoding/toml>`)

- `decode(string text)`, `decode_bytes(u8[] bytes)` - Decode a TOML 1.1.0 document into a `TomlTable`
- `encode(TomlTable doc)` - Encode a `TomlTable` as a TOML 1.1.0 document
- A `TomlTable` holds `(key, TomlValue)` pairs in the file order
- `get()`, `get_str()`, `get_int()`, `get_float()`, `get_bool()`, `get_arr()`, `get_table()`, `get_datetime()`, `at(path)` - Read a key
- `TomlError.position()` - The line and the column of a decode error

### I/O paths and contracts

- `<io/path>` - Lexical path functions: `join`, `basename`, `dirname`, `extension`,
  `split`, `split_extension`, `normalize`. See [Path algebra](stdlib/io/path.md)
- `<io/glob>` - Glob patterns: `matches`, `glob`. See [Glob](stdlib/io/glob.md)
- `<io/contracts>` - The perks `Reader`, `Writer` and `Seek`. See
  [I/O contracts](stdlib/io/contracts.md)

### Text (built-in methods on `u8`, no import)

- `is_ascii_digit()`, `is_ascii_upper()`, `is_ascii_lower()`, `is_ascii_alpha()`,
  `is_ascii_alnum()`, `is_ascii_hex()`, `is_ascii_space()` - Byte classes on `u8`
- `to_ascii_lower()`, `to_ascii_upper()` - Case maps on `u8`
- `hex_value()` - The value of a hex digit, as `Maybe@(u8)`. See [ASCII bytes](stdlib/text/ascii.md)

### Networking (`use <net/tcp>`, `<net/udp>`, `<net/dns>`, `<net/ip>`, `<net/url>`)

- `connect(host, port)`, `listen(host, port, backlog)` - TCP streams and listeners
- UDP sockets, DNS resolution, IP addresses and URL splitting
- `<net/tcp>`, `<net/udp>`, `<net/dns>` and `<net/ip>` re-export `<net/error>`, so
  `NetError` comes with each of them. `<net/tcp>` and `<net/udp>` also re-export
  `<net/handle>` (`close_socket`) and `<net/ip>` (`IpAddr`)
- Every address that leaves the net modules is an `IpAddr`: `resolve()`,
  `TcpListener.accept()` (with the stream), `TcpStream.peer()`, `TcpStream.peer_ip()` and
  the field `Datagram.peer`
- See the pages in the [Networking](#networking) list above

### Process (`use <sys/process>`)

The module is Sushi source (`src_sushi/sys/process.sushi`). The import brings
`ProcessError` and `ProcessOutput`. The module re-exports `<io/error>`, so the import
brings `FileError` too.

- `getcwd()` - Get current working directory. A failure gives `FileError`, with the
  variant from `errno`
- `chdir()` - Change working directory. A failure gives `FileError`, with the variant
  from `errno` (`FileError.NotFound` for a path that does not exist)
- `exit()` - Terminate the process with an exit code
- `getpid()` - Get the process ID
- `getuid()` - Get the user ID
- `run()` - Spawn a program by argv (no shell), capturing stdout/stderr and exit code. A
  non-zero exit is `Ok`; the error is `ProcessError.SpawnFailed`,
  `ProcessError.SignalReceived` or `ProcessError.InvalidUtf8(i64)`

## Design Principles

1. **Explicit error handling** - All fallible operations return `Result@(T, E)` or `Maybe@(T)`
2. **Memory safety** - RAII cleanup, no manual memory management
3. **Zero-cost abstractions** - Generics compile to concrete types
4. **UTF-8 by default** - Strings are UTF-8, methods are aware where needed
5. **Immutability** - String methods return new strings, arrays use RAII
6. **Type safety** - No null, no undefined behavior, exhaustive pattern matching

## Performance Notes

- **List@(T)**: Amortized O(1) push, O(n) insert/remove
- **HashMap@(K, V)**: O(1) average insert/get/remove, O(n) worst case
- **String methods**: All allocate new strings, O(n) for most operations
- **Arrays**: Direct memory access, bounds checked at runtime
- **Generics**: Monomorphized at compile-time (no runtime overhead)

## See Also

- [Language Reference](language-reference.md) - Core language features
- [Memory Management](memory-management.md) - RAII, borrowing, ownership
- [Generics](generics.md) - Generic types and functions
- [Getting Started](getting-started.md) - Installation and first program
