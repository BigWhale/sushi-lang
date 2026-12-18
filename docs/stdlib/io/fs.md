# File-System Operations

[← Back to Standard Library](../../standard-library.md)

The `File` handle, `open()`, the console handles, and the composed file-system
operations `stat`, `walk`, `mkdir_all` and `remove_all`.

## Import

```sushi
use <io/fs>
```

## Overview

`io/fs` is a **Sushi-source** standard-library module: it ships as bundled `.sushi`
source and is merged as a compilation unit when you import it. It composes the
`<io/files>` primitives with the `<io/path>` algebra.

It is also where the file HANDLE lives. `File` owns its descriptor, moves to one owner,
and closes when that owner leaves scope. Every method on it is either a perk
implementation (`Reader`, `Writer`, `Seek`, `Drop`) or an ordinary extension method, each
written over the `<io/files>` descriptor primitives -- there is no compiler magic behind
any of them. The full method reference is in [File Operations](files.md), the console
handles are in [Console I/O](console.md), and the buffered layer above the handle is
[Buffered I/O](buf.md).

## Types

The import brings four enums beside the struct. `FileMode` is a predefined enum homed
here. `IoError` -- the predefined channel that `open()` and every method answer -- and
`FileError`, an `error` declaration, are [`<io/error>`](error.md)'s, and `SeekFrom` is [`<io/contracts>`](contracts.md)'s; this
module re-exports `<io/contracts>`, which re-exports `<io/error>`, so `use <io/fs>` alone
lets a unit write all four bare, and `use <io/fs> as fs` puts them behind the dot
(`fs.FileMode.Read()`, `fs.IoError.NotFound`). The perks `Reader`, `Writer` and `Seek`
ride along the same way.

### `FileMode`

```sushi
public enum FileMode:
    Read      Write      Append
    ReadB     WriteB     AppendB
```

The mode `open()` takes. POSIX does not separate text from binary, so each `B` form
opens the file exactly as its plain twin does.

### `FileError`

