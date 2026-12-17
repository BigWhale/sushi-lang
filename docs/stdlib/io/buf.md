# io/buf

[← Back to Standard Library](../../standard-library.md)

`BufReader@(R)` and `BufWriter@(W)`: one system call per WINDOW instead of one per line.
Line ITERATION lives here too, and only here -- a `File` keeps no line loop, because an
unbuffered handle yielding lines is one system call per line.

## Import

```sushi
use <io/buf>
```

The module is bundled Sushi source, merged as a compilation unit when imported. It
re-exports [`<io/contracts>`](contracts.md), so `IoError`, `SeekFrom`, the three perks and
the default methods of `Reader` come with it; a program that buffers a `File` imports `<io/fs>` too, for the `File` name.

## Overview

`BufReader@(R)` wraps anything that satisfies `Reader`, `BufWriter@(W)` anything that
satisfies `Writer`. A `File` and a `TcpStream` are buffered by the same code. Both
buffered types satisfy the contract they wrap: a `BufReader@(File)` is a `Reader` and a
`BufWriter@(File)` is a `Writer`, so a generic written over the contract takes the
buffered handle and the plain one alike. A `BufReader@(R)` is also a `BufRead`
([below](#the-bufread-contract)).

| type | constructor | reads / writes | ends with |
|---|---|---|---|
| `BufReader@(R)` | `BufReader.new(nom src, i64 cap)` | `read_line`, `read`, `read_bytes`, `read_text`, `readch`, `read_all`, `read_all_bytes`, `fill` | `lines`, `into_inner`, `into_parts` |
| `BufWriter@(W)` | `BufWriter.new(nom dst, i64 cap)` | `write`, `write_bytes`, `writeln`, `flush`, `drain_if_full` | `finish`, `into_inner` |

A `BufReader` writes only `read_bytes` of `Reader`; it gets `read`, `read_text`, `readch`,
`read_all` and `read_all_bytes` from the [default methods](contracts.md#the-default-methods).
A `BufWriter` writes `write_bytes` and `flush` of `Writer`; it gets `write` and `writeln`
from the defaults. Its own `flush` has a different meaning from the default: it sends the
buffer, then flushes the handle.
| `Lines@(R)` | `r.lines()` | `next` | -- |

Both constructors are statics named `new`, and both TAKE the handle: the buffer owns
it, closes it when the buffer is destroyed, and `into_inner()` is how a caller gets it
back. Neither can fail, so each answers the buffered type with no channel. `R` and `W`
come from the handle argument, so `BufReader.new(nom f, 8192).lines()` needs no
annotation. A type that is not a `Reader` is refused at the type: the struct
is declared `BufReader@(R: Reader)`, and `BufWriter@(W: Writer)` likewise ([CE4006](../../error-catalog.md#ce4006)).

```sushi
use <io/fs>
use <io/buf>

fn longest_line(string path) i32 | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)
    let i32 longest = 0
    foreach(line?? in r.lines()):
        if (line.len() as i32 > longest):
            longest := line.len() as i32
    return Result.Ok(longest)

fn main() i32:
    match longest_line("/etc/hosts"):
        Result.Ok(n) -> println("longest line {n}")
        Result.Err(_) -> println("could not read it")
    return 0
```

## Reading

### `read_line() Maybe@(string) | IoError`

One line, without its newline.

A blank line is `Some("")` and the end of input is `None`, so the two are never the same
answer. A last line with no newline after it is still a line, and the `None` arrives on the
call after it. The line is copied out of the window in bulk, never a byte at a time, and a
line longer than the window spans as many refills as it needs.

### `read(i64 max) string | IoError` and `read_bytes(i64 max) u8[] | IoError`

What the window still has, up to `max`, refilling it if it is spent.

The answer of `read_bytes` never crosses a refill, so a short answer is not an end of input.
An EMPTY answer is -- that is what lets a caller loop until the answer is empty. `read`'s
bound counts BYTES, and `read` never cuts a character: when the last bytes start a
character, it reads the missing bytes too, also from the next refill, so the text can be up
to 3 bytes longer than `max`. Bytes that are not UTF-8 give `IoError.InvalidUtf8`.
`read_line()` gives `IoError.InvalidUtf8` for a line that is not UTF-8.

### `read_all() string | IoError` and `read_all_bytes() u8[] | IoError`

Everything left, held in memory at one time: the bytes that the window holds, then the rest
of the handle. A large input wants `read_line()` in a loop. A `BufReader` gets these methods
from the [default methods](contracts.md#the-default-methods) of `Reader`; `read()`,
`read_text(max)` and `readch()` come the same way.

### `fill() bool | IoError`

Reads the next window, replacing the one held; answers whether any byte arrived. Every read
above goes through it, so end of input is decided in one place and stays decided: once a
refill has answered nothing, no further call reads the handle again.

A caller rarely needs `fill()`. It is public so that a caller can refill the window at a
time that it chooses.

A refill costs ONE allocation and no copy: the read primitive allocates its answer and the
window takes it whole. The primitive also fills the new buffer with zeros (issue #1357):
from the page cache, an 8 KiB refill is about 10 percent slower than with no fill, and less
from a disk or a socket. Why
`read_bytes` returns an array rather than filling one is in [io/contracts](contracts.md).

### `into_inner() R`

Hands the handle back and ends the reader. A later mention of the reader is refused while
compiling.

Whatever was buffered and not read is DISCARDED, so the handle comes back positioned where
the last refill left the kernel and not where the cursor was. To keep those bytes, use
`into_parts()`.

### `into_parts() (R, u8[])`

Hands the handle back WITH the bytes that were read into the window and not consumed, in
order, and ends the reader. A later mention of the reader is refused while compiling. The
bytes come first and the handle continues after them, so a caller that reads the bytes and
then the handle sees the stream in order. Use it to hand a stream over to a different
reader after a header, for example.

```sushi
use <io/fs>
use <io/buf>

fn first_line(string path) string | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)
    let string line = r.read_line()??.realise("")
    let (File back, u8[] unread) = r.into_parts()
    println("{unread.len()} bytes held")
    back.close()??
    return Result.Ok(line)

fn main() i32:
    match first_line("data.txt"):
        Result.Ok(line) ->
            println(line)
            return 0
        Result.Err(_) -> return 1
```

### `lines() Lines@(R)`

Turns the reader into a line iterator, TAKING the reader. The iterator owns the reader and
the reader owns the handle, so one drop closes the descriptor. A later mention of the
reader is **[CE2435](../../error-catalog.md#ce2435)**.

`Lines@(R)` carries `next()`, which answers `Maybe@(Result@(string, IoError))` -- and that
makes it walkable by `foreach`, with no `Iterator` type and no perk in sight
(`docs/language-reference.md`, For-Each Loops).

```sushi
use <io/fs>
use <io/buf>

fn show(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)
    foreach(line?? in r.lines()):
        println(line)
    return Result.Ok(~)
    # The Lines drops here: it destroys the BufReader, which closes the File.

fn main() i32:
    match show("/etc/hosts"):
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

### `Lines@(R).next() Maybe@(Result@(string, IoError))`

The outer `Maybe` says whether the input has more; the inner `Result` says whether reading
it worked. They are never the same answer: a blank line is `Some(Ok(""))` and the end is
`None`.

**The stop is STICKY.** A read failure reaches the caller once, as `Some(Err(e))`, and
every call after it answers `None`. Nothing retries and nothing is skipped, so a loop over
this iterator cannot spin on a descriptor that keeps failing.

The `??` on the binder is the short form -- the first failure leaves the function. Without
it the item is the plain `Result`, and a body that wants to report a failure and carry on
writes the `match` itself:

```sushi
use <io/fs>
use <io/buf>

fn show(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)
    foreach(item in r.lines()):
        match item:
            Result.Ok(line) -> println(line)
            Result.Err(_) -> println("<unreadable>")
    return Result.Ok(~)

fn main() i32:
    match show("/etc/hosts"):
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

## Writing

### `write(string data) ~ | IoError`, `write_bytes(u8[] data) ~ | IoError`, `writeln(string data) ~ | IoError`

Bytes go into the buffer. Nothing is promised to have reached the handle when these return.

`write` and `writeln` are the [default methods](contracts.md#the-default-methods) of
`Writer`, and both call `write_bytes`. `writeln` puts the text and the newline into the same
buffer, so a line costs no system call of its own. The buffer drains itself when it reaches `cap`, so a write can answer the `IoError` of
that drain.

A `write` or `write_bytes` of `cap` bytes or more does not go into the buffer. The bytes that
wait go to the handle first, then the large write goes to the handle in one call, with no
copy into the buffer. The handle is not flushed. The order of the bytes stays the same. This
is the rule of Rust's `BufWriter` and Go's `bufio.Writer`.

### `drain_if_full() ~ | IoError`

Drains the buffer if it holds `cap` bytes or more, and does nothing otherwise. Every write
that goes into the buffer goes through it. A caller rarely needs it; it is callable for the same reason as `fill()`.

### `flush() ~ | IoError`

Sends everything waiting, then flushes the handle under it. The repeatable checked drain:
call it as often as you like. It flushes the handle also when the buffer is empty, because
a large write goes to the handle past the buffer.

### `finish() ~ | IoError`

Ends the writer, sending everything waiting first -- and it **consumes**. Nothing can forget
to flush after `finish()`, because there is nothing left to forget with. The handle closes
as the call returns.

```sushi
use <io/fs>
use <io/buf>

fn write_report(string path) ~ | IoError:
    let File f = open(path, FileMode.Write())??
    let BufWriter@(File) w = BufWriter.new(nom f, 8192)
    w.writeln("Mostly Harmless")??
    w.writeln("")??
    w.write("no newline after this one")??
    w.finish()??                    # the last drain, checked
    return Result.Ok(~)

fn main() i32:
    match write_report("/tmp/report.txt"):
        Result.Ok(_) -> println("written")
        Result.Err(_) -> println("could not write it")
    return 0
```

### `into_inner() W | IoError`

Sends everything waiting, then hands the handle back and ends the writer.

## A dropped BufWriter flushes, and loses the error

`BufWriter@(W)` implements `Drop`: whatever is waiting when the writer is destroyed is
sent. A destructor has nowhere to put a `Result`, so a failure there is **lost**. That is
what `finish()` is for -- it is the same drain with the failure still visible.

Forgetting `finish()` does not lose the bytes. It loses the answer to "did they arrive?".

## Both types implement their contract

`BufReader@(R)` implements `Reader` and `BufWriter@(W)` implements `Writer`. A buffered
read MOVES the cursor, so its receiver is `poke self`, and a perk implementation must match
its contract's receiver exactly (**[CE4004](../../error-catalog.md#ce4004)**). That works because every contract method
takes `poke self`, and the console handles are unit variables (`public var File stdout`),
so `stdout.write(...)` has an address to write through. A generic over a contract takes
its handle `poke`:

```sushi
use <io/fs>
use <io/buf>

fn emit@(W: Writer)(poke W dst, string line) ~ | IoError:
    dst.write(line)??
    dst.write("\n")??
    dst.flush()??
    return Result.Ok(~)

fn run() ~ | IoError:
    emit(poke stdout, "to the console")??
    let BufWriter@(File) w = BufWriter.new(nom File(fd: STDOUT_FD, owned: false), 4096)
    emit(poke w, "through a buffer")??
    w.finish()??
    return Result.Ok(~)

fn main() i32:
    match run():
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

## The `BufRead` contract

`<io/buf>` declares one more perk, `BufRead`, the contract of a reader that holds a buffer.
It has two methods, `fill()` and `read_line()`, with the rules of the two sections above.
`BufReader@(R)` implements it. `BufRead` is a subperk of `Reader` (`perk BufRead: Reader`),
so a type that implements `BufRead` must implement `Reader` too
([CE4022](../../error-catalog.md#ce4022)), and a generic written `@(B: BufRead)` can call
`read`, `read_bytes`, `read_text` and `read_all` as well. A plain `File` is a `Reader`
and not a `BufRead`, so it is refused at such a call
([CE4006](../../error-catalog.md#ce4006)).

```sushi
use <io/fs>
use <io/buf>

fn count_lines@(B: BufRead)(poke B src) i64 | IoError:
    let i64 count = 0
    let bool done = false
    while (not done):
        match src.read_line()??:
            Maybe.Some(_) ->
                count := count + 1
            Maybe.None ->
                done := true
    return Result.Ok(count)

fn run(string path) i64 | IoError:
    let BufReader@(File) r = BufReader.new(nom open(path, FileMode.Read())??, 8192)
    return Result.Ok(count_lines(poke r)??)

fn main() i32:
    match run("data.txt"):
        Result.Ok(n) ->
            println("{n} lines")
            return 0
        Result.Err(_) -> return 1
```

The perk is in `<io/buf>` and not in `<io/contracts>`, so a program that does not use
`<io/buf>` does not read it. `lines()` stays a concrete method of `BufReader`: it takes the
reader, and its answer is a type of this module.

## Cost

One instantiation is one copy of the module's code. Going from one buffered instantiation to
four -- `BufReader` and `BufWriter` over both `File` and `TcpStream` -- measured +312 KB of
emitted IR and +25 functions on a program that also imports `<net/tcp>`, about a fifth more
module text for three more instantiations. An instantiation the program never names costs
nothing.

`write()` copies the string's bytes twice, once into `to_bytes()` and once into the buffer.

## See also

- [Iteration (design)](../../design/iteration.md) -- why the failure rides in the item
- [io/contracts](contracts.md) -- the `Reader`, `Writer` and `Seek` perks
- [io/fs](fs.md) -- `File`, `open()` and the console handles
- [io/files](files.md) -- the `fd_*` primitives under both
