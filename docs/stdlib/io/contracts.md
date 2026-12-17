# io/contracts

[← Back to Standard Library](../../standard-library.md)

`Reader`, `Writer` and `Seek`: what a handle can DO, named apart from what a handle IS.

## Import

```sushi
use <io/contracts>
```

## Overview

The module declares three perks and one method,
[`SeekFrom.whence()`](#seekfromwhence-i32) -- no struct and no constant. Each perk has ONE
primitive method that an implementation must write: `read_bytes` for `Reader`,
`write_bytes` for `Writer` and `seek` for `Seek`. The other methods are
[default methods](#the-default-methods): each one has a body in the perk, and the body calls
the primitive. A consumer writes `@(R: Reader)` and takes a `File`, a `TcpStream`, or
anything later that satisfies the contract.

It is also the HOME of one predefined enum, `SeekFrom`, the origin `Seek.seek` takes, and
it re-exports [`<io/error>`](error.md), the home of `IoError` -- the one channel every
contract method answers -- and `FileError`. So `use <io/contracts>` brings all three bare
names into a unit, `use <io/contracts> as io` puts them behind the dot
(`io.IoError.NotFound`), and a module that re-exports this one (`<io/fs>`, `<io/buf>`,
`<net/tcp>`) brings them too.

| perk | methods | who implements it |
|---|---|---|
| `Reader` | `read_bytes`; the defaults `read`, `read_text`, `readch`, `read_all`, `read_all_bytes` | `File`, `TcpStream`, `BufReader@(R)` |
| `Writer` | `write_bytes`; the defaults `write`, `writeln`, `flush` | `File`, `TcpStream`, `BufWriter@(W)`, `StringBuilder`, `Sha256`, `Sha512`, `Crc32` |
| `Seek` | `seek`; the default `tell` | `File` |
| `BufRead: Reader` (in `<io/buf>`) | `fill`, `read_line` | `BufReader@(R)` |

A `TcpListener` implements none of them: a listener only accepts, and a stream has no
position to move.

Four types that are not handles implement `Writer`, so a generic over `Writer` can write
into them. A write to them cannot fail for an I/O reason; the error arm `| IoError` is
there because the contract has ONE signature.

- `StringBuilder`: the implementation is in this module, which imports
  `<collections/string_builder>` for it (the builder module imports no I/O module).
  `write_bytes` refuses bytes that are not UTF-8 with `IoError.InvalidUtf8`, because the
  builder keeps valid UTF-8 only. The other writes always give `Ok`.
- `Sha256`, `Sha512` (`<crypto/sha2>`) and `Crc32` (`<encoding/crc32>`): the
  implementation is in the module of the type, which imports this module. `write_bytes`
  gives the bytes to `update`, and every write gives `Ok`.

```sushi
public perk Reader:
    fn read_bytes(poke self, i64 max) u8[] | IoError
    fn read(poke self, i64 max) string | IoError         # a default
    fn read_text(poke self, i64 max) string | IoError    # a default
    fn readch(poke self) string | IoError                # a default
    fn read_all(poke self) string | IoError              # a default
    fn read_all_bytes(poke self) u8[] | IoError          # a default

public perk Writer:
    fn write_bytes(poke self, u8[] data) ~ | IoError
    fn write(poke self, string data) ~ | IoError         # a default
    fn writeln(poke self, string data) ~ | IoError       # a default
    fn flush(poke self) ~ | IoError                      # a default

public perk Seek:
    fn seek(poke self, i64 offset, SeekFrom origin) i64 | IoError
    fn tell(poke self) i64 | IoError                     # a default
```

The stdlib types write only the primitive methods, with these exceptions:

| type | method that it writes in place of a default | why |
|---|---|---|
| `File` | `read_all_bytes` | it is faster: one buffer of the size of the rest of a regular file, through `fd_read_all` |
| `BufWriter@(W)` | `flush` | it has a different meaning: it sends the buffer, then flushes the handle |
| `StringBuilder` | `write` | it is faster: a `string` is always UTF-8, so `write` appends the text with no check; `write_bytes` must check the bytes |

## Every contract method takes `poke self`

A buffered read MOVES its cursor, and a buffered write fills a buffer, so a
`BufReader@(R)` or a `BufWriter@(W)` can only implement the contract if the contract's
receiver is writable. A perk implementation must match its contract's receiver exactly
(**[CE4004](../../error-catalog.md#ce4004)**), so the mode is on the contract and on every implementation alike: `File`
and `TcpStream` take `poke self` too, though a descriptor's position lives in the kernel
and the mode costs them nothing.

Two things follow for a caller:

- **A generic over a contract takes its handle `poke`**: `fn emit@(W: Writer)(poke W dst,
  ...)`, called as `emit(poke stdout, ...)`, `emit(poke f, ...)`. A generic written
  `(W dst)` is a borrow, and a write through it is **[CE2422](../../error-catalog.md#ce2422)**.
- **A handle you write through must be writable storage**: a `let` local, a `poke`
  parameter, a `nom` or `poke` match binding (`Result.Ok(nom f) -> f.write(...)`), or a
  unit variable. The console handles are `public var File` declarations in `<io/fs>`,
  which is what gives `stdout.write(...)` an address to reach (see
  `docs/design/unit-storage.md`).

## Why every contract method answers IoError

A perk contract carries ONE signature. Its channel cannot be `Self`
([CE4023](../../error-catalog.md#ce4023)), and Sushi has no associated type. So `Reader.read` cannot answer `FileError` on a `File` and `NetError` on a
`TcpStream`. One channel is also what lets a generic propagate with `??`.

The detailed enums stay where their detail is real: `open()` keeps its own errors on
`IoError` too, while `connect()`, `listen()`, `accept()` and the address and option
methods keep `NetError`. Every `NetError` variant with no twin in `IoError` -- `AddressInUse`,
`HostUnreachable`, `ResolveFailed` and the rest -- belongs to a connect or a bind, and never
to a read or a write.

## read against read_bytes

The two mean the same thing: ONE read, bounded by the caller, answering what arrived. They
differ only in what they hand back.

`read` returns a fresh `string`; `read_bytes` returns a fresh `u8[]`. Neither fills a buffer
the caller owns. For `read` that is forced: a `string` is `{data, size, owned}` -- a size
and no capacity -- so there is nowhere to write into. For `read_bytes` it was measured
against the one consumer that refills in a loop, `BufReader`: a refill costs exactly one
allocation and no copy; the primitive also fills the new buffer with zeros (issue #1357),
so from the page cache an 8 KiB refill is about 10 percent slower than with no fill and a
64 KiB refill about 40 percent; and a `(poke u8[] into)` form could not remove
it -- a `u8[]` crosses to the descriptor primitive BY VALUE, so the primitive cannot set
the caller's length, and a fill-into body allocates the same array and copies it once more.

The bound counts BYTES. **`read()` never cuts a character**: when the last 1 to 3 bytes
of a read start a character, the stdlib readers read the missing bytes too, so the text
can be up to 3 bytes longer than `max`. This holds also when a refill of a buffer or the
network splits the character. Bytes that are not UTF-8, also a character that the end of
input cuts, give `IoError.InvalidUtf8` with the byte offset of the first bad byte. Valid
text never fails. `read_bytes()` is the twin that gives the exact bytes, and it can split a
character. The default `read()` calls [`self.read_text(max)`](#read_text).

An EMPTY answer means end of input, which is what lets a caller loop until the answer is
empty. A short answer is not an end: a pipe hands over whatever has arrived.

## write and write_bytes answer nothing

Both write EVERYTHING, or answer an error. The descriptor primitives loop past a short
write, so there is no partial count to report.

A caller that needs to know how much ONE attempt took wants the concrete method on the
handle instead: `TcpStream.send` answers a count, because a socket's partial write tells you
what the peer's window took. A file's does not. There is no `recv` beside it: one read on a
socket is `read_bytes`, and every `NetError` a read can answer has its `IoError` twin, so a
second name would have carried nothing of its own.

## flush

The default `flush` is a successful no-op: a descriptor is not buffered, so a write has
already reached the kernel by the time it returns. The call is in the contract because the
buffered writer is where it earns its name, and a caller that moves up a layer should not
have to add it back.

Getting bytes onto the DISK is `fsync`, a much stronger promise, and not what `flush`
means.

## The default methods

A type that implements a perk writes its primitive method and gets the other methods from
the perk: each one is a default method, with a body in the perk. An implementation that
writes its own method of one of these names overrides the default. Then its own method runs,
also through a generic over the perk, and also when another default calls it. For example,
the default `read_all` calls `read_all_bytes`, so a `File` gets the fast `read_all` too.

No default of `Reader` calls `read`. So a `read` that calls `self.read_text(max)` makes no
loop.

A type that implements one of the perks cannot have an extension method of the name of a
default too, for example `extend File writeln(...)` or a user `tell` beside its own `Seek`:
that is [CE4007](../../error-catalog.md#ce4007). A second perk of the type that declares the
name is [CE4015](../../error-catalog.md#ce4015). Write the method in the implementation
(`extend T with Writer:`), where it overrides the default, or rename it.

| perk | default | what the body does |
|---|---|---|
| `Reader` | `read(max)` | calls `read_text(max)` |
| `Reader` | `read_text(max)` | calls `read_bytes(max)`, and reads the missing bytes of a cut character |
| `Reader` | `readch()` | calls `read_text(1)`: one whole character |
| `Reader` | `read_all()` | calls `read_all_bytes()` and converts the bytes one time |
| `Reader` | `read_all_bytes()` | calls `read_bytes(65536)` until the answer is empty |
| `Writer` | `write(data)` | calls `write_bytes(data.as_bytes())`, with no copy |
| `Writer` | `writeln(data)` | calls `write(data)`, then `write("\n")` |
| `Writer` | `flush()` | does nothing, successfully |
| `Seek` | `tell()` | calls `seek(0, SeekFrom.Current)` |

### read_text

```sushi
fn read_text(poke self, i64 max) string | IoError
```

Reads what one `read_bytes(max)` gives, as text, and never cuts a character: when the last
bytes start a character, it calls `read_bytes` again for the missing bytes (at most 3).
Bytes that are not UTF-8 give `IoError.InvalidUtf8(offset)`, also when the input ends
inside a character.

```sushi
use <io/fs>

fn first_text(string path) string | IoError:
    let File f = open(path, FileMode.Read())??
    return Result.Ok(f.read_text(16)??)

fn main() i32:
    match first_text("/no/such/file"):
        Result.Ok(s) -> println(s)
        Result.Err(_) -> println("not read")
    return 0
```

### read_all

```sushi
fn read_all(poke self) string | IoError
```

Reads everything left in a reader, from its position to the end of input, as text. The
method calls `read_all_bytes()` and converts the bytes one time at the end, so a multi-byte
character that one read cuts is joined again. The
whole answer is in memory at one time. Bytes that are not UTF-8 give
`IoError.InvalidUtf8`.

`File`, `BufReader@(R)`, `TcpStream` and a user type that implements `Reader` all get
`r.read_all()`. A generic over `Reader` calls it too:

```sushi
use <io/fs>

fn slurp@(R: Reader)(poke R r) string | IoError:
    return Result.Ok(r.read_all()??)

fn main() i32:
    match open("/no/such/file", FileMode.Read()):
        Result.Ok(nom f) ->
            match slurp(poke f):
                Result.Ok(text) -> println(text)
                Result.Err(_) -> println("not read")
        Result.Err(_) -> println("Mostly Harmless: no such file")
    return 0
```

### read_all_bytes

```sushi
fn read_all_bytes(poke self) u8[] | IoError
```

Reads everything left in a reader, from its position to the end of input, as bytes. The
default calls `read_bytes(65536)` until the answer is empty, and keeps the bytes. A `File`
writes its own method: for a regular file it makes one buffer of the size of the rest of the
file, through [`fd_read_all`](files.md), and does not join chunks. A pipe or a socket is
read in chunks of 64 KiB.

### readch

```sushi
fn readch(poke self) string | IoError
```

Reads one character, as text: `read_text(1)`. A character of 2 to 4 bytes comes whole. An
empty string means end of input.

### writeln

```sushi
fn writeln(poke self, string data) ~ | IoError
```

Writes the text and a newline: two calls of `write`. The text is not copied into a new
line. A `BufWriter` puts both into its buffer, so a line costs no system call of its own.

```sushi
use <io/fs>

fn report@(W: Writer)(poke W dst, i32 count) ~ | IoError:
    dst.writeln("Mostly Harmless")??
    dst.writeln("Items processed: {count}")??
    dst.flush()??
    return Result.Ok(~)

fn main() i32:
    match report(poke stdout, 42):
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

### tell

```sushi
fn tell(poke self) i64 | IoError
```

The current position, in bytes from the start: `seek(0, SeekFrom.Current)`. The position
does not move. A handle that cannot seek (a pipe) gives an error.

## SeekFrom.whence() i32

```sushi
public extend SeekFrom whence() i32
```

The `whence` that [`fd_seek`](files.md#fd_seeki32-fd-i64-offset-i32-whence-i64-fileerror)
takes: `0` from the start, `1` from the current position, `2` from the end. `File.seek`
calls it.

This module is the home of `SeekFrom`, so the method travels with the type: a unit that
holds a `SeekFrom` calls `.whence()` with no import. To WRITE the name `SeekFrom`, a unit
imports `<io/contracts>`, or a module that re-exports it (`<io/fs>`, `<io/buf>`,
`<net/tcp>`). `<io/files>`, the module of `fd_seek`, does not bring the name. So a unit
that calls `fd_seek(fd, offset, origin.whence())` with an origin that it writes imports
`<io/files>` and `<io/contracts>`.

```sushi
use <io/contracts>

fn main() i32:
    println("the end is whence {SeekFrom.End().whence()}")
    return 0
```

## Examples

### One function, two kinds of handle

```sushi
use <io/fs>

fn greet@(W: Writer)(poke W dst, string who) ~ | IoError:
    dst.write("Mostly Harmless, ")??
    dst.writeln(who)??
    dst.flush()??
    return Result.Ok(~)

fn main() i32:
    match greet(poke stdout, "world"):
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

`stdout` is a `File` unit variable, so the console goes through the contract like any
other handle, and `poke stdout` is how a writable handle is passed. A `BufWriter@(File)`
over the console goes through the same `greet`.

### Asking for two contracts at once

```sushi
use <io/fs>

fn copy_text@(R: Reader, W: Writer)(poke R src, poke W dst) ~ | IoError:
    let string chunk = src.read(4096)??
    dst.write(chunk)??
    dst.flush()??
    return Result.Ok(~)

fn main() i32:
    println("Mostly Harmless")
    return 0
```

## Limitations

- A perk cannot carry a type parameter ([CE4010](../../error-catalog.md#ce4010)), so there is no `Reader@(T)`.
- A perk method beside a concrete method of the same name on one type is [CE4007](../../error-catalog.md#ce4007). Each name
  has exactly one home.