The variants and the errno values each one covers are listed on [I/O errors](error.md).
`FileError` is what the path utilities (`stat`, `walk`, `mkdir_all`, `remove_all`) and the `fd_*`
primitives answer. A handle method answers `IoError` instead, through the conversion
`FileError as IoError`; a `??` in a body that answers `IoError` calls it (see
[I/O errors](error.md#conversions)).

### `File`

```sushi
public opaque struct File
```

One open file. The struct is opaque: outside `<io/fs>` a program cannot construct it with
fields, and cannot read or write a field ([CE3025](../../error-catalog.md#ce3025)). A File comes from `open()`,
`create_temp()`, [`share()`](files.md#share) or [`File.adopt()`](#fileadopti32-fd-file). The drop of such a File closes
its descriptor. The drop of one of the three console handles does not close the
descriptor, because a program does not own the descriptors it was started with.

`File` implements `Drop`, so it is a moving type: `.clone()` is [CE2431](../../error-catalog.md#ce2431). The one way to
a second owner is [`share()`](files.md#share), and it is a second DESCRIPTOR over the
same open file description rather than a copy of the value -- the offset is shared.

#### `File.adopt(i32 fd) File`

Makes a File that takes the ownership of an open descriptor. The File closes the descriptor
when it drops, so the caller must not close it, and must not adopt it a second time. A
descriptor of -1 gives a handle that is not open.

```sushi
use <io/fs>
use <io/files>

fn body() ~ | IoError:
    let File f = File.adopt(fd_open("notes.txt", FileMode.Write().intent(), 0o644)??)
    f.writeln("Mostly Harmless")??
    f.close()??
    return Result.Ok(~)

fn main() i32:
    match body():
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

A File from the descriptor 0, 1 or 2 owns that console descriptor, and closes it when it
drops. After `stdout := File.adopt(STDOUT_FD)`, the next rebind of `stdout` drops that File
and closes descriptor 1, so `println` writes nothing from then on. To get a second handle on
the console, use `stdout.share()`.

#### `.descriptor() i32`

Gives the descriptor of the handle, or -1 when the handle holds none. The handle keeps the
ownership: the caller must not close the number, and must not use it after the handle closes.

```sushi
use <io/fs>

fn main() i32:
    println(stdout.descriptor())    # 1
    return 0
```

### `stdin`, `stdout`, `stderr`

```sushi
public var File stdin     # descriptor 0
public var File stdout    # descriptor 1
public var File stderr    # descriptor 2
```

Unit variables (`var`, [the reference](../../language-reference.md#unit-variables)), so
each has an address the `poke self` contract methods reach, and a program may rebind one
for a run: `stdout := open("log.txt", FileMode.Write())??` puts every later
`stdout.write(...)` into the file. To put the console back, save a second handle before the
redirect (`let File console = stdout.share()??`) and rebind it after (`stdout := console`). The
saved handle has its own descriptor, which stays open until the program ends. A unit variable is never moved out of, so closing one is refused while
compiling ([CE2436](../../error-catalog.md#ce2436)): `stdout.close()` would take the handle. `STDIN_FD`, `STDOUT_FD` and
`STDERR_FD` are public too, for the caller that wants the number.

### `FileStat`

```sushi
public struct FileStat:
    i64 size
    i64 mtime
    i64 ctime
    i32 mode
    bool is_symlink
```

## Functions

### `stat(string path) FileStat | FileError`

Read the metadata of a path into one `FileStat`. The call makes one `lstat`. For a path that is not a symbolic link, that call gives all the fields. For a symbolic link, the call makes one more `stat`, which follows the link and gives the size, the times and the mode of the target; `is_symlink` is then `true`. A symbolic link with no target gives an error.

```sushi
use <io/fs>

fn main() i32:
    match stat("build/output"):
        Result.Ok(st) ->
            println("size {st.size}, modified {st.mtime}")
        Result.Err(_) -> println("no such path")

    return 0
```

### `walk(string path) string[] | FileError`

Walk a directory tree and collect the regular files, as full joined paths. A directory symlink is not followed, so a loop cannot form. The order follows `read_dir` and is unspecified.

```sushi
use <io/fs>

fn main() i32:
    match walk("src"):
        Result.Ok(files) ->
            foreach(p in files.iter()):
                println(p)
        Result.Err(_) -> println("walk failed")

    return 0
```

### `mkdir_all(string path, i32 dir_mode) ~ | FileError`

Create a directory and every missing parent. An existing directory on the way is kept; losing the creation race to another process counts as success.

```sushi
use <io/fs>

fn main() i32:
    match mkdir_all("out/cache/objects", 0o755):
        Result.Ok(_) -> println("tree is there")
        Result.Err(_) -> println("cannot build the tree")

    return 0
```

### `remove_all(string path) ~ | FileError`

Remove a path and, for a directory, everything under it. A missing path (ENOENT) is
success: the goal state already holds. Any other failure to read the path is an error,
and nothing is removed. A path that goes through a regular file -- `dir/plainfile/child`,
where `plainfile` is not a directory (ENOTDIR) -- is such an error and answers
`Err(FileError.InvalidPath)`, the `shutil.rmtree` answer and not the `rm -rf` one. A
symlink is removed as the link; its target stays.

```sushi
use <io/fs>

fn main() i32:
    match remove_all("out/cache"):
        Result.Ok(_) -> println("cache cleared")
        Result.Err(_) -> println("something is still in use")

    return 0
```

### `copy_tree(string src, string dst) ~ | FileError`

Copy a directory tree to a path that does not exist.

- `src` must be a directory, else `FileError.InvalidPath`. A missing `src` is
  `FileError.NotFound`.
- `dst` must not exist, else `FileError.AlreadyExists`.
- A `dst` inside `src` is `FileError.InvalidPath`, because the copy would never end. The
  function checks this before it copies. It compares the real path of `src` with the real
  path of the parent of `dst` plus the last name of `dst`, so a link or an absolute spelling
  is caught. When a path cannot be resolved, the later `mkdir` gives the error. The check
  stops a mistake. It does not stop another process that changes the paths during the copy.
- A `src` that is itself a symbolic link is not followed. It gives `FileError.InvalidPath`.
- Each file keeps its permission bits. Each directory gets the bits of its source directory.
  A symbolic link is made again as a link with the same target.
- A file of any other type (a FIFO, a device) gives `FileError.Other`.
- A failure leaves the part that was copied.
- A name that is not UTF-8 is not copied correctly. The names come from `read_dir`, as for
  `walk`.

```sushi
use <io/fs>
use <io/files>

fn body() i32 | FileError:
    mkdir("from", 0o755)??
    match write_string("from/a.txt", "a"):
        Result.Ok(_) -> ~
        Result.Err(_) -> return Result.Ok(1)
    copy_tree("from", "to")??
    println("copied: {exists("to/a.txt")}")
    remove_all("from")??
    remove_all("to")??
    return Result.Ok(0)

fn main() i32:
    return body().realise(1)
```

This prints `copied: true`.

## One-shot helpers

Each helper opens a file, does one job, and closes the file. All of them answer `IoError`,
the channel of `open()` and of each read and write. Each one calls `close()` and checks
the answer, so a failed close is an error and not a lost result. The helpers write and
read the whole file in memory.

### `read_to_string(string path) string | IoError`

Read a whole file as text. A file that is not UTF-8 gives `IoError.InvalidUtf8` with the
offset of the first bad byte. A directory gives an error.

```sushi
use <io/fs>

fn main() i32:
    match write_string("note.txt", "Mostly Harmless\n"):
        Result.Ok(_) -> println("written")
        Result.Err(_) -> return 1
    match read_to_string("note.txt"):
        Result.Ok(text) -> println("read: {text.len()} bytes")
        Result.Err(_) -> println("read failed")
    return 0
```

### `read_bytes(string path) u8[] | IoError`

Read a whole file as bytes, with `fd_read_all` of `<io/files>`. A regular file gets one
buffer of its size and one read for its bytes; a pipe or a `/proc` file is read in parts of
64 KiB. Any content is valid.

```sushi
use <io/fs>

fn main() i32:
    match write_bytes("data.bin", from([104, 105, 255])):
        Result.Ok(_) -> println("written")
        Result.Err(_) -> return 1
    match read_bytes("data.bin"):
        Result.Ok(data) -> println("read: {data.len()} bytes")
        Result.Err(_) -> println("read failed")
    return 0
```

### `write_string(string path, string text) ~ | IoError`

Write text to a file. The function creates the file, or cuts it to zero bytes when it
exists. A new file gets the permission bits `0o644`. A missing directory in the path gives
`IoError.NotFound`.

```sushi
use <io/fs>

fn main() i32:
    match write_string("note.txt", "Mostly Harmless\n"):
        Result.Ok(_) -> println("written")
        Result.Err(_) -> println("write failed")
    return 0
```

### `write_bytes(string path, u8[] data) ~ | IoError`

Write bytes to a file, on the same terms as `write_string`. The `File` method of the same
name writes to an open handle; this function takes a path.

```sushi
use <io/fs>

fn main() i32:
    match write_bytes("data.bin", from([104, 105, 255])):
        Result.Ok(_) -> println("written")
        Result.Err(_) -> println("write failed")
    return 0
```

### `append_string(string path, string text) ~ | IoError`

Add text to the end of a file. The function creates the file when it does not exist.

```sushi
use <io/fs>

fn main() i32:
    match append_string("log.txt", "42\n"):
        Result.Ok(_) -> println("appended")
        Result.Err(_) -> println("append failed")
    return 0
```

## Temporary files

The names are made by the C library (`mkstemp()` and `mkdtemp()`), in the directory of
`temp_dir()`. Each name is the prefix and six random characters. The prefix has no `/`.

`create_temp` leaves the file: the caller removes it. `TempDir` removes its whole tree when
its owner leaves scope.

### `temp_dir() string`

The directory for temporary files: `$TMPDIR` when it is set and not empty, else `/tmp`. The
answer has no `/` at the end. The function cannot fail.

```sushi
use <io/fs>

fn main() i32:
    println("{temp_dir().len() > 0}")
    return 0
```

This prints `true`.

### `create_temp(string prefix) (File, string) | IoError`

Make a new file with the permission bits 0o600, and open it for reading and writing. The
answer is the open handle and the path. A prefix with a `/` gives `IoError.InvalidInput`.

```sushi
use <io/fs>
use <io/files>

fn body() i32 | IoError:
    let (File f, string path) = create_temp("mh_")??
    println("made: {exists(path)}")
    f.close()??
    remove(path)??
    return Result.Ok(0)

fn main() i32:
    return body().realise(1)
```

This prints `made: true`.

### `TempDir`

A directory that removes itself and everything under it. The struct is `opaque`: a program
cannot make one over a path of its own, so a `TempDir` cannot remove a directory that it did
not make.

- `path() string` gives a copy of the path. It is empty after `remove()`.
- `remove(nom self) ~ | FileError` removes the tree and gives the error. It consumes the
  handle, so the drop after it does nothing. A failed removal cannot be tried again with the
  same `TempDir`.
- The drop removes the tree and loses the error.

### `create_temp_dir(string prefix) TempDir | FileError`

Make a new directory with the permission bits 0o700. A prefix with a `/` gives
`FileError.InvalidPath`.

```sushi
use <io/fs>
use <io/files>

fn main() i32:
    match create_temp_dir("mh_"):
        Result.Ok(dir) ->
            println("made: {is_dir(dir.path())}")
        Result.Err(_) -> println("not made")
    return 0
```

This prints `made: true`. The directory is gone after the call.

## Extension methods

One extension method on a predefined enum is public. This module is the home of
`FileMode`, so the method travels with the type: a unit that holds a `FileMode` calls it
with no import. The stdlib uses it to talk to the descriptor layer; a program needs it
only when it calls an `fd_*` primitive itself. The twin for `SeekFrom`,
[`SeekFrom.whence()`](contracts.md#seekfromwhence-i32), is in `<io/contracts>`, the home
of `SeekFrom`.

### `FileMode.intent() i32`

The intent that [`fd_open`](files.md#the-descriptor-layer)
takes: `0` read, `1` write, `2` append. A `B` form answers the same number as its plain
twin.

```sushi
use <io/fs>

fn main() i32:
    println("append is intent {FileMode.Append().intent()}")
    println("the end is whence {SeekFrom.End().whence()}")
    return 0
```

## See also

- [File I/O](files.md) — the `File` method reference, and the primitives underneath
  (`read_dir`, `mkdir`, `remove`, the stat fields)
- [I/O contracts](contracts.md) — `Reader`, `Writer` and `Seek`, which is what a function
  names when it wants a capability rather than a type
- [Buffered I/O](buf.md) — `BufReader` and `BufWriter` over any handle
- [Path algebra](path.md) — the joins this module builds its paths with
