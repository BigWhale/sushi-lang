# I/O errors

[← Back to Standard Library](../../standard-library.md)

`IoError` and `FileError`: the error vocabulary every io module answers.

## Import

No program writes this import for the two enums. `<io/contracts>` re-exports this module,
and `<io/fs>` and `<io/buf>` re-export `<io/contracts>`, so any of those brings both names:

```sushi
use <io/fs>              # IoError and FileError ride along
```

`<io/files>` hands `FileError` on the same way. The module itself is importable, and
`use <io/error> as ioe` puts the two names behind a dot (`ioe.IoError.NotFound`).

## Overview

`IoError` is a predefined error type -- the compiler synthesizes it, and no unit declares
it -- and this module is its HOME. `FileError` is an `error` declaration of this module,
written in Sushi source (`sushi_stdlib/src_sushi/io/error.sushi`), as `NetError` is a
declaration of `<net/error>`. For both names the import gates the bare name, as
`<collections/hashmap>` gates `HashMap`; the re-export is what makes the module reachable
through the module whose calls answer the type (`docs/design/unit-namespaces.md`, section
8.1). When no unit of a program loads `<io/error>`, the program does not know `FileError`,
and it can declare its own type of that name.

```sushi
public error IoError:
    NotFound            # ENOENT
    PermissionDenied    # EACCES, EPERM
    AlreadyExists       # EEXIST
    IsDirectory         # EISDIR
    ConnectionReset     # ECONNRESET, ECONNABORTED
    TimedOut            # ETIMEDOUT; EAGAIN on a socket with a timeout
    Closed              # EPIPE, ENOTCONN, EBADF on a socket
    Interrupted         # EINTR
    WouldBlock          # reserved for a non-blocking handle
    DiskFull            # ENOSPC
    TooManyOpen         # EMFILE, ENFILE
    InvalidInput        # EINVAL; FileError.InvalidPath
    Os(i32)             # reserved for an errno that no other variant names
    Other               # all other failures
    InvalidUtf8(i64)    # a text read of bytes that are not UTF-8: the byte offset of the first bad byte
```

`InvalidUtf8` is the last variant, because the order of the variants is the ABI. A text
read (`read()`, `read_all()`, `read_line()`, `readch()`) answers it when the bytes are not
UTF-8, also when the input ends inside a character. `read_bytes()` gives the exact bytes.

`IoError` is the ONE channel every io contract method answers -- a read, a write, a
seek, `open()` and `close()`, on a `File`, a `TcpStream` or a buffered handle alike. A
contract carries one signature, and its channel cannot name the implementing type, so a method cannot answer `FileError`
on a `File` and `NetError` on a `TcpStream`; the domain enums stay on construction,
addressing and options.

```sushi
public error FileError:
    NotFound            # ENOENT
    PermissionDenied    # EACCES, EPERM
    AlreadyExists       # EEXIST
    IsDirectory         # EISDIR
    DiskFull            # ENOSPC
    TooManyOpen         # EMFILE
    InvalidPath         # ENAMETOOLONG, ENOTDIR, ELOOP
    IOError             # EIO
    Other               # all other errno values
    InvalidUtf8(i64)    # a line is not UTF-8: the offset of the first bad sequence
```

`e.text()` gives one stable line for a `FileError`. The text does not include the payload, so a caller can compare it. `FileError` implements `Display`: `"{e}"` and `println(e)` give the same text.

| Variant | `text()` |
|---|---|
| `NotFound` | `not found` |
| `PermissionDenied` | `permission denied` |
| `AlreadyExists` | `already exists` |
| `IsDirectory` | `is a directory` |
| `DiskFull` | `disk full` |
| `TooManyOpen` | `too many open files` |
| `InvalidPath` | `invalid path` |
| `IOError` | `input or output error` |
| `Other` | `other error` |
| `InvalidUtf8(_)` | `not UTF-8` |

`FileError` is what the path utilities (`stat`, `walk`, `mkdir_all`, `remove_all`,
`remove`, `read_dir`, `file_size`) and the `fd_*` primitives answer. `exists`, `is_file`
and `is_dir` answer a bare `bool` and have no error arm.

A `File` method answers an error through `FileError` and the conversion
`FileError as IoError`, so on a `File` it is
one of `NotFound`, `PermissionDenied`, `AlreadyExists`, `IsDirectory`, `DiskFull`,
`TooManyOpen`, `InvalidInput` or `Other`. An errno that `FileError` does not name (EBADF,
for example) becomes `IoError.Other`, and not `IoError.Closed`. The socket variants come
from the net modules, through the conversion `NetError as IoError`. No stdlib call answers `WouldBlock` or
`Os(i32)` today; a `match` that names them is legal.

