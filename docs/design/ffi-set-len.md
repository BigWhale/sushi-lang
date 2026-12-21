# Design: `set_len` on a `u8[]` in an FFI unit

**Status:** implemented 2026-12-19 (issue #1357). The measurements
and the code facts are for `b3bca6f09` (0.20.1). Section 4 and L3 have the change of #1625: a bundled
standard library unit can call the method with no block.

## 1. The problem

A C function such as `read()` writes into a buffer and answers a count. The wrapper makes
the buffer with `from([0; n])`, gives it to C as `poke u8[]`, and cuts it with
`truncate(count)`. The zero fill has no use, because C writes each byte that stays visible.

- **Time.** A 64 KiB read from the page cache is about 22-35 % slower than with no fill. An
  8 KiB read is about 2-10 % slower.
- **Memory.** At the default optimization level, `f.read_bytes(1073741824)` on a file of 15
  bytes uses 1,075 MB of RAM. With no fill it uses 1.5 MB.

The other steps exist. `reserve(n)` makes room and does not fill it, and a `poke u8[]` crosses
as the pointer to its first byte, whatever its length is. After the C call the bytes are in the
buffer, but `len()` is still 0, and no operation can set it.

## 2. Goals

- The descriptor reads and the socket receives have no zero fill.
- User FFI code gets the same tool as the standard library.
- No public signature of the standard library changes.

These are not goals:

- A read into a buffer of the caller (`Reader.read_into`). It is faster by only 2-4 % more, so
  it is a question of API design and not a part of this change.
- The encoders (`hex`, `base64`, `url`). They write their buffers in Sushi, not in C. Section 4
  has the later rule for such a buffer.
- `calloc` for `from([0; n])`.
- A smaller capacity after a short read. The answer keeps its capacity, as today.

## 3. Approaches

| Approach | For | Against |
|---|---|---|
| **1. `set_len` in each unit with an `unsafe external` block (chosen)** | One tool for the standard library and for user libraries. It has the same confinement as `ptr` and `errno()` | Each FFI wrapper must give a correct count |
| 2. An intrinsic for the standard library only | The same speed, and fewer units to trust | User FFI code stays slow |
| 3. Only `read_into` | No new trust | `fd_read`, `File.read_bytes` and `sock_recv` stay slow |

Also rejected:

- **An `out u8[]` parameter mode.** C functions give the count in different ways (`read`,
  `fread`, `getentropy` and `snprintf` all differ), so the compiler cannot find it by one rule.
- **Removal of the fill in the backend.** The compiler cannot know which bytes C writes.
- **`calloc`.** The allocator gives back a used block for a 64 KiB buffer, and must clear it.

## 4. The rule that changes

[FFI Memory Features](ffi-memory.md) said about #1088: "no uninitialized byte is ever readable,
and no new intrinsic sets a length". The new rule is:

> Only `set_len` makes an array longer and writes no element. Only a unit that declares an
> `unsafe external` block, or a unit of the bundled standard library, can call it. The caller
> promises that each byte below the new length is written before a read: by C, or by the
> standard library function itself.

**The bundled standard library (#1625).** `from([0; n])` with a run-time `n` becomes a `calloc`,
so a function that then writes each byte writes a long buffer two times. `upper`, `lower`, `cap`
and `reverse` of `string` use this form:

```sushi
if (bytes.len() <= 0):
    return ""
let u8[] out = from([])
out.reserve(bytes.len())
out.set_len(bytes.len())
```

- The test is `<= 0`, not `== 0`: then LLVM proves a count above 0 and removes the path of L5.
- `reverse` clamps the count with `max(0)` and has no early return. LLVM removes the path of L5
  here too, and it also removes a check in the second loop, which reads `out`. With the early
  return, a text of 165 bytes that is not ASCII is 13 % slower at `--opt O2`.
- `reserve` and `push` in a loop is not a replacement. `push` stops the vectorisation, and the
  loop is 5 times slower.
- Each use has a comment with its proof and its delete condition: Sushi has no safe form that
  allocates one time and writes each element one time, for example a map of exact size. When such
  a form exists, it replaces these uses of `set_len`.

Other stdlib buffers keep the fill (#1628). With `set_len` and an input of 1 MiB or more, at
`--opt O2`, `encode`, `encode_upper` and `decode` of `<encoding/hex>` and of `<encoding/base64>`
gain 0 to 4 %, `secure_bytes` gains nothing, and `normal_host` of `<net/url>` is 22 % slower. The
limit for a change is a gain of 5 %.

Outside such a unit, the compiler still gives the full guarantee. Inside one, a program can
already read unwritten memory: `malloc`, then `load_u8` on the `ptr`. `set_len` adds a new way
for that mistake to leave the unit, inside a normal `u8[]`.

## 5. The behaviour

```sushi
let u8[] buf = from([])
buf.reserve(max.min(READ_MAX))
let i64 got = libc.read(fd, poke buf, buf.capacity())
# the error return stays here: `got` is not negative below
buf.set_len(got)
```

| # | Rule |
|---|---|
| **L1** | `buf.set_len(n)` sets the length to `n` and answers `~`. It writes no element, and the capacity and the buffer stay. `n` can be less or more than the old length. |
| **L2** | The receiver is a `u8[]`. Any other array is [CE2023](../error-catalog.md#ce2023), as for `extend_str`. A `List@(u8)` does not have the method. Only a `u8[]` crosses to C, each bit pattern is a valid `u8`, and a `u8` has no destructor. |
| **L3** | The unit of the call declares an `unsafe external` block, or it is a unit of the bundled standard library. If not, the call is a new error, [CE5021](../error-catalog.md#ce5021). For a generic function, the unit is the one that declares the function, as for `errno()`. |
| **L4** | `n` is an index position: any integer type (docs/adr/0001). |
| **L5** | When `n` is negative or more than `capacity()`, the program stops with a new runtime error, [RE2035](../error-catalog.md#re2035). Its text shows the count and the capacity. |
| **L6** | The method changes its receiver. A `peek` receiver, a constant and a live slice of the array are refused as they are for `truncate`. |

**Why L5 stops the program, when `truncate` clamps.** A clamp changes an unhandled `-1` into an
empty array, and a reader takes an empty array as the end of the file. A count above the
capacity is a wrong wrapper, or a C function such as `snprintf` that answers the size it needs.
A wrapper that accepts such an answer writes the clamp: `buf.set_len(n.min(buf.capacity()))`.

**A forgotten `set_len` is safe.** The array is empty. It does not show old bytes.

**The name is taken in every unit.** An extension `set_len` on an array becomes [CE2097](../error-catalog.md#ce2097). No
Sushi source in the repository has one.

## 6. The compiler

| What | Where |
|---|---|
| The row: one argument, `Receiver.BYTES`, `_an_index`, and the field `ffi_only`, which says "FFI unit or bundled standard library unit only" | `_ARRAY_METHODS`, `semantics/passes/types/arrays.py` |
| The confinement check, after the receiver and the argument count | `check_array_method`, the same file. Its predicate `_may_set_a_length` accepts a bundled standard library unit, and calls `unit_declares_external_block` (`semantics/ffi_boundary.py`), the predicate of [CE5014](../error-catalog.md#ce5014) |
| The effect `_MUTATES` | `METHOD_EFFECTS`, `semantics/method_effects.py` |
| The emitter `emit_dynamic_array_set_len`: one unsigned compare of `n` with the capacity (`emit_bounds_check`, inclusive), which also finds a negative `n`, then `store_len` | `backend/types/arrays/methods/core.py`, with a case in `dispatcher.py` |
| [CE5021](../error-catalog.md#ce5021) and [RE2035](../error-catalog.md#re2035) | `internals/errors/ffi.py`, `internals/errors/runtime.py`, `docs/error-catalog.md` |

The grammar, the parameter modes and SLIR do not change. `dont_panic` does not remove the check
of L5: it removes only index and slice checks.

## 7. The standard library

| Function | Change |
|---|---|
| `fd_read`, `fd_pread` (`io/files.sushi`) | `read_buffer` answers an empty array with a reserved capacity. The C call gets `buf.capacity()`, and `set_len(got)` replaces `truncate(got)` |
| `sock_recv`, `sock_udp_recv_from` (`net/socket.sushi`) | The same change, in `recv_buffer` |
| `read_capture` (`sys/process.sushi`) | `reserve(size)`, and `set_len(got)` after the `assert` |
| `copy_bytes` (`io/files.sushi`) | It calls `from([0; COPY_CHUNK])` directly. It fills one buffer one time and uses slices of it |

`fd_read_all`, `File.read_bytes`, `File.read_at` and `BufReader` get the gain through these
functions.

These sites keep the fill:

- The small buffers (`stat`, `readlink`, `realpath`, `readln_chunked`, the float formats). The
  cost is not important.
- `secure_bytes`. C writes into a 256-byte chunk that is used again, and Sushi copies it to the
  answer.

**A count of 0.** `reserve(0)` on an empty array makes no buffer, so C gets a null pointer and
a count of 0. A probe on macOS gives `EBADF` for `read(-1, NULL, 0)`, as with a real pointer,
and `string.from_bytes` of the empty array gives an empty string. The tests must show the same
on Linux, and for `recv`, `recvfrom` and `fread`.

## 8. Tests

Write them first, and show that they fail. A success test has the leak check.

`tests/ffi/set_len/`:

- A C call writes fewer bytes than the capacity: the length and the bytes are exact.
- `n` is 0, `n` is the capacity, `n` is less than the old length, and a `push` after `set_len`.
- `n` of the types `u8`, `i32` and `u64`.
- A generic function in an FFI unit, called from a unit with no block.
- [RE2035](../error-catalog.md#re2035) for -1, for the capacity plus 1, and for a `u64` above the `i64` maximum.
- [CE5021](../error-catalog.md#ce5021) in a unit with no block.
- [CE2023](../error-catalog.md#ce2023) on an `i32[]`, a `string[]` and a `u8[4]`; [CE2009](../error-catalog.md#ce2009) for the argument count; [CE2006](../error-catalog.md#ce2006) for a
  `string` argument; the refusals of L6.

`tests/stdlib/io/`, `tests/stdlib/net/` and the process tests, where no test has the case now:

- A short read, the end of the file, a count of 0, and an error, for each changed function.
- A process with no output, for `read_capture`.

The two unit gates that list the array methods get a row:
`test_method_mutation_is_one_fact.py` and `test_peek_write_gate_is_total.py`.

**A fixture proves that the fill is gone.** `EXPECT_IR_LACKS` reads the IR of `read_buffer`,
`recv_buffer` and `read_capture`, which hold an `llvm.memset` now.

**Speed and memory are checked by hand**, because the runner has no directive for them. Run the
benchmark of #1357 before and after the change, on the same machine. (`fd_close` answers `~` now,
so its last call needs a `match`.) At 8 KiB and at 64 KiB, at the default level and at `O2`,
`fd_read` and `fd_pread` must be within 5 % of a C loop of `malloc`, the read and `free`. The old
generator did the same steps, and it is not in the repository now. The 1 GiB read of section 1
must use less than 10 MB.

## 9. Documentation

- `docs/ffi.md` ("Byte buffers") and `docs/design/ffi-memory.md` ("A byte buffer"): the new
  pattern and the rule of section 4.
- `docs/stdlib/collections/arrays.md`: the method. `docs/language-reference.md`: the list of
  index positions.
- `docs/agents/one-seam-rules.md`: a row for the one operation that sets a length with no write.
- The doc blocks of `Reader` (`io/contracts.sushi`) and `fill` (`io/buf.sushi`). Remove the cost
  of the fill. Also correct the reason: a Sushi function with a `poke u8[]` parameter can set
  the length of the caller's array.
- `docs/stdlib/io/files.md`, `contracts.md` and `buf.md`: the notes about the fill of #1357.
- The notes of `READ_MAX` and `RECV_MAX`. They say "the largest length of an array", but a
  length is an `i64` now. `READ_MAX` is necessary because macOS refuses a larger count.
- `CHANGELOG.md`, and the navigation of `mkdocs.yml` for this page.

## 10. Left to the builder

- The exact text of [CE5021](../error-catalog.md#ce5021) and [RE2035](../error-catalog.md#re2035): it is in the catalog.
- The name of the new field of `ArraySpec`: `ffi_only`.

## 11. Possible later work

`read_into(poke self, poke u8[] buf, i64 max)` on `Reader` can replace the contents of `buf` and
set its length. `BufReader` can then use one window again and again, with no separate count of
the filled bytes. It needs its own issue and its own ruling.
