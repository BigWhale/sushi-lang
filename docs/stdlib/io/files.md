# File Operations

[← Back to Standard Library](../../standard-library.md)

File system operations for reading, writing, and managing files.

## Import

`<io/files>` holds the path utilities -- `exists()`, `remove()`, `read_dir()` -- and the
descriptor layer, and it brings `FileError`, the enum they answer, by re-exporting
[`<io/error>`](error.md). **`File`, `open()` and the three console handles live in
[`<io/fs>`](fs.md)**, beside `stat()` and `walk()`, so most programs want both:

```sushi
use <io/files>
use <io/fs>
```

`<io/files>` is Sushi source (`sushi_stdlib/src_sushi/io/files.sushi`) over the C library.
A function of your own with the name of a function of `<io/files>`, in a unit with a flat
`use <io/files>`, gets [CW3002](../../error-catalog.md#cw3002).

`<io/files>` reads its platform values from [`<sys/platform>`](../system/platform.md), so it
compiles only on macOS arm64 and Linux x86_64. On another host (for example macOS x86_64 or
Linux aarch64), a program that uses `<io/files>`, or a module over it such as `<io/fs>`,
gets [CE3021](../../error-catalog.md#ce3021).

### Each function and its errors

Each error is a `FileError`, from `FileError.from_errno` of the `errno` of the C call
([`<io/error>`](error.md)).

| Function | Errors |
|---|---|
| `exists`, `is_file`, `is_dir`, `fd_isatty` | None. A path or a descriptor that cannot be examined gives `false` |
| `file_size`, `mtime`, `ctime`, `mode`, `path_stat`, `is_symlink` | The `stat()` or `lstat()` call fails (for example `NotFound`) |
| `remove`, `rmdir`, `mkdir`, `rename`, `symlink`, `readlink`, `readlink_bytes`, `chmod` | The `unlink()`, `rmdir()`, `mkdir()`, `rename()`, `symlink()`, `readlink()` or `chmod()` call fails |
| `read_dir` | `opendir()` or `readdir()` fails. An allocation failure stops the program with `RE2021` |
| `copy` | A call on the source or the destination fails. A source that is a directory gives `IsDirectory` |
| `fd_open`, `fd_dup`, `fd_close`, `fd_seek` | The `open()`, `dup()`, `close()` or `lseek()` call fails |
| `fd_mkstemp`, `mkdtemp` | The `mkstemp()` or `mkdtemp()` call fails (`Other` for a template that does not end with `XXXXXX`) |
| `fd_read`, `fd_pread`, `fd_read_all` | The `read()` or `pread()` call fails. A negative count stops the program with `RE2026` |
| `fd_write`, `fd_write_str`, `fd_pwrite`, `fd_write_parts`, `fd_pwrite_parts` | The `write()` or `pwrite()` call fails. A call that writes zero bytes is also an error. For `fd_write_parts` and `fd_pwrite_parts`, a part less than 1 stops the program with `RE2026` |
| `fd_readln` | The `read()` or `pread()` call fails |

## Overview

A `File` OWNS its descriptor. It moves to exactly one owner and closes itself when that
owner leaves scope, so an explicit `close()` is only needed where the failure has to be
seen -- a destructor cannot answer a `Result`. The compiler enforces the one-owner rule;
nothing here has to be remembered.

```sushi
use <io/fs>

fn log_it() ~ | IoError:
    let File f = open("out.log", FileMode.Append())??
    f.writeln("Mostly Harmless")??
    return Result.Ok(~)
    # f drops here. The descriptor closes.
```

Three things follow from that, and each surprises somebody:

- **A `File` cannot be copied.** `.clone()` is **[CE2431](../../error-catalog.md#ce2431)**: a field-by-field copy would
  duplicate the descriptor number and leave two owners that both close it.
- **`close()` CONSUMES the handle.** A read after a close is **[CE2435](../../error-catalog.md#ce2435)** while compiling,
  not EBADF at run time, and the scope exit that follows has nothing left to close. A
  bare `match` binding is a read-only view, so `Result.Ok(f) -> f.close()` is [CE2411](../../error-catalog.md#ce2411):
  write `Result.Ok(nom f)` over a scrutinee the match owns, or -- better -- delete the
  `close()` and let the drop do it. A handle held in a struct FIELD cannot be closed
  explicitly at all, for the same reason.
- **Reads and writes are UNBUFFERED.** Each one is a system call. A handle that
  buffered would have to flush at a point nobody wrote, and a destructor cannot report
  the failure of that flush -- so buffering is a separate type that a caller opts into,
  [`BufReader` and `BufWriter`](buf.md).

The contract methods -- `read_bytes`, `write_bytes`, `seek`, and the default methods over
them (`read`, `read_all`, `readch`, `write`, `writeln`, `flush`, `tell`) -- take `poke self`: the receiver every
`Reader` and `Writer` declares, so that a BUFFERED handle can implement them. A file's
own position lives in the KERNEL, so the mode costs it nothing, but it does mean the
handle you write through must be writable storage: a `let` local, a `poke` parameter or
a `nom`/`poke` match binding -- never a bare borrow. `close()` takes the handle.

`stdin`, `stdout` and `stderr` are `File` values too -- see [Console I/O](console.md).

## Opening Files

### open

Open a file with a specific mode.

```sushi
use <io/fs>

fn open(string path, FileMode mode) File | IoError
```

**Parameters:**
- `path` - File path (relative or absolute)
- `mode` - File access mode

**Returns:**
- `Result.Ok(file)` - Successfully opened file
- `Result.Err(error)` - Error occurred (see Error Handling section)

**File Modes:**

- `FileMode.Read()` - Open for reading only (file must exist)
- `FileMode.Write()` - Open for writing only (creates file or truncates existing)
- `FileMode.Append()` - Open for appending (creates file if doesn't exist)

**Example:**

```sushi
use <io/files>
use <io/fs>

fn main() i32:
    match open("data.txt", FileMode.Read()):
        Result.Ok(nom f) ->
            println("open: {f.is_open()}")
            # f drops at the end of the arm, and the descriptor closes.
        Result.Err(_) ->
            println("Failed to open file")

    return 0
```

**With error propagation:**

```sushi
use <io/files>
use <io/fs>

fn read_config() string | IoError:
    let File f = open("config.txt", FileMode.Read())??
    return Result.Ok(f.read_all()??)
    # f drops at the return, and the descriptor closes.

fn main() i32:
    match read_config():
        Result.Ok(config) ->
            println("Config: {config}")
        Result.Err(_) ->
            println("Failed to read config")

    return 0
```

## File Methods

The whole surface, and where each method comes from. A method a contract provides is
callable on a `TcpStream` too, which is what `<io/contracts>` is for.

| method | signature | provider |
|---|---|---|
| `read_bytes` | `(poke self, i64 max) u8[] \| IoError` -- one read, as bytes | `Reader` |
| `read` | `(poke self, i64 max) string \| IoError` -- one read, as text; never cuts a character | `Reader` (default) |
| `read_text` | `(poke self, i64 max) string \| IoError` -- the body of `read` | `Reader` (default) |
| `readch` | `(poke self) string \| IoError` -- one character, as text | `Reader` (default) |
| `read_all` | `(poke self) string \| IoError` -- the whole file, from the current position | `Reader` (default) |
| `read_all_bytes` | `(poke self) u8[] \| IoError` -- the whole file as bytes, in one buffer | `Reader` (`File` writes its own) |
| `write_bytes` | `(poke self, u8[] data) ~ \| IoError` -- every byte, or an error | `Writer` |
| `write` | `(poke self, string data) ~ \| IoError` -- every byte, or an error | `Writer` (default) |
| `writeln` | `(poke self, string data) ~ \| IoError` -- the text and a newline | `Writer` (default) |
| `flush` | `(poke self) ~ \| IoError` -- a successful no-op on a descriptor | `Writer` (default) |
| `seek` | `(poke self, i64 offset, SeekFrom origin) i64 \| IoError` -- answers the NEW position | `Seek` |
| `tell` | `(poke self) i64 \| IoError` -- the position; it does not move | `Seek` (default) |
| `readln` | `() Maybe@(string) \| IoError` -- one line, newline stripped; `None` at the end | `File` |
| `read_at` | `(i64 offset, i64 count) u8[] \| IoError` -- one read at an offset; the position does not move | `File` |
| `write_at` | `(i64 offset, u8[] data) i64 \| IoError` -- all the bytes at an offset, answers the length; the position does not move | `File` |
| `share` | `() File \| IoError` -- `dup(2)`: a second OWNER over the SAME open file description, so the offset is SHARED | `File` |
| `File.adopt` | `static (i32 fd) File` -- takes the ownership of an open descriptor ([`<io/fs>`](fs.md#fileadopti32-fd-file)) | `File` |
| `descriptor` | `() i32` -- the descriptor, or -1 when the handle holds none; the handle keeps the ownership | `File` |
| `is_open` | `() bool` -- false once `close()` has run | `File` |
| `is_terminal` | `() bool` -- true only for a terminal | `File` |
| `close` | `(nom self) ~ \| IoError` -- CONSUMES the handle | `File` |

A `File` closes itself when its owner leaves scope, so `close()` is only needed where the
failure has to be SEEN. The contract methods and their defaults take `poke self`, so the handle must be writable storage. `readln`, `read_at`,
`write_at`, `share`, `descriptor`, `is_open` and `is_terminal` take a plain borrow. `close()` takes
`nom self` and CONSUMES the handle.

**A `File` keeps no line loop.** There is no `File.lines()`: an unbuffered handle
yielding lines is one system call per line, which is the cost the buffer exists to
remove. `readln()` is the one-line unbuffered read and can serve in a pinch;
[`BufReader.lines()`](buf.md) is what a loop wants.

### read, read_all and read_all_bytes

`read(max)` is ONE read and answers what arrived; `read_all()` answers the rest of the file
from the current position, as text, and `read_all_bytes()` as bytes.

```sushi
fn File.read(i64 max) string | IoError
fn File.read_all() string | IoError
fn File.read_all_bytes() u8[] | IoError
```

`read()`'s bound counts BYTES, and `read()` never cuts a character: when the last bytes
start a character, it reads the missing bytes too, so the text can be up to 3 bytes longer
than `max`. Bytes that are not UTF-8 give `IoError.InvalidUtf8` with the offset of the first
bad byte; `read_bytes()` gives the exact bytes. An EMPTY answer is the end of input -- a SHORT answer is not, because a
pipe hands over whatever has arrived so far. `read_all()` holds the whole answer in memory
at once; a large file wants `read()` in a loop, or [`BufReader`](buf.md). `read()`,
`read_all()` and `read_text(max)` are [default methods](contracts.md#the-default-methods)
of `Reader`, so each `Reader` has them. `File` writes its own `read_all_bytes()`: for a
regular file it makes one buffer of the size of the rest, through `fd_read_all`, and does
not join chunks. The default `read_all()` calls it, so `read_all()` on a `File` gets the
one buffer too. For a 10 MiB file the peak memory is 12.0 MB in the place of 14.2 MB with
the chunked default; the time is the same (about 11 ms, from the page cache).

**Example:** the whole file, in a helper that carries the channel.

```sushi
use <io/fs>

fn contents(string path) string | IoError:
    let File f = open(path, FileMode.Read())??
    return Result.Ok(f.read_all()??)

fn main() i32:
    match contents("data.txt"):
        Result.Ok(text) -> println("Content: {text}")
        Result.Err(_) -> println("Failed to read file")
    return 0
```

**Processing file content:**

```sushi
use <io/fs>

fn report(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let string content = f.read_all()??
    foreach(line in content.lines()):
        if (not line.is_empty()):
            println("Line: {line}")

    return Result.Ok(~)

fn main() i32:
    match report("numbers.txt"):
        Result.Ok(_) -> println("read")
        Result.Err(_) -> println("failed")
    return 0
```

### readln

Read one line from the file, without its newline.

```sushi
fn File.readln(poke self) Maybe@(string) | IoError
```

**Returns:** the line, or `Maybe.None` at end of file. A blank line is `Maybe.Some("")`,
so a caller can tell a blank line from the end of the file. This is the UNBUFFERED read:
one system call per line at best. Reading a whole file line by line wants `BufReader`
from `<io/buf>`.

**Example:**

<!-- docs-sweep: skip (reads a file the sweep does not create) -->
```sushi
use <io/fs>

fn first_two(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    match f.readln()??:
        Maybe.Some(line) -> println("First: {line}")
        Maybe.None -> println("empty file")
    match f.readln()??:
        Maybe.Some(line) -> println("Second: {line}")
        Maybe.None -> println("one line only")
    return Result.Ok(~)
```

**Line-by-line processing:** the loop ends on `Maybe.None` and on nothing else, so a
blank line in the middle of the file does not truncate it. Note that this is the
UNBUFFERED loop, at one system call per line: `foreach(line?? in r.lines())` over a
[`BufReader`](buf.md) is what a whole file wants, and it is shorter besides.

<!-- docs-sweep: skip (reads a file the sweep does not create) -->
```sushi
use <io/fs>

fn count_lines(string path) i32 | IoError:
    let File f = open(path, FileMode.Read())??
    let i32 lines = 0
    let bool done = false
    while (not done):
        match f.readln()??:
            Maybe.Some(line) ->
                lines := lines + 1
                println("{lines}: {line}")
            Maybe.None ->
                done := true
    return Result.Ok(lines)
```

### write and writeln

```sushi
fn File.write(string data) ~ | IoError
fn File.writeln(string data) ~ | IoError
fn File.write_bytes(u8[] data) ~ | IoError
```

`write_bytes` is the method that `File` writes. `write` and `writeln` are
[default methods](contracts.md#the-default-methods) of `Writer`: `write` gives the bytes
of the string to `write_bytes` with no copy, and `writeln` calls `write` two times, one time
for the text and one time for the newline.

A write answers `~` and never a count: the primitive underneath LOOPS past a short write,
so every byte has gone or the call is an error. That is why there is no partial-write case
to handle, and why a discarded write Result is [`CW2001`](../../error-catalog.md#cw2001) at every bare-statement call site.

**Example:**

```sushi
use <io/fs>

fn write_report(string path, i32 count) ~ | IoError:
    let File f = open(path, FileMode.Write())??
    f.writeln("Report")??
    f.writeln("======")??
    f.writeln("Items processed: {count}")??
    return Result.Ok(~)
    # f drops here, and the descriptor closes.

fn main() i32:
    match write_report("report.txt", 42):
        Result.Ok(_) -> println("written")
        Result.Err(_) -> println("failed")
    return 0
```

**Appending:** the mode is the only difference. `FileMode.Append()` puts every write at
the end of the file, so two processes appending do not overwrite each other's lines.

```sushi
use <io/fs>

fn log_line(string message) ~ | IoError:
    let File f = open("log.txt", FileMode.Append())??
    f.writeln(message)??
    return Result.Ok(~)

fn main() i32:
    match log_line("Mostly Harmless"):
        Result.Ok(_) -> println("logged")
        Result.Err(_) -> println("failed")
    return 0
```

### flush

```sushi
fn File.flush() ~ | IoError
```

**It does nothing, successfully.** A descriptor is not buffered: by the time `write()`
returns, the bytes are the kernel's. The method is on the `Writer` contract so that a
function written against `Writer` keeps compiling when the handle it is given is swapped
for a [`BufWriter`](buf.md), where the call does real work.

Getting the bytes onto the DISK is `fsync()`, a much stronger promise, and not what
`flush()` means.

### close

Close the file, and CONSUME the handle.

```sushi
fn File.close(nom self) ~ | IoError
```

The call takes the handle, so the binding is spent: a read after a close is **[CE2435](../../error-catalog.md#ce2435)**
while compiling, and the scope exit that follows has nothing to close. Call it only where
the failure has to be SEEN -- an owned handle closes itself on drop, and a destructor
cannot answer a `Result`. The close itself can fail: a write the file system had not
finished is reported here and nowhere else.

**Example:**

<!-- docs-sweep: skip (reads a file the sweep does not create) -->
```sushi
use <io/fs>

fn show(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let string content = f.read_all()??
    f.close()??
    println(content)
    return Result.Ok(~)
```

**A handle in a struct field cannot be closed this way.** A field read is a borrow, and
consuming one is **[CE2411](../../error-catalog.md#ce2411)**. Let the struct's own drop close it, or take the handle out
of the wrapper that holds it with `into_inner()`.

### read_at and write_at

```sushi
fn File.read_at(i64 offset, i64 count) u8[] | IoError
fn File.write_at(i64 offset, u8[] data) i64 | IoError
```

The offset is an ARGUMENT, so neither call moves the file position: a `read()` or a
`tell()` afterwards finds it where it was. That is what makes the pair the answer for
concurrent reads of one file -- nothing is shared between two callers, so nothing can
race. Every language that supports concurrent file I/O converged on it, and none needed
a new kind of type: the offset stops being shared state the moment it becomes an
argument.

`read_at` is one `pread(2)` and answers what was there, which may be fewer bytes than
asked for and is empty past the end of the file. `write_at` writes all of the
bytes through `fd_pwrite`: the bytes it covers are replaced, the rest of the file is left
alone, and it answers the length of `data`. A pipe has no offset, and `read_at` and a
`write_at` with bytes to write answer an error on one. A `write_at` of an empty array
makes no call and answers `Ok(0)`.

```sushi
use <io/fs>

fn magic(string path) string | IoError:
    let File f = open(path, FileMode.Read())??
    let u8[] head = f.read_at(0 as i64, 4)??
    return Result.Ok(string.from_bytes(nom head)??)

fn main() i32:
    match magic("archive.bin"):
        Result.Ok(m) -> println("starts with {m}")
        Result.Err(_) -> println("no archive")
    return 0
```

### share

```sushi
fn File.share() File | IoError
```

A second handle over the SAME open file description: `dup(2)`. The answer is an
independent descriptor the program OWNS, so it closes on drop -- even when the receiver
is `stdout`, which does not -- and closing either handle leaves the other open. The
receiver is a plain borrow, so `let File twin = f.share()??` leaves `f` usable, and
`twin.close()??` spends only `twin`.

**The offset is shared.** It is part of the open file description, so a read through one
handle moves the other. That makes `share()` the shared-listener pattern -- several
workers taking turns on one descriptor -- and NOT the answer for concurrent reads of one
file. `read_at()` and `write_at()` are that answer, because their offset is an argument.

A handle has no `.clone()` (**[CE2431](../../error-catalog.md#ce2431)**): a copy verb would hide the second descriptor.
`share()` is the operation that means one, and its name says so.

```sushi
use <io/fs>

fn main() i32:
    match stdout.share():
        Result.Ok(nom out) -> out.writeln("Mostly Harmless")
        Result.Err(_) -> println("no second handle")
    return 0
```

## Error Handling

### Which channel a call answers

Two enums, and the line between them is what the call DOES rather than which module it is
in.

| the call | channel |
|---|---|
| `open()`, `close()`, and every read, write and seek on a `File` | `IoError` |
| the path utilities -- `remove`, `rename`, `stat`, `mkdir_all`, `read_dir`, `file_size` | `FileError` |
| `exists`, `is_file`, `is_dir` | none: a bare `bool` |
| the `fd_*` descriptor primitives | `FileError` |

A read, a write and a seek answer `IoError` because those are the `Reader` / `Writer` /
`Seek` contract methods (`<io/contracts>`), and a perk contract carries one signature. A
`TcpStream`'s read answers the same `IoError`, which is what lets one generic serve both.

`open()` and `close()` answer `IoError` too, so a function that opens a file and then reads
it carries ONE channel from end to end and needs no conversion in the middle.

### IoError

The variants, their order and the errno values each one covers are listed once, on
[I/O errors](error.md). A failure on a `File` goes through `FileError` first, so a `File`
method answers only the variants that have a `FileError` twin, `InvalidInput` and `Other`.

`Os(i32)` keeps an errno without a global `last_errno()`, which is not thread-safe. No
stdlib call answers it today, but a `match` can name it:

```sushi
use <io/fs>

fn config() string | IoError:
    let File f = open("config.txt", FileMode.Read())??
    return Result.Ok(f.read_all()??)

fn main() i32:
    match config():
        Result.Ok(text) -> println(text)
        Result.Err(IoError.NotFound) -> println("no such file")
        Result.Err(IoError.Os(code)) -> println("errno {code}")
        Result.Err(_) -> println("could not read it")
    return 0
```

### FileError

The path utilities and the descriptor primitives keep their own enum. It is listed on
[I/O errors](error.md#overview), with the errno values each variant covers.

The conversion `FileError as IoError` (declared in `<io/error>`) turns one into the
other. `<io/fs>` calls it at its own boundary, and a program calls it the same way: a
`??` on a `FileError` call in a body that answers `IoError`, or `e as IoError` on one
value. See [I/O errors](error.md#conversions).

### Error Patterns

#### Pattern matching all errors

```sushi
use <io/files>
use <io/fs>

fn read_config() string | IoError:
    let File f = open("config.txt", FileMode.Read())??
    return Result.Ok(f.read_all()??)

fn main() i32:
    match read_config():
        Result.Ok(data) ->
            println(data)
        Result.Err(IoError.NotFound()) ->
            println("File not found")
        Result.Err(IoError.PermissionDenied()) ->
            println("Permission denied")
        Result.Err(_) ->
            println("Other error")

    return 0
```

#### Nested error handling

```sushi
use <io/files>
use <io/fs>

fn duplicate(string src, string dst) ~ | IoError:
    let File input = open(src, FileMode.Read())??
    let File output = open(dst, FileMode.Write())??
    output.write(input.read_all()??)??
    return Result.Ok(~)
    # Both handles drop here, in reverse declaration order: output, then input.

fn main() i32:
    match duplicate("data.txt", "output.txt"):
        Result.Ok(_) ->
            println("File copied")
        Result.Err(IoError.NotFound()) ->
            println("Input file not found")
        Result.Err(_) ->
            println("Failed to copy")

    return 0
```

#### Using error propagation

```sushi
use <io/files>
use <io/fs>

fn copy_file(string src, string dst) ~ | IoError:
    let File input = open(src, FileMode.Read())??
    let string content = input.read_all()??

    let File output = open(dst, FileMode.Write())??
    output.write(content)??
    output.close()??          # the close is checked, so a failed flush to disk is seen

    return Result.Ok(~)

fn main() i32:
    match copy_file("input.txt", "output.txt"):
        Result.Ok(_) ->
            println("Copy successful")
        Result.Err(_) ->
            println("Copy failed")

    return 0
```

## File Utility Functions

### exists, is_file and is_dir

Ask what is at a path.

```sushi
fn exists(string path) bool
fn is_file(string path) bool
fn is_dir(string path) bool
```

Each one answers a bare `bool` and has no error arm: a path that cannot be read answers
`false`. `is_file` and `is_dir` follow a symbolic link and answer for its target;
`is_symlink` answers for the link itself.

```sushi
use <io/files>

fn main() i32:
    let string path = "/etc"
    if (is_dir(path)):
        println("{path} is a directory")
    elif (exists(path)):
        println("{path} is something else")
    else:
        println("{path} is not there")
    return 0
```

### file_size

The size of a file, in bytes.

```sushi
fn file_size(string path) i64 | FileError
```

```sushi
use <io/files>

fn main() i32:
    match file_size("data.txt"):
        Result.Ok(n) -> println("{n} bytes")
        Result.Err(FileError.NotFound) -> println("no such file")
        Result.Err(_) -> println("cannot read the size")
    return 0
```

### remove

Delete a file from the filesystem.

```sushi
fn remove(string path) ~ | FileError
```

**Parameters:**
- `path` - Path to the file to delete

**Returns:**
- `Result.Ok(~)` - File successfully deleted
- `Result.Err(e)` - Failed to delete file (doesn't exist, permission denied, etc.)

**Example:**

```sushi
use <io/files>
use <io/fs>

fn main() i32:
    match remove("/tmp/old_file.txt"):
        Result.Ok(_) ->
            println("File deleted")
        Result.Err(_) ->
            println("Failed to delete file")

    return 0
```

**Important:** Only works on files, not directories. Use `rmdir()` for directories.

### rename

Rename or move a file or directory.

```sushi
fn rename(string old_path, string new_path) ~ | FileError
```

**Parameters:**
- `old_path` - Current path
- `new_path` - New path

**Returns:**
- `Result.Ok(~)` - Successfully renamed/moved
- `Result.Err(e)` - Failed (source doesn't exist, permission denied, etc.)

**Example:**

```sushi
use <io/files>
use <io/fs>

fn main() i32:
    match rename("/tmp/old.txt", "/tmp/new.txt"):
        Result.Ok(_) ->
            println("File renamed")
        Result.Err(_) ->
            println("Failed to rename")

    return 0
```

**Note:** Atomically replaces destination if it exists.

### symlink

Make a symbolic link. The target is stored as written; it does not have to exist.

```sushi
fn symlink(string target, string link) ~ | FileError
```

**Errors:** `FileError.AlreadyExists` when `link` exists, and the other `FileError` values of `symlink()`.

**Example:**

```sushi
use <io/files>

fn main() i32:
    match symlink("t.txt", "/no/such/dir/l"):
        Result.Ok(_) -> println("made")
        Result.Err(_) -> println("not made")
    return 0
```

This prints `not made`.

### readlink / readlink_bytes

Read the target of a symbolic link. `readlink` repairs each bad byte sequence to U+FFFD.
`readlink_bytes` gives the exact bytes.

```sushi
fn readlink(string path) string | FileError
fn readlink_bytes(string path) u8[] | FileError
```

**Errors:** `FileError.NotFound` for a missing path. A path that is not a link is also an error.

**Example:**

```sushi
use <io/files>

fn main() i32:
    match readlink("/no/such/link"):
        Result.Ok(_) -> println("read")
        Result.Err(_) -> println("not read")
    match readlink_bytes("/no/such/link"):
        Result.Ok(_) -> println("read")
        Result.Err(_) -> println("not read")
    return 0
```

This prints `not read` two times.

### chmod

Set the permission bits of a path. The function follows a symbolic link.

```sushi
fn chmod(string path, i32 mode) ~ | FileError
```

**Example:**

```sushi
use <io/files>

fn main() i32:
    match chmod("/no/such/file", 0o644):
        Result.Ok(_) -> println("changed")
        Result.Err(_) -> println("not changed")
    return 0
```

This prints `not changed`.

### mtime / ctime

The modification and status-change times of a path, as unix seconds.

```sushi
fn mtime(string path) i64 | FileError
fn ctime(string path) i64 | FileError
```

**Example:**
```sushi
use <io/files>

fn main() i32:
    match mtime("build/output"):
        Result.Ok(t) -> println("last built at {t}")
        Result.Err(_) -> println("never built")

    return 0
```

**Note:** ctime is the inode status-change time, not the creation time. A `chmod` moves it; a content write moves both.

### mode

The raw `st_mode` of a path: the file-type bits plus the permission bits.

```sushi
fn mode(string path) i32 | FileError
```

**Example:**
```sushi
use <io/files>

fn main() i32:
    match mode("script.sh"):
        Result.Ok(m) ->
            println("permissions: {m & 0o777}")
        Result.Err(_) -> println("no such file")

    return 0
```

**Note:** mask with `0o777` for the permission bits, with `0o170000` for the file-type bits. `is_file`/`is_dir`/`is_symlink` answer the type question directly.

### path_stat

Four fields of a path from one system call: the size, the modification time, the
status-change time (in unix seconds) and the raw `st_mode`.

```sushi
fn path_stat(string path, bool follow) (i64, i64, i64, i32) | FileError
```

When `follow` is `true`, the function calls `stat`, which follows a symbolic link. When
`follow` is `false`, it calls `lstat`, which examines the link itself. `file_size`,
`mtime`, `ctime` and `mode` each make one call for one field; `stat` of
[`<io/fs>`](fs.md) uses `path_stat` to get the four fields from one call.

**Example:**
```sushi
use <io/files>

fn main() i32:
    match path_stat("build/output", true):
        Result.Ok((size, mt, _, _)) -> println("size {size}, modified {mt}")
        Result.Err(_) -> println("no such path")

    return 0
```

### is_symlink

Ask whether the path itself is a symbolic link. This is the one query that does
NOT follow the link (`lstat`); `is_file` and `is_dir` answer for the target.

```sushi
fn is_symlink(string path) bool | FileError
```

**Example:**
```sushi
use <io/files>

fn main() i32:
    match is_symlink("/usr/local/bin/tool"):
        Result.Ok(link) ->
            if (link):
                println("a link")
            else:
                println("the real thing")
        Result.Err(_) -> println("no such path")

    return 0
```

### read_dir

List the entries of a directory.

```sushi
fn read_dir(string path) string[] | FileError
```

**Parameters:**
- `path` - Directory path to list

**Returns:**
- `Result.Ok(string[])` - The entry names. `.` and `..` are not included.
- `Result.Err(FileError)` - Failed (not found, permission denied, not a directory, or a
  failed `readdir()`)

**Example:**
```sushi
use <io/files>

fn main() i32:
    match read_dir("/tmp"):
        Result.Ok(entries) ->
            foreach(name in entries.iter()):
                println(name)
        Result.Err(_) -> println("Cannot list /tmp")

    return 0
```

**Notes:**
- The result holds entry NAMES, not paths. Join with the directory yourself.
- A `string` holds valid UTF-8, so each bad byte sequence of a name becomes U+FFFD (see
  [The valid-UTF-8 rule](../../design/string-representation.md#the-valid-utf-8-rule)).
  A repaired name does not open the file again: use `read_dir_bytes` for the exact bytes.
- The order is the order the OS returns; it is unspecified. Do not depend on it.
- Every kind of entry is listed: files, directories, symlinks.
- The function closes the directory on each path.
- A failed `readdir()` gives `Result.Err`, not a short list. `readdir()` gives NULL at the
  end and on an error, and it sets `errno` only on an error. So `read_dir` sets `errno` to 0
  before each `readdir()` call, and a NULL with an `errno` that is not 0 is
  `Result.Err(FileError.from_errno(errno))`.

### read_dir_bytes

List the exact bytes of the entry names of a directory: the twin of `read_dir`.

```sushi
fn read_dir_bytes(string path) List@(u8[]) | FileError
```

**Parameters:**
- `path` - Directory path to list

**Returns:**
- `Result.Ok(List@(u8[]))` - The bytes of each entry name, without a change, also when
  they are not UTF-8. `.` and `..` are not included.
- `Result.Err(FileError)` - The same errors as `read_dir`

**Example:**
```sushi
use <io/files>

fn main() i32:
    match read_dir_bytes("/tmp"):
        Result.Ok(names) ->
            foreach(b in names.iter()):
                println("{b.len()} bytes")
        Result.Err(_) -> println("Cannot list /tmp")

    return 0
```

**Notes:**
- A C function that takes the bytes as a path can open the file again. Add a 0 byte to the
  end of the bytes first, because C reads a path up to its 0 byte.
- The order and the errors are the same as for `read_dir`.

### mkdir

Create a new directory with specified permissions.

```sushi
fn mkdir(string path, i32 mode) ~ | FileError
```

**Parameters:**
- `path` - Directory path to create
- `mode` - Permissions in octal format (e.g., 0o755, 0o700)

**Returns:**
- `Result.Ok(~)` - Directory created successfully
- `Result.Err(e)` - Failed (already exists, permission denied, parent doesn't exist)

**Example:**

```sushi
use <io/files>

fn main() i32:
    match mkdir("/tmp/mydir", 0o755):
        Result.Ok(_) ->
            println("Directory created")
        Result.Err(_) ->
            println("Failed to create directory")

    return 0
```

**Common permissions:**
- `0o755` - Owner: rwx, Group: r-x, Others: r-x
- `0o700` - Owner: rwx, Group: ---, Others: ---
- `0o775` - Owner: rwx, Group: rwx, Others: r-x

**Note:** Does not create parent directories. All parents must already exist.

### rmdir

Remove an empty directory.

```sushi
fn rmdir(string path) ~ | FileError
```

**Parameters:**
- `path` - Directory path to remove

**Returns:**
- `Result.Ok(~)` - Directory removed successfully
- `Result.Err(e)` - Failed (doesn't exist, not empty, permission denied)

**Example:**

```sushi
use <io/files>

fn main() i32:
    match rmdir("/tmp/mydir"):
        Result.Ok(_) ->
            println("Directory removed")
        Result.Err(_) ->
            println("Failed to remove directory")

    return 0
```

**Important:** Directory must be empty. Use `remove()` to delete files inside first.

### copy

Copy the bytes and the permission bits of a file to a new location.

```sushi
fn copy(string src, string dst) i32 | FileError
```

**Parameters:**
- `src` - Source file path
- `dst` - Destination file path

**Returns:**
- `Result.Ok(0)` - File copied successfully
- `Result.Err(e)` - Failed (source doesn't exist, permission denied, I/O error)

**Example:**

```sushi
use <io/files>
use <io/fs>

fn main() i32:
    match copy("/tmp/source.txt", "/tmp/backup.txt"):
        Result.Ok(_) ->
            println("File copied")
        Result.Err(_) ->
            println("Failed to copy file")

    return 0
```

**Notes:**
- The function opens `dst` with `O_CREAT` and `O_TRUNC`. An existing destination is cut
  to zero length and then gets the bytes of `src`.
- The destination gets the permission bits of the source (`mode & 0o777`). The function
  opens `dst` with these bits and then sets them with `fchmod()`, so the umask does not
  remove bits. An existing destination also gets the bits of the source. A failed
  `fchmod()` is an error.
- A short write does not stop the copy: the function writes all the bytes of each chunk.
  When a signal interrupts `read()` or `write()`, the function calls it again.
- The function reads chunks of 64 KiB, and closes the two descriptors on each path.
- A source that is a directory gives `FileError.IsDirectory`. The function finds this
  before it opens `dst`, so it does not make or change the destination.

### File Utility Pattern Matching Example

```sushi
use <io/files>

fn backup_and_cleanup(string path) ~ | StdError:
    let string backup = "{path}.bak"

    match copy(path, backup):
        Result.Ok(_) ->
            println("Backup created")
        Result.Err(_) ->
            return Result.Err(StdError.Error)

    match remove(path):
        Result.Ok(_) ->
            println("Original removed")
        Result.Err(_) ->
            println("Cleanup failed")
            return Result.Err(StdError.Error)

    return Result.Ok(~)

fn main() i32:
    match backup_and_cleanup("/tmp/data.txt"):
        Result.Ok(_) ->
            println("Operation complete")
        Result.Err(_) ->
            println("Operation failed")

    return 0
```

## The descriptor layer

Underneath the `File` handle sits a thin layer over the raw descriptor. It is the same
shape `<net/socket>` gives `<net/tcp>` — the primitives a handle type is written on top
of — and it comes in two halves.

**Positional**: `fd_pread`, `fd_pwrite` and `fd_pwrite_parts` take the offset as an argument and never move
the descriptor's own file position, which is what makes them safe to share.

**Sequential**: `fd_read`, `fd_read_all`, `fd_write`, `fd_write_str`, `fd_write_parts`, `fd_readln` and `fd_seek` move it,
which is what makes them the ones a handle is written on.

`fd_open`, `fd_dup`, `fd_close` and `fd_isatty` belong to neither half.

### `fd_pread(i32 fd, i64 offset, i64 count) u8[] | FileError`
### `fd_pwrite(i32 fd, i64 offset, u8[] data) i64 | FileError`

Read or write at an offset **without moving the descriptor's file position**. That is
what makes them the answer for concurrent reads of one file: the offset is an argument,
so nothing is shared and nothing can race. Every language that supports concurrent file
I/O converged on this primitive — C and POSIX have `pread(2)` and `pwrite(2)`, Go has
`File.ReadAt`, Rust has `FileExt::read_at`, Java takes a position argument on
`FileChannel.read` — and none of them needed a new kind of type.

`fd_pread` makes ONE `pread(2)` call and answers what ARRIVED, which may be fewer than
`count` bytes and is empty at end of file. It does not call `pread(2)` again after `EINTR`.
`fd_pwrite` writes all of `data`, in parts of at most 1 GiB (1073741824 bytes) for each
`pwrite(2)` call. It tries again on `EINTR`, a call that writes zero bytes is an error, and
the answer is the length of `data`. An empty `data` makes no call and answers `Ok(0)`, so
a pipe or a negative offset is an error only when `data` is not empty.

The `count` of `fd_pread` is the same as the `max` of `fd_read`: a negative count stops the
program with `RE2026`, and a count above 2147483647 (the largest length of an array) reads
at most 2147483647 bytes, so the answer is short. The function fills a new buffer of
`count` bytes with zeros before the call, so a large read is slower than the read itself
(issue #1357).

### `fd_mkstemp(string template) (i32, string) | FileError`

Make a new file with a unique name, and open it. The template ends with `XXXXXX`, and the
function replaces those six characters. The file has the permission bits 0o600 and is open
for reading and writing. The answer is the descriptor and the path. The caller closes the
descriptor and removes the file.

```sushi
use <io/files>

fn main() i32:
    match fd_mkstemp("/no/such/dir/mhXXXXXX"):
        Result.Ok(_) -> println("made")
        Result.Err(_) -> println("not made")
    return 0
```

This prints `not made`.

### `mkdtemp(string template) string | FileError`

Make a new directory with a unique name and the permission bits 0o700. The template ends with
`XXXXXX`. The answer is the path. The caller removes the directory.

```sushi
use <io/files>

fn main() i32:
    match mkdtemp("/no/such/dir/mhXXXXXX"):
        Result.Ok(_) -> println("made")
        Result.Err(_) -> println("not made")
    return 0
```

This prints `not made`. For a directory that removes itself, see `TempDir` in
[File-System Operations](fs.md).

### `fd_open(string path, i32 intent, i32 mode) i32 | FileError`

`intent` says what the caller WANTS, not what the platform calls it:

| intent | means |
|---|---|
| `0` | read only |
| `1` | write: create, truncate |
| `2` | append: create, append |
| `3` | read and write: create, keep |

The `O_*` flag values differ between macOS and Linux, and Sushi has no conditional
compilation, so a number spelled in portable source would be wrong on one of them. The
intent crosses the boundary and the platform layer maps it. An unrecognised number opens
read-only, which is the safe reading of a value this function does not know.

`mode` is the permission bits a newly created file gets, as an integer — `420` is `0644`.

### `fd_read(i32 fd, i64 max) u8[] | FileError`

ONE `read(2)` from the descriptor's current position, which it advances. The answer
carries what ARRIVED and may be shorter than `max`; an **empty array is end of file**
and not an error, so a caller loops until the answer is empty. When a signal stops the call
before a byte arrives (`EINTR`), the function calls `read(2)` again.

A negative `max` stops the program with `RE2026`. A `max` above 2147483647 (the largest
length of an array) reads at most 2147483647 bytes, so the answer is short. The function
fills a new buffer of `max` bytes with zeros before the call, so a large read is slower
than the read itself (issue #1357).

### `fd_read_all(i32 fd) u8[] | FileError`

Reads all the bytes from the current position of the descriptor to the end of the file,
and moves the position to the end.

For a regular file, the function reads the size with `fstat(2)` and the position with
`lseek(2)`, and makes ONE buffer for the rest. Usually one `read(2)` gets the rest and one
more `read(2)` finds the end. When the file grows during the read, the function reads the
new bytes too. When the file becomes shorter, the function stops at the end of the file.

A descriptor with no known size (a pipe, a terminal, a socket, or a file of size 0 such
as a file of `/proc`) is read in parts of 64 KiB until a read gives no bytes.
`read_bytes(path)` of `<io/fs>` uses this function.

```sushi
use <io/files>

fn main() i32:
    match fd_read_all(-1):
        Result.Ok(_) -> println("read")
        Result.Err(_) -> println("not read")
    return 0
```

### `fd_write(i32 fd, u8[] data) i64 | FileError`
### `fd_write_str(i32 fd, string data) i64 | FileError`

Write every byte, looping past a short write, and answer the count. Each `write(2)` call
gets at most 1 GiB, so the function loops for a larger array. When a signal stops a
call before a byte moves (`EINTR`), the function calls `write(2)` again. A call that writes
zero bytes is an error. `fd_write` borrows the array and does not copy it. `fd_write_str`
calls `fd_write` over `data.as_bytes()`, which borrows the string's own bytes with no copy.

Unlike `sock_send`, these do not hand a partial write back to the caller. A socket's
partial write is information — how much the peer's window took — and a file's is not.

### `fd_write_parts(i32 fd, u8[] data, i64 part) i64 | FileError`
### `fd_pwrite_parts(i32 fd, i64 offset, u8[] data, i64 part) i64 | FileError`

The loops of `fd_write` and `fd_pwrite`, with the part size as an argument. Each
`write(2)` or `pwrite(2)` call gets at most `part` bytes. `fd_write` and `fd_pwrite` call
them with a part of 1 GiB (1073741824 bytes), because macOS refuses a count above
2147483647. A test calls them with a part of a few bytes, so that a short array is written
in many parts: a test of the 1 GiB part needs a buffer of more than 1 GiB. Each part of
`fd_pwrite_parts` goes to the offset after the bytes that are written. All else is the same
as `fd_write` and `fd_pwrite`. A part less than 1 stops the program with `RE2026`.

### `fd_readln(i32 fd) Maybe@(string) | FileError`

One line, the `\n` **stripped**, in a `Maybe`. A `\r` stays. A blank line is
`Maybe.Some("")` and the end of the file is `Maybe.None`, so the two are never the same
answer. A last line with no `\n` after it is a line, and the next call gives `Maybe.None`.

It has two paths, and which one runs depends on whether the descriptor can seek:

| descriptor | how it reads | why |
|---|---|---|
| a file, or anything seekable | `pread` chunks of 128 bytes, then one `lseek` to the byte after the newline | fast: few system calls for each line |
| a pipe, a socket, a terminal — including `stdin` | one `read` for each byte | correct: a pipe cannot give back an over-read, so a chunked read would swallow bytes the next reader owns |

The byte-at-a-time path makes one system call for each byte. That is the price of not
losing data, and it is only paid where it must be. For bulk line reading over any
descriptor, the buffered reader is the general answer. The function does not call `read`
or `pread` again after `EINTR`.

### `fd_seek(i32 fd, i64 offset, i32 whence) i64 | FileError`

Move the descriptor's file position, and answer the NEW position. `whence` is an intent
like `fd_open`'s: `0` from the start, `1` from the current position, `2` from the end.

There is no `fd_tell`, because it would say nothing new: the current position is
`fd_seek(fd, 0, 1)`.

### `fd_isatty(i32 fd) bool`

Whether the descriptor is a terminal. A **bare bool**, not a Result: a descriptor that is
not a terminal and a descriptor that is not open both answer false, so there is no
failure a caller could act on.

### `fd_dup(i32 fd) i32 | FileError`

A **second descriptor over the same open file description**. The offset is shared, so
this is for the shared-listener pattern and not for concurrent reads of one file —
`fd_pread` and `fd_pwrite` are that. `File.share()` is written on it.

### `fd_close(i32 fd) ~ | FileError`

Close one descriptor. The function calls `close(2)` one time, and does not call it again
after `EINTR`.

## Common Patterns

### Reading entire file

```sushi
use <io/files>
use <io/fs>

fn read_file(string path) string | IoError:
    let File f = open(path, FileMode.Read())??
    return Result.Ok(f.read_all()??)

fn main() i32:
    match read_file("data.txt"):
        Result.Ok(content) -> println(content)
        Result.Err(_) -> println("could not read it")

    return 0
```

### Writing entire file

```sushi
use <io/files>
use <io/fs>

fn write_file(string path, string data) ~ | IoError:
    let File f = open(path, FileMode.Write())??
    f.write(data)??
    return Result.Ok(~)

fn main() i32:
    match write_file("output.txt", "Mostly Harmless"):
        Result.Ok(_) -> println("File written")
        Result.Err(_) -> println("could not write it")

    return 0
```

### Processing CSV file

```sushi
use <io/files>
use <io/fs>

fn show_csv(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let string content = f.read_all()??
    foreach(line in content.lines()):
        if (not line.is_empty()):
            foreach(field in line.split(",")):
                print("{field}\t")

            println("")

    return Result.Ok(~)

fn main() i32:
    match show_csv("data.csv"):
        Result.Ok(_) -> println("read")
        Result.Err(_) -> println("failed")

    return 0
```

### Creating log file

```sushi
use <io/files>
use <io/fs>

fn log_message(string message) ~ | IoError:
    let File f = open("app.log", FileMode.Append())??
    f.writeln(message)??
    return Result.Ok(~)

fn run() ~ | IoError:
    log_message("Application started")??
    log_message("Processing data")??
    log_message("Application finished")??
    return Result.Ok(~)

fn main() i32:
    match run():
        Result.Ok(_) -> println("logged")
        Result.Err(_) -> println("could not log")

    return 0
```

### Checking file existence

`exists()` answers a bare `bool` and opens nothing, so it costs one `stat` and cannot
leave a descriptor behind. Note that an answer is only ever a statement about the past:
between the check and the open, another process can create or remove the path, so a
program that must not race should open the file and read the error instead.

```sushi
use <io/files>

fn main() i32:
    if (exists("config.txt")):
        println("Config file found")
    else:
        println("Config file not found")

    return 0
```

## Platform Behavior

### Path Separators

Sushi runs on macOS and Linux. Both use the forward slash `/`.

```sushi
use <io/fs>

fn read_input() string | IoError:
    let File f = open("data/input.txt", FileMode.Read())??
    return Result.Ok(f.read_all()??)

fn main() i32:
    match read_input():
        Result.Ok(text) -> println(text)
        Result.Err(_) -> println("no input")

    return 0
```

### Line Endings

macOS and Linux end a line with `\n` (LF). `read()` and `read_all()` keep every byte, so a
`\r\n` in a file stays in the text. `readln()` removes the `\n` only.

### File Permissions

macOS and Linux use POSIX permissions (user, group and other).

`PermissionDenied` error occurs when the process lacks required permissions.

### Hosts

`<io/files>` serves two hosts: macOS arm64 and Linux x86_64, the hosts of
[`<sys/platform>`](../system/platform.md). macOS x86_64 and Linux aarch64 are not served:
a program that uses `<io/files>` there gets [CE3021](../../error-catalog.md#ce3021). Before,
the Python generator of `<io/files>` also built on these two hosts.

## Performance Considerations

### Buffering

**A `File` does not buffer.** Every read and every write on a handle is one system call,
so a loop of small reads pays for one call each. That is the cost
[`BufReader` and `BufWriter`](buf.md) exist to remove: they read a window and hand out
of it, so a line-at-a-time loop costs one call per window instead of one per line.

```sushi
use <io/fs>
use <io/buf>

fn show(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)

    foreach(line?? in r.lines()):
        println(line)

    return Result.Ok(~)

fn main() i32:
    match show("large.txt"):
        Result.Ok(_) -> println("read")
        Result.Err(_) -> println("failed")

    return 0
```

### Memory Usage

- `read_all()` loads the whole file into memory, however large it is
- `readln()` holds one line at a time, at the cost of one system call per line
- `BufReader.read_line()`, and `foreach` over `r.lines()`, hold one line at a time and
  pay one system call per WINDOW

Choose by file size: `read_all()` for a configuration file, the buffered loop for
anything a user might grow without asking.

## Security Considerations

### Path Traversal

Always validate file paths from user input:

```sushi
use <io/files>
use <io/fs>

extend string is_safe_path() bool:
    # Reject paths with ..
    if (self.contains("..")):
        return false

    # Reject absolute paths if needed
    if (self.starts_with("/")):
        return false

    return true

fn read_checked(string path) string | IoError:
    if (not path.is_safe_path()):
        return Result.Err(IoError.InvalidInput)

    let File f = open(path, FileMode.Read())??
    return Result.Ok(f.read_all()??)

fn main() i32:
    match read_checked("data.txt"):
        Result.Ok(content) -> println(content)
        Result.Err(IoError.InvalidInput) -> println("Invalid path")
        Result.Err(_) -> println("could not read it")

    return 0
```

### File Permissions

Be cautious with write operations:

```sushi
use <io/files>
use <io/fs>

fn overwrite() ~ | IoError:
    # FileMode.Write() TRUNCATES the existing file.
    let File f = open("important.txt", FileMode.Write())??
    f.write("New content")??
    return Result.Ok(~)

fn main() i32:
    match overwrite():
        Result.Ok(_) -> println("written")
        Result.Err(_) -> println("Failed to open file")

    return 0
```

Use `FileMode.Append()` to preserve existing content.

## See Also

- [Buffered I/O](buf.md) - `BufReader` and `BufWriter` over any handle
- [I/O Contracts](contracts.md) - `Reader`, `Writer` and `Seek`
- [Console I/O](console.md) - Standard input/output/error operations
- [String Methods](../collections/strings.md) - String operations for file content
- [Standard Library Reference](../../standard-library.md) - Complete stdlib reference
- [Error Handling](../../error-handling.md) - Result and Maybe types