`chdir` and `getcwd` of `<sys/process>` also answer `FileError`, and `<sys/process>`
re-exports this module.

### `FileError.from_errno`

```sushi
public extend FileError static from_errno(i32 code) FileError
```

Gives the `FileError` variant for an errno number, with the rows of the block above. A
number with no row gives `FileError.Other`. The numbers come from `<sys/platform>`, so the
map is right on each host. It is the one errno map in Sushi source: a wrapper of the C
library reads `errno()` directly after the failed call and gives the number to
`from_errno`.

```sushi
use <io/error>
use <sys/platform>

fn main() i32:
    println(FileError.from_errno(ENOTDIR))     # invalid path
    println(FileError.from_errno(0))           # other error
    return 0
```

A variant of each is only ever appended, so that the order stays the same.

## Conversions

This module declares three conversions (see
[Error Conversion](../../error-handling.md#error-conversion)). A conversion lives in the unit
that declares its TARGET type, and this module is the home of `IoError` and `FileError`, so
the three live here. For `NetError` the module imports `<net/error>` (a plain `use`, not a re-export), so a
program that uses `<io/fs>` also loads the `<net/error>` unit.

### `FileError as IoError`

```sushi
extend FileError as IoError
```

Turns a file-system error into the one channel the io contracts answer. Every `FileError`
variant with no twin in `IoError` belongs to an open rather than to a read or a write, so
nothing a contract method can answer is lost; `InvalidPath` becomes `InvalidInput`, and
`IOError` has already thrown its `errno` away and collapses to `Other`. `InvalidUtf8`
keeps its offset: it becomes `IoError.InvalidUtf8`.

### `Utf8Error as FileError`

```sushi
extend Utf8Error as FileError
```

Turns the error of `string.from_bytes` into `FileError.InvalidUtf8`, with the same byte
offset. The line reads of `<io/files>` take it with `??`.

### `Utf8Error as IoError`

```sushi
extend Utf8Error as IoError
```

Turns the error of `string.from_bytes` into `IoError.InvalidUtf8`, with the same byte
offset. The text reads of the io contracts take it with `??`.

### `NetError as IoError`

```sushi
extend NetError as IoError
```

Turns a socket error into the one channel the io contracts answer. Every `NetError`
variant with no twin in `IoError` belongs to a connect, a bind or a resolve, so nothing a
contract method can answer is lost; those variants become `IoError.Other`.
`InvalidAddress` becomes `InvalidInput`.

### Where they run

The stdlib calls them with `??`: `open()` is `fd_open(...)??` in a body that answers
`IoError`, and `TcpStream.read_bytes` is `sock_recv(...)??`. A program calls them the same
way. A body that answers `IoError` can `??` a call that answers `FileError` or `NetError`,
and `e as IoError` converts one value:

```sushi
use <io/files>
use <net/error>

fn entries(string dir) i32 | IoError:
    let string[] names = read_dir(dir)??        # FileError as IoError
    return Result.Ok(names.len() as i32)

fn main() i32:
    match entries("/no/such/dir"):
        Result.Ok(n) -> println(n)
        Result.Err(e) -> println(e)             # IoError.NotFound
    println(NetError.TimedOut as IoError)       # IoError.TimedOut
    return 0
```

No unit but this one may declare a conversion into `IoError` ([CE2519](../../error-catalog.md#ce2519)). A library that
wants its own vocabulary declares its own error type and converts `IoError` into it.

## Example

```sushi
use <io/fs>
use <io/buf>

fn first_line(string path) string | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)
    return Result.Ok(r.read_line()??.realise(""))

fn main() i32:
    match first_line("/etc/hosts"):
        Result.Ok(line) -> println(line)
        Result.Err(IoError.NotFound) -> println("no such file")
        Result.Err(IoError.PermissionDenied) -> println("not allowed")
        Result.Err(_) -> println("failed")
    return 0
```

## See also

- [I/O Contracts](contracts.md) -- `Reader`, `Writer`, `Seek`: the methods that answer `IoError`
- [File-system ops](fs.md) -- `File`, `open()`, and the path utilities that answer `FileError`
- [Net errors](../net/error.md) -- `NetError`, the same shape for the net modules
- [Unit namespaces](../../design/unit-namespaces.md) -- why a predefined enum has a home, and how a re-export reaches a name
