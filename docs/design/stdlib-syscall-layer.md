# The stdlib system-call layer

**Status: DESCRIPTIVE.** This page records how the stdlib reaches the operating system,
and why. The descriptor layer (`<io/files>`) and the socket layer (`<net/socket>`) are Sushi
source in `sushi_lang/sushi_stdlib/src_sushi/`, over `unsafe external` blocks of libc. No
Python generator calls the operating system. The code is the authority on WHAT is done;
this page is the authority on WHY.

## One route to a descriptor

Every `File` method goes to a descriptor through `read(2)`, `write(2)`, `lseek(2)` and
their positional twins. Nothing goes through libc stdio. `fopen` and `fgets` buffer, and a
`File.write()` through `write(2)` beside a buffered `printf` puts the console output out of
order (ruling R12). Thus there is one route to a descriptor.

The descriptor layer of `<io/files>` is Sushi source (`src_sushi/io/files.sushi`) and has
two halves:

- The sequential half: `fd_read`, `fd_write`, `fd_write_str`, `fd_readln`, `fd_seek`. These
  calls MOVE the position of the descriptor, so a `File` handle is written on them.
  `fd_write_str` calls `fd_write` over `data.as_bytes()` with no copy (#1359).
- The positional half: `fd_pread`, `fd_pwrite`. These calls take the offset as an argument
  and do not move the position, so they are safe on a shared descriptor.

## The line reader (`fd_readln`)

`fd_readln(i32 fd)` (`src_sushi/io/files.sushi`) answers `Result@(Maybe@(string), FileError)`: one line,
with the newline removed. A blank line and the end of file are different answers: a blank
line is `Some("")` and the end is `None`, so a file with a blank line in it does not stop
there. The end of file after some bytes is a last line with no newline
after it, and that is a line.

### Two paths, chosen by whether the descriptor can seek

The reader first asks `lseek(fd, 0, SEEK_CUR)`. A pipe, a socket and a terminal answer -1
(`ESPIPE`).

- **By byte** (the descriptor cannot seek). One `read(2)` per byte. This is the only
  correct shape on such a descriptor: it cannot give back an over-read, so a chunked read
  would take bytes that the next reader owns. `stdin` is frequently a pipe.
- **Chunked** (the descriptor can seek). `pread` reads a chunk of 128 bytes at a computed
  offset, the reader finds the newline in the bytes that arrived, and one `lseek` moves the
  position to the byte after the newline.

The by-byte path is slow. Measured on 2026-08-31 at 200 000 lines: 4.49s, against 0.47s
for a buffered `fgets`, with 3.3s of that in the kernel across 9.3 million
system calls. That is why a seekable descriptor takes the chunked path.

### The chunked path uses ABSOLUTE positions

The start of the line is read one time. Each `pread` asks for `start + len`, and the final
`lseek` is a `SEEK_SET` to `start + consumed`. A relative seek back is the same idea, but
one sign error in it reads the wrong bytes with no error, and that is the worst failure.
At the end of file the position moves to just after what was consumed, so the next
`readln` answers `None` and does not read the tail again.

### The two helpers

Each path is a private function of `files.sushi`: `readln_by_byte` and `readln_chunked`.
The chunked path makes one array of 128 bytes and reads each chunk into it. It finds the
newline with `index_of` on the slice of the bytes that arrived. When the line is shorter
than the first chunk, the chunk itself becomes the string, with no copy. A longer line
collects its chunks in a second array.
The function does not call `read()` or `pread()` again after `EINTR`.

`fd_readln` is under `File.readln()`, the UNBUFFERED read. To read a whole file line by
line, use `BufReader@(R)` and its `lines()` in `<io/buf>` (`docs/stdlib/io/buf.md`).

## errno to an error tag

A failed libc call answers -1 (or a null pointer) and puts the cause in `errno`. The
wrappers turn that cause into the variant of a unit-variant error type -- `FileError` for
`<io/files>`, `NetError` for `<net/socket>` -- and build a `Result.Err` with it. Each
wrapper is Sushi source; no generator reads `errno`.

- **One map for each family.** `FileError.from_errno` (`src_sushi/io/error.sushi`) and
  `NetError.from_errno` (`src_sushi/net/error.sushi`) are the two maps. Each reads the
  errno numbers of `<sys/platform>`, and an unmapped value gives `Other`.
- **`NetError.ResolveFailed`** is the one `NetError` tag that no `errno` reaches. A
  `getaddrinfo` failure answers its own code, and only `EAI_SYSTEM` means "read `errno`";
  every other code is `ResolveFailed`.

### The order of the calls

`close()`, `free()` and `freeaddrinfo()` can all overwrite `errno`. This is the largest
single cause of a wrong variant. So every failure edge reads the tag FIRST, directly after
the failed call, and keeps it; then it cleans up; then it builds the `Err`.

The rule is the same for a wrapper written in Sushi over `errno()` (`docs/ffi.md`,
"Reading `errno`"): `let i32 code = errno()` is the first statement on the failure edge.
The built-in reads `errno` through the same two platform symbols as
`declare_errno_location`.

### EINTR

A `read` or a `write` that a signal interrupts before a byte moves answers -1 with `EINTR`,
and the correct response is to ask again. The Sushi functions `fd_read` and `fd_write`
(and `fd_write_str`, through `fd_write`) compare `errno()` with `EINTR` of `<sys/platform>`
after the call, and call again when the two are equal. A `write` that answers 0 does not go
back to the call: no byte moved, so the loop stops with the error of `errno`.
