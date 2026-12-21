# String Value Representation

Status: **Decided** (keep the 3-field fat pointer; the size is an `i64`).

## Decision

A `string` value is a **3-field fat pointer**:

```
{ i8* data, i64 size, i8 flags }   // 24 bytes (aligned)
```

| Field | Offset | Type |
|---|---|---|
| `data` | 0 | `i8*` |
| `size` | 8 | `i64` |
| `flags` | 16 | `i8` |
| padding | 17..24 | |

The `flags` field holds two bits:

| Bit | Value | Meaning |
|---|---|---|
| `OWNED_BIT` | 1 | the value owns a heap buffer, and RAII frees it at scope exit. Clear: a global-backed literal or a borrow, never freed |
| `ASCII_BIT` | 2 | every byte is below 0x80, so a character index is a byte offset |

The destructor reads the owned bit only: `if flags & OWNED_BIT: free(data)`. A test of the
whole field (`flags != 0`) reads the ASCII bit as the owned bit, and frees a literal.

### The ASCII bit

A clear ASCII bit means "not known". It is always safe: the count and the offset then scan
the bytes. A set bit on text that is not ASCII gives a WRONG ANSWER (a byte offset read as
a character index), so a producer sets the bit only when it knows that every byte is ASCII:

| Producer | The ASCII bit |
|---|---|
| a literal (`literal_fat_pointer`, `backend/runtime/strings.py`) | set when every byte of its text is below 0x80; the compiler knows the text |
| `clone` (`_clone_string_value`, `backend/expressions/memory.py`) | kept from the source; the owned bit is set |
| `concat` and the append of `s := s.concat(x)` (`emit_string_concat`, `emit_string_append`, `backend/runtime/string_methods.py`) | the AND of the two bits |
| `to_str` of an integer or a float (`backend/runtime/formatting.py`) | set: `sprintf` writes ASCII |
| `to_str` of a `char` (`emit_char_to_string`, `backend/types/primitives/chars.py`) | set only for a char below 0x80, the one char of one byte; clear for every other char |
| a string view `s[a..b]` (`slice_value`, `backend/types/arrays/indexing.py`) | kept from the source; the owned bit is clear |
| a view from a string method: each part of `split_once` and `rsplit_once`, the answer of `trim`, `tleft`, `tright`, `strip_prefix`, `strip_suffix`, the payload of `get(a, b)`, and each item of `split`, `lines` and `split_whitespace` (`string_view`, `backend/string_layout.py`), and the answer of `__sushi_byte_view(start, size)` (a bundled stdlib unit only) | kept from the source; the owned bit is clear |
| `sleft` and `sright` (`collections/strings.sushi`) | kept from the source: `sleft(n)` answers `get(0, n)`, and `sright(n)` a slice `self[first..]`, or `self` |
| `repeat` (`collections/strings.sushi`, through `__sushi_string_from_valid_bytes`) | kept from the receiver (`__sushi_ascii_bit()`), with no scan |
| `upper`, `lower`, `cap` (`collections/strings.sushi`, through `__sushi_string_from_valid_bytes`) | kept from the receiver (`__sushi_ascii_bit()`), with no scan. The case maps change ASCII bytes only, so the bytes are valid UTF-8 |
| `reverse` (`collections/strings.sushi`, through `__sushi_string_from_valid_bytes`) | the answer of `is_ascii()` of the receiver, which scans when the bit is clear. An ASCII text then needs no second loop, and that loop costs much more than the scan. `reverse` keeps each character whole, so the bytes are valid UTF-8 |
| `replace` (`collections/strings.sushi`, through `__sushi_string_from_valid_bytes`) | the AND of the bits of the receiver and of the new part (`__sushi_ascii_bit()`) when a match occurs, else kept from the receiver (a clone) |
| `pad_left`, `pad_right` (`collections/strings.sushi`, through `__sushi_string_from_valid_bytes`) | the AND of the bits of the receiver and of the pad (`__sushi_ascii_bit()`) when a pad is added, else kept from the receiver (a clone) |
| `join` of a `string[]` (`collections/strings.sushi`, through `__sushi_string_from_valid_bytes`) | the AND of the bits of the separator and of every element (`__sushi_ascii_bit()`); kept from the element for one element (a clone) |
| `string.from_bytes(nom b)` and `ptr.to_string(off)` (`emit_checked_text`, `backend/types/arrays/methods/utf8_validate.py`) | set by the UTF-8 check: set when every byte is below 0x80 |
| `__sushi_string_from_valid_bytes(nom b, is_ascii)` (`_string_from_valid_bytes`, `backend/slir/intrinsics.py`; a bundled stdlib unit only) | the `is_ascii` argument; the caller knows the bytes |
| `StringBuilder.finish()` (`collections/string_builder.sushi`, through `__sushi_string_from_valid_bytes`) | the field `is_ascii` of the builder: set by `new()`, then the AND of `s.is_ascii()` for each `push(s)` and of `c.is_ascii()` for each `push_char(c)`. A `push` scans a text whose bit is clear: the field is a part of the equality, the hash and the text form of the builder, so it must be exact |
| each cluster of `graphemes` (`Graphemes.next`, `cli/term.sushi`, through `__sushi_string_from_valid_bytes`) | set when the whole text is ASCII (`is_ascii()` one time, in `graphemes`); else clear. A cluster ends on a code point boundary of a valid text, so its bytes are valid UTF-8 |
| `to_hex`, `to_bin` and their `_width` forms (`radix_digits`, `collections/strings.sushi`, through `__sushi_string_from_valid_bytes`) | set: each byte is an ASCII digit or letter. `to_fixed` (`fixed_digits`) does not use the intrinsic: `snprintf` follows the locale, so its bytes go through `string.from_bytes` |
| the answer of `truncate` and `truncate_with` (`cut`, `cli/term.sushi`, through `__sushi_string_from_valid_bytes`) | set when the text (and the tail, when the tail is used) is ASCII; else clear. Each piece ends on a code point boundary of a valid text: a cluster, or an escape sequence, which ends after an ASCII byte, after a whole character or at the end of the text. The tail is a valid text. So the bytes are valid UTF-8 |
| an interpolation `"{a}-{n}"` (`emit_interpolation`, `backend/types/display.py`) | the AND of the parts: the bit of a string part, set for a `char` below 0x80, set for a number and a `bool`, clear for a part through `Display` |
| an empty answer (`repeat` with `n <= 0` or an empty receiver, `join` of no element) | set |
| every other producer | clear |

`string.is_ascii()` (inline, in `backend/runtime/string_methods.py`) gives
the exact answer to the user. It reads the bit through `ascii_of`: a set bit answers true
at once. A clear bit means "not known", so the method then reads the bytes, 8 at a time
(`load_word`, `backend/runtime/text_scan.py`), then the tail, and stops at the first byte at or
above 0x80. A view of the ASCII part of a text that is not ASCII thus answers true.

### The character count, the character offset and the character range

`backend/string_chars.py` holds the ONE entry for each:

- `emit_char_count(b, s)`: the size when the ASCII bit is set, else `llvm_utf8_count`.
- `emit_byte_offset(b, s, i)`: when the ASCII bit is set, `i` for `0 <= i <= size` and -1
  for an index out of that range, else `llvm_utf8_byte_offset`, which gives the same answers.
- `emit_char_range(b, s, a, e)`: the byte offsets of the characters `a` and `e`, and the
  check `0 <= a <= e <= count`. When the ASCII bit is set, the offsets are `a` and `e`,
  else `llvm_utf8_char_range` finds the offset of `a` and goes on from it to `e`: ONE
  forward scan. A string slice and a string index call it (`CharRange`, docs/design/ir.md).
  With no `e` (the open slice `s[a..]`) the end offset is the size, the check is
  `0 <= a <= count`, and only `emit_byte_offset` finds the offset of `a`.

Every string method that counts characters or finds the byte of a character calls them.
They live in the backend, so every emitter of the backend and the Sushi half of the string module can use them
(`semantics` never imports `backend`).

`llvm_utf8_count` counts the bytes that are not continuation bytes (`10xxxxxx`), eight at a
time, as Rust `core::str::count` does. It loads eight bytes as one `i64` with alignment 1
and computes:

```
lead   = ((~w >> 7) | (w >> 6)) & 0x0101010101010101
count += ctpop(lead)
```

Bit 0 of each byte of `lead` is set when bit 7 of that byte is 0 (ASCII) or bit 6 is 1 (a
lead byte). A byte loop counts the tail of fewer than eight bytes. A character can cross
the edge of a word: the count reads each byte alone, so the edge has no effect.

`llvm_utf8_byte_offset` uses the same `lead`. While eight bytes remain and
`count + ctpop(lead) <= target`, the start of the target character is not in the word, so it
adds the word and steps eight bytes. Then a byte loop finds the lead byte of the target in
at most eight bytes. `reverse` is Sushi and counts nothing: it writes the bytes in the
opposite order, and for a text that is not ASCII it then turns the bytes of each character
of more than one byte back.

The `size` field is an `i64` (ADR 0001, the index type is `i64`). The surface `size()`
answers the field as it is, and `len()`, `find`, `find_last` and `count` answer an `i64`.
Every string function reads the size as the `i64` and counts in `i64` (#1376): a loop
counter, an offset, a compare, a `malloc` or `mem*` count and a `write` count. No code cuts
the size to `i32`. `replace` is Sushi: it writes to a `u8[]` that grows, and a size that the
memory cannot hold stops the program with RE2021. `repeat`, `pad_left`, `pad_right` and `join` are Sushi: `byte_room` saturates their product
below the `i64` maximum, `byte_sum` does the same for the sum of `join`, and `u8[].reserve` stops the program with RE2021. A print writes the bytes in parts
of at most 1 GiB, because one `write(2)` takes fewer than 2^31 bytes. The index argument of
`sleft`, `sright` and `get` is an `i64`, with no narrowing. So are the count of
`repeat` and the width of `pad_left` and `pad_right`: only the `i64`
maximum stops the program with RE2033. One
narrowing to `i32` stays, in `backend/llvm_utils.py`: the `%.*s` precision of a trap text
saturates (`precision_as_i32`).

We keep this representation. We do **not** switch to packing `owned` into the high bit
of `size` (the 2-field alternative).

### The one seam

`sushi_lang/backend/string_layout.py` is the one definition of the type and of its size
field, and of its flags. The backend type mapper and the string emitters both get the
type from it.

| Entry | What it does |
|---|---|
| `string_type()` | the LLVM type |
| `string_size_i64(b, s)` | the size of a value at the stored width, the `i64` |
| `string_size_at(b, p)` | the size of the string at an address, the `i64` |
| `with_string_size(b, s, n)` | a value with a new size (an `i32` size is sign-extended, `backend/stored_width.py`) |
| `string_value(b, data, n, owned, ascii=False)` | a new value; each flag is an `int` or an `i1` |
| `string_constant(data, n, owned=0, ascii=False)` | a new constant; every field stays concrete |
| `owned_of(b, s)`, `ascii_of(b, s)` | one flag of a value, an `i1` |
| `with_flags(b, s, owned, ascii)` | a value with new flags |
| `STRING_BYTES`, `SIZE_OFFSET`, `FLAGS_OFFSET` | the ABI size and the byte offsets |

The gate `tests/unit/test_string_size_is_one_seam.py` refuses a raw access to field 1
outside this module, and a second spelling of the type. The gate
`tests/unit/test_string_flags_have_one_reader.py` refuses a raw access to field 2.

### The valid-UTF-8 rule

Every `string` holds valid UTF-8 (Ruling R7 a2). Code may trust it: a character index and a
decoder never meet a bad byte. The bytes that the program did not make come in at a
boundary, and each boundary repairs them in ONE place, `emit_utf8_repair`
(`backend/string_repair.py`):

| Boundary | The repaired `string` | The exact bytes |
|---|---|---|
| the arguments of the program | `main(string[] args)` | `args_bytes()` of `<sys/env>` |
| the environment | `getenv` of `<sys/env>` | `getenv_bytes` of `<sys/env>` |
| a directory entry | `read_dir` of `<io/files>` | `read_dir_bytes` of `<io/files>` |
| a C function that answers `string` or `Maybe@(string)` | the answer | declare a `ptr` return, then `ptr.to_bytes(0)` |

The repair copies valid bytes as they are. Each maximal bad subsequence becomes ONE U+FFFD
(`EF BF BD`): a lead byte and the continuation bytes that can still follow it are one
subsequence, and a byte that cannot start a sequence is a subsequence alone. This is
Unicode 3.9, "U+FFFD Substitution of Maximal Subparts", the rule of WHATWG and of Rust
`String::from_utf8_lossy`. Examples: `a FF b` gives `a U+FFFD b`; `F0 9F` at the end gives
one U+FFFD; `F0 9F 41` gives U+FFFD then `A`; `ED A0 80` (a surrogate) gives three U+FFFD,
because `ED A0` is not the start of a valid sequence.

The repair scans one time with the one validator (`emit_utf8_check`). When all bytes are
valid, the answer is an owned copy with the ASCII bit of the scan. Else the answer holds at
least one U+FFFD, so its ASCII bit is clear. The repair reads no byte past the size.

`string.from_bytes` does not repair: it answers `Utf8Error` (Q4e). The repair is only at the
boundary of the program, where no error can go back (argv), or where an error would stop a
program for bytes that it only prints.

The other conversions check and do not repair: `string.from_bytes(nom b)` and
`ptr.to_string(off)` answer `string | Utf8Error` through one emitter, `emit_checked_text`
(`backend/types/arrays/methods/utf8_validate.py`). The text reads of the io contracts
(`read`, `read_all`, `read_line`, `readch`) answer `IoError.InvalidUtf8(offset)`. No form
converts bytes to a string with no check, except one stdlib-only intrinsic:
`__sushi_string_from_valid_bytes(nom u8[] b, bool is_ascii) string`. It gives the buffer of
the array to an owned string with no copy and no scan, and sets the ASCII bit from
`is_ascii`. `StringBuilder` keeps its bytes valid UTF-8 in each method, so its `finish()`
uses it. Only a bundled stdlib unit may call it (`Unit.may_use_stdlib_internals`); a call in
other code is CE0165, in the typecheck pass where the call resolves.

Four more built-ins are for a bundled stdlib unit only, with the same gate. They let a string
method be written in Sushi over bytes:

- `s.__sushi_byte_view(i64 start, i64 size) string` is a view of `size` bytes of `s` at the
  byte offset `start`. Nothing checks the range, and the caller gives character boundaries.
  It is a method with a row of `VIEW_ANSWERS`, so its answer has the borrow rules of `trim`.
- `bytes.__sushi_last_index_before(u8 v, i64 end) i64` is the last index below `end` of a
  `u8[]` or an `i8[]` that holds `v`, or -1. The caller promises `end <= bytes.len()`, and
  nothing checks it. It reads eight bytes as one word, which Sushi cannot express, and a loop
  in Sushi over single bytes is much slower. When Sushi can express that read, the loop can be
  Sushi, and this method goes.
- `s.__sushi_ascii_bit() bool` is the cached ASCII bit of `s`, and it reads no byte. False can
  mean "not known", so a producer uses it only to copy the bit. `is_ascii()` scans a text whose
  bit is clear up to its first byte at or above 0x80, on each call. When the string value gets a
  second flag for "known to be not ASCII", `is_ascii()` answers at once and this method goes.
- `bytes.__sushi_index_of_from(u8 v, i64 start) Maybe@(i64)` is `index_of_from` of a `u8[]` or
  an `i8[]` with no clamp of `start`. The caller promises `0 <= start <= bytes.len()`, and
  nothing checks it. It exists because the compiler cannot prove that range. When the compiler
  proves it and removes the clamp of `index_of_from`, this method goes.

A search from the start needs no intrinsic that holds the search. `contains`, `index_of` and
`index_of_from` of a `u8` and an `i8` element call `memchr`, so `index_of_from` finds the first byte of the needle
and `eq_range`, which calls `memcmp` for 8 or more elements of these two types, compares the
rest. `find_from` is written in this way, and so is `find_bytes`, the search of `contains`,
`find`, `count` and `replace`, which knows that its start is in range and calls
`__sushi_index_of_from`. When the last two first bytes were near (each less than 16 bytes
after the search started), `find_bytes` reads the next 16 bytes one at a time before it calls
`memchr`: a text with many such bytes then needs few calls. In `count` and `replace`, one near
match is enough: the next search starts with this read. `find_last` has the same form from the end: `__sushi_last_index_before` finds each first byte of the needle,
and `eq_range` compares the rest.

The C `main` keeps argc and argv in two globals (`SAVED_ARGC_SYMBOL`, `SAVED_ARGV_SYMBOL`,
`semantics/externs_manifest.py`), and `<sys/env>` reads them as C variables, so
`args_bytes()` works also when `main` takes no arguments. Only a bundled stdlib unit may
declare the two globals (CE5013 refuses them in another unit).

## How the design differs from Rust, and why

Rust is the nearest model: UTF-8 text, a `char` that is a Unicode scalar value, and views
that are checked at compile time. Sushi makes six different choices. "Planned" marks a part
that is not in the compiler yet.

**1. One string type.** Rust has `String`, `&str`, `Box<str>`, `Cow<str>`, `OsString` /
`OsStr` and `CString` / `CStr`. Sushi has one `string`. A view is a `string` with the owned
bit clear. Thus a user learns no conversions between types, and each method works on an
owned value and on a view. Rust keeps a view safe with a lifetime in its type; Sushi keeps
it safe with the borrow checker, which follows the owner of each view and refuses a view
that lives longer than its owner (CE2411, CE2412). The cost: a flags byte in each value,
and a test of the owned bit before each `free`.

**2. Facts about the text are in the value.** The ASCII bit is set when a string is made,
and every producer keeps it (the table in "The ASCII bit"). Rust has no such bit, because
its indexes are byte offsets. Sushi counts characters (point 3), so it needs a fast path:
with the bit, a character index is a byte offset, and `s[i]` and `s[a..b]` cost O(1). The
cost: a set bit on text that is not ASCII gives a wrong answer, not a crash. Thus the flags
have one reader and one writer, and a gate for each ("The one seam").

**3. An index counts characters.** `len()` and `[]` count characters; `size()` counts bytes.
No index can cut a character in two, so Sushi has no equivalent of the Rust panic "byte
index is not a char boundary" (`&s[a..b]`, `split_at`, `truncate`, `insert`, `drain`).
The cost: a scan on text that is not ASCII. Thus the scans have one entry each
(`backend/string_chars.py`), read eight bytes at a time, and make one pass for a range.

**4. The compiler knows a string range.** In Rust, a slice of a `str` is library code (the
`Index` trait), and LLVM optimizes it. In Sushi a cut is the SLIR value `CharRange`
(docs/design/ir.md). Thus the compiler makes one scan, not three; it counts the full length
for the trap text only in the trap block; it takes the end of `s[a..]` as the size with no
scan; and it links the scan code only into a program whose SLIR cuts or counts a string
(#1395). The cost: a row in the SLIR verifier and in each totality gate.

**5. Validity is guarded at one place, not by a type.** Rust keeps the bytes of the OS in
`OsString`, and the user converts them when needed; `env::args()` stops the program on an
argument that is not Unicode. Sushi converts at one repair seam: each run of bad bytes
becomes U+FFFD, and a byte twin gives the exact bytes (`args_bytes()`, `getenv_bytes()`,
`read_dir_bytes()`, `ptr.to_bytes()`). Every other conversion checks: `string.from_bytes`
and `ptr.to_string` answer `string | Utf8Error`, and the text reads of the io contracts
answer `IoError.InvalidUtf8`. A text read never cuts a character: it reads the missing
bytes of the last character (at most 3) after the bound. Thus every `string` is valid UTF-8, and no decoder needs a
defensive path. The cost: the repair changes bytes without a message, unless the user
reads the twin.

**6. A privilege belongs to a unit, not to `unsafe`.** Rust's `String` uses `unsafe`
(`from_utf8_unchecked`) in its own code. Sushi has no `unsafe`. The fast path of the
string builder is an intrinsic that only a bundled stdlib unit can call (CE0165). The
`dont_panic` marker reads the same predicate, `Unit.may_use_stdlib_internals`. Thus no user
code can make a string that is not valid UTF-8.

The same as Rust: `char` is a Unicode scalar value of 32 bits; `trim` and the
methods like it answer views (as Rust answers `&str`); an iterator is lazy. The
iterator adapters (`take`, `skip`, `chain`, `step_by`, `take_while`, `flat_map`) are
compiler built-ins, not generic library code (docs/design/iteration.md).

A trap stays where the user asks for it: `s[a..b]` and `s[i]` stop the program with RE2028
and RE2020 when the range is not in the text. Each has a twin that cannot fail: `sleft` and
`sright` clamp, and `s.get(i)` answers a `Maybe@(char)`.

## Why a runtime ownership bit at all

String-value RAII has to free heap strings (interpolation, string methods,
`from_bytes`, int/float formatting) but must never free a global-backed literal. The
two are the **same `string` type** and flow indistinguishably through generics,
containers, `Result`/`Maybe` payloads, and `nom` parameters. Ownership therefore
cannot be recovered from the static type.

The considered alternative was **compile-time ownership tracking** (mark each binding
as owning/borrowed and thread that through the type system). That is invasive and
fragile: every generic instantiation, container element, and payload slot would have to
carry the owning-or-not fact. A **runtime bit** makes every `string` self-describing, so
RAII, move, and borrow all work uniformly wherever a string flows. This mirrors the
closure fat value's `drop_ptr` slot. The runtime bit won, and that choice is not in
question.

## Why 3-field, not high-bit-packed `owned`

Given a runtime bit, the only sub-choice is where to store it:

| | 3-field `{data, size, owned}` (chosen) | High-bit in `size` |
|---|---|---|
| String size | 24 B | 16 B |
| `Result@(string, E)`/`Maybe@(string)` enum | 32 B (`{i32, [3 x i64]}`) | 24 B (`[2 x i64]`) |
| `size` reads | clean integer, no masking | **every** read must mask off the ownership bit |
| Failure mode of a missed site | a type mismatch in the IR → **loud crash**, easy to find | a masked *size* read is wrong by 2^63 → **silent corruption** |
| Number of hazard sites | few, all in the one seam | many (`.len()`, `%.*s` precision, comparison, bounds, every method) |

Every enum is `{i32 tag, [K x i64] data}` with the payload at offset 8, so
`Result@(string, StdError)` and `Maybe@(string)` are `{i32, [3 x i64]}`, 32 bytes. The
3-field shape costs one word more than the high-bit shape, here and in each `string[]`
element.

High-bit packing trades a small, closed, **loud** problem for a large, open, **silent**
one. It would have to mask the ownership bit at every one of the dozens of places that
read a string's size; missing one yields a wrong length that corrupts rather than
crashes. The 3-field shape keeps `size` a clean integer, keeps `owned` orthogonal and
inspectable, and is simpler.

## The ABI fallout, and why it does not justify switching

The 24-byte, 3-field shape has two ABI hazards, and both are **guardable**:

- **Manual payload byte-copies.** The enum layout `{i32 tag, [K x i64] data}` puts the
  payload base at an 8-aligned offset, and every payload offset is naturally aligned
  (`TypeSizing.payload_field_offsets` is the one authority), so the `owned` byte and the
  size survive every payload store and load. An emitter that copies a string into a
  payload by hand copies `STRING_BYTES`, never a number it spells itself.
- **Manual `mem*` lengths.** The backend uses the `i64`-length `llvm.memcpy`/`memmove`
  intrinsics. A size read as the surface `i32` is zero-extended; `string_size_i64` gives
  the stored `i64` directly. The by-value passing/return of the enum itself is handled
  correctly by LLVM's target ABI lowering; the backend has no manual `sret`/`byval`, so
  there is no separate aggregate-ABI hazard.

Two CI gates prevent a recurrence. `tests/unit/test_mem_intrinsic_is_one_seam.py` refuses
an `llvm.mem*` declaration outside the one seam (`backend/expressions/memory.py`) and any
declaration with an `i32` length. `tests/unit/test_string_size_is_one_seam.py` refuses a
raw read or write of the size field outside `backend/string_layout.py`.

## Consequence

The rules for compiler code touching strings:

- Read and write the size only through `backend/string_layout.py`.
- **Read the size at its `i64` width** (`string_size_i64`) and count in `i64`; pass it to
  the `i64`-length `mem*` intrinsic as it is.

See `sushi_lang/backend/runtime/strings.py` and the stdlib `declare_memcpy` helper
(`sushi_lang/sushi_stdlib/src/libc_declarations.py`) for the pattern.

## A `string` moves

This section answers a different question from the decision above: whether a `string` *value*
is copied or moved at an ownership sink. See `docs/design/ownership-conventions.md` for the full
model; the short version:

A `string` **moves** by value like every other type that owns heap (`T[]`, `List@(T)`,
`Own@(T)`, `HashMap@(K, V)`, a capturing closure). Passing a `string` local to a `nom` parameter,
rebinding it, or putting it in a constructor field moves it — reusing the source afterward is
**[CE2405](../error-catalog.md#ce2405)**. The one exception: a `string` bound directly from a string literal (`let string s =
"hi"`) owns nothing (it points into `.rodata` with `owned = 0`), so *that binding* classifies as
owning no heap and behaves like a copy — both the original and any number of downstream bindings of
it stay usable, because nothing was ever transferred. This exception is tracked per-**binding**, not
per-**type**: `BuiltinType.STRING` carries no such flag, so a `string` field inside a struct, or a
`string` produced by interpolation, a method call, or a rebind, is an ordinary MOVE with no exception
— see `docs/memory-management.md` for worked examples.

**Why the runtime `owned` bit still matters, given that the compiler tracks ownership statically
for strings too.** It would be tempting to think a compile-time MOVE/PLAIN classification makes the
runtime bit redundant. It does not, for the reason in "Why a runtime ownership bit at all",
above: static tracking is necessarily conservative at every
point it cannot prove ownership statically — a rebind whose value depends on a runtime branch, a
value arriving through a generic type parameter, a `string` read out of a container. In every one of
those cases the compiler's honest answer is "treat this as owning a buffer, to be safe" (the same
default an unstated `FunctionType.captures` takes), and the runtime bit is what makes that
conservative answer **free**: freeing a `string` whose `owned` bit happens to be `0` — a
conservatively-registered borrow, a literal that flowed through a code path the compiler could not
fully track — costs one branch and no `free()` call. Without the bit, "when in doubt, assume owning"
would mean "when in doubt, actually free," which is unsound the moment the doubt is wrong. The bit
is what lets the type system be conservative without being wrong.

## The order operators read bytes

`<`, `>`, `<=` and `>=` on two strings are a byte order, which agrees with Rust and Go.
`emit_string_order` (`backend/runtime/strings.py`) builds one three-way `i32` and then applies
the operator once, so all four operators share a single path:

1. `n` is the smaller of the two sizes.
2. When `n` is zero, no call is made and the byte difference is zero. `memcmp` requires two
   valid pointers even for a length of zero. Each empty answer is the static empty string
   (`empty_string`, `backend/string_layout.py`; an owned buffer of size 0 goes through
   `owned_or_empty`, which frees it), so `data` is never NULL. `==`, `!=`, `starts_with`,
   `ends_with` and the byte search also skip `memcmp` for zero bytes (#1428).
3. Otherwise the byte difference is `memcmp(lhs.data, rhs.data, n)`, with `n` zero-extended
   from `i32` to `i64` — the standing rule of this document.
4. The answer is the byte difference when it is non-zero, and `lhs.size - rhs.size` otherwise.
   The sizes are read as the surface `i32`, and a size is non-negative, so that subtraction
   cannot overflow.

`memcmp` compares as `unsigned char`. That is what makes the order a byte order rather than a
signed-char order, and UTF-8 keeps code points in numerical order, so the byte order and the
code-point order agree. The length tiebreak in step 4 is what makes a prefix less than the
longer string that starts with it.

The `owned` bit takes no part in a comparison. Both operands are read, never consumed, so a
literal and a heap-backed string compare the same way and an owning temporary is still freed
when its scope ends.

What this order is NOT: a collation. It puts every capital before every lowercase letter, and
it does not normalize, so the two spellings of `é` are neither equal nor adjacent. Equality
(`==`, `!=`) keeps its own faster path, which answers from the two sizes alone when the lengths
differ and never reaches `memcmp`.

## Update (2026-09-30): the bytes in place, and a string that takes a buffer

Two primitives of the representation are in the language now (#1091). `s[i]` reads the
byte `data[i]` after a bounds check against `size`, and `string.from_bytes(nom b)` moves
a `u8[]` descriptor's `data` into the string with `size = len` and `owned = 1`. The
array's capacity is dropped: a string frees `data` and nothing reads past `size`.
Since Phase C of the string view, `from_bytes` checks the bytes as UTF-8 first and
answers `string | Utf8Error`; the same scan sets the ASCII bit, and bad bytes are freed.

A string made this way has no NUL after its last byte, and that is correct for the
representation: every string operation reads `size`, and a C boundary copies through
`emit_to_cstr`, which writes its own NUL. `s[i] := v` is refused ([`CE2113`](../error-catalog.md#ce2113)): a literal's `data`
is in `.rodata`, and a string is immutable in every other position too.

## The `char` type

A `char` is one Unicode scalar value: a code point from U+0000 to U+10FFFF that is not a
surrogate. It is the code point in an `i32` (4 bytes, aligned to 4), and a plain value. The
literal is `'x'`. Its escapes go through the one decoder of a string literal
(`process_string_escapes`), so a char refuses the escapes that a string refuses, with the
same codes. The facts that every layer reads are in one module, `semantics/chars.py`: the
largest scalar value, the surrogates, the one cast (`c as u32`) and the spelling of a char
in a diagnostic.

These rules bind:

- **A char is no number.** It has no arithmetic, and a number literal does not take the
  type `char`. The code point is `c as u32`. The way back can fail, so it is
  `char.from_u32(v)`, which answers `Maybe@(char)` (safe by default: no form of the
  conversion stops the program).
- **The order is the order of the code points**, unsigned. UTF-8 keeps that order, so two
  chars order as their one-character strings order.
- **The UTF-8 bytes of a char** come from one emitter, `emit_char_utf8`, in
  `backend/string_chars.py`. `to_str`, `print`, a hole, the held string form and the hash
  read it. The hash of a char is the hash of its bytes, so `c.hash()` is
  `c.to_str().hash()`.
- **`to_str` sets the ASCII bit only below 0x80** (the table in "The ASCII bit"). A char
  above 0x7F is two to four bytes, and a set bit would give a wrong count and a wrong
  slice after a concat with ASCII text.
- **A held char prints in single quotes**, as a held string prints in double quotes. A
  hole, `print` and `to_str` write the character alone.
- **A match on a char** reads the integer pattern machinery: an arm is an interval of code
  points (`semantics/integer_patterns.py`). The column of the one checker has a gap at the
  surrogates, so a match needs no arm for them. The gap takes part in each question of
  the checker: the arms cover a column, an arm is dead, and a range shares values with
  the arms above (`_split` in `exhaustiveness.py` removes it).
- **A diagnostic spells a char** as a char literal: the character itself when it prints,
  else an escape (`'\x1f'`, `'\uffff'`). A character above U+FFFF that does not print
  has no escape, so a diagnostic writes its code point: `U+10FFFF` (upper-case hex, at
  least 4 digits, no quotes). Ruling of 2026-12-08 (#1432); a `\u{...}` escape is a
  language change and is not part of it.
- **A char does not cross the C boundary** (CE5003). C gets the code point as a `u32`.

`is_ascii_alpha` (named `is_ascii_alphabetic` until the `u8` ASCII methods became built in)
and the case methods read ASCII only. A Unicode table for them is later
work.

## Update (2026-12-06): `s.get(a, b)`, and no `s`, `ss` and `char_at`

Ruling R3 removes the three clamp methods `s(start, end)`, `ss(start, length)` and
`char_at(i)` (BREAKING), and adds `s.get(a, b) Maybe@(string)`. `get(a, b)` answers a view
of the characters `a..b` of the receiver: `{data + first, last - first, flags}` with the
owned bit clear and the ASCII bit of the receiver (`string_view`). It answers `None` when
`0 <= a <= b <= len()` is false, and it never traps. One character-range scan
(`emit_char_range`) finds the two byte offsets and the check: O(1) with the ASCII bit, one
scan without it. The generated function is `string_get`; it calls no `malloc`.

`get` has two rows of the string method table: `get(i)` is an inline row (`INLINE_SPECS`)
and `get(a, b)` a generated row (`METHOD_SPECS`). Each lookup takes the name and the
argument count (`string_method_spec`, `STRING_METHOD_ARITY`), and the callee of SHIR keeps
the count for a name with two rows (`BuiltinMethod.arity`). `VIEW_ANSWERS` holds
`("get", 2)`, so the rules of the views of `split_once` below apply to the payload, and
`get(i)` stays a `char` read.

A moved call takes the form that keeps its safety: `sleft` / `sright` when one end can go
out of range (`s(a, end)` with a clamped `a` is `s.sright(s.len() - a)`, `s(start, b)` with
a clamped `start` is `s.sleft(b)`), `get(a, b)` with its `Maybe` handled when the range can
go out of range (`char_at(i)` is `s.get(i, i + 1).realise("")`), and the slice `s[a..b]`
only when the range is always valid.

## Update (2026-12-06): `s[i]` is a `char`, and `s.get(i)`

`s[i]` answers the `char` at character index `i`, not a view (BREAKING). The SLIR is one
`CharRange` of `i..i+1` (the two byte offsets and the check, RE2020 as before), then one
`CharDecode` of the two offsets, which answers the code point as an `i32`. The one decode
is `emit_char_decode` in `backend/string_chars.py`. With the ASCII bit it is the one byte,
zero-extended. Else the count of bytes is the difference of the two offsets, and the decode
reads no byte at or past the end offset. The cost does not change: O(1) with the ASCII bit,
one scan without it.

A `char` is a plain value, so `s[i]` is no borrow: a function can return it, the owner can
change while a `let` holds it, and a `let` of an index of a temporary string is legal. An
index in a `dont_panic` body drops only the check; it still decodes.

`s.get(i)` is the twin of `s[i]` that never traps: `Some` of the `char`, or `None` when `i`
is negative or at or past the count. It is an inline row of the string method table
(`INLINE_SPECS`), and the index is an index position. SLIR lowers it to the same
`CharRange` and `CharDecode`: the check picks the path, and no path traps.

The update of 2026-12-05 below is the view form that this update replaces.

## Update (2026-12-05): `s[i]` reads a character

Ruling Q4b changes the first primitive (BREAKING). `s[i]` is a borrowed one-character
`string` view, `{data + a, b - a, owned = 0, ascii}`, where `a` and `b` are the byte offsets
of the characters `i` and `i + 1`. It is the string slice `s[i..i+1]` (docs/design/slices.md,
S6), and its bounds check compares `i` with the count of characters (RE2020). The byte
`data[i]` is `s.as_bytes()[i]`, which checks against `size`.

## Update (2026-11-27): `s.as_bytes()` gives a borrowed read-only `u8[]` view

`s.as_bytes()` returns a borrowed, read-only `u8[]` descriptor `{size, size, data}` over
the string's own buffer with no copy (#1359). It is an inline primitive of `STRING_FAMILY`
(no import needed, no emitted function, no allocation).

The view follows the borrow rules of an array slice (`docs/design/slices.md` rules S4, S5,
S8):
- It is read-only: a write through a binding, an inline write (`s.as_bytes().push(...)`,
  `s.as_bytes()[0] := ...`), or a `poke` argument is refused ([`CE2426`](../error-catalog.md#ce2426)).
- It does not escape through `nom`, an owned `return`, a struct field, a container insert,
  or a capture ([`CE2411`](../error-catalog.md#ce2411)). A `peek u8[]` return may return it from a source string.
- A `let` binding freezes the source string ([`CE2412`](../error-catalog.md#ce2412)) and lowers to a `VIEW` local with no drop.
- On a temporary string, `as_bytes()` lives for one statement (`fd_write(fd, make().as_bytes())`
  is legal) and is refused in a `let` ([`CE2437`](../error-catalog.md#ce2437)). A string literal is static storage, so
  `let u8[] b = "Mostly Harmless".as_bytes()` is legal.
- Passing `s.as_bytes()` beside `poke s` in one call is refused ([`CE2407`](../error-catalog.md#ce2407)).
- Slicing the view (`s.as_bytes()[a..b]`) views the same string buffer with no copy.

## Update (2026-12-06): the trim, strip and side-slice methods answer views

`trim`, `tleft`, `tright`, `strip_prefix`, `strip_suffix`, `sleft` and `sright` answer a
view of the receiver: `{data + off, size, flags}` with the owned bit clear and the ASCII
bit of the receiver. The first five make it with `string_view` (`backend/string_layout.py`).
`sleft` answers the view of `get(0, n)`, and `sright` a slice. They make no
copy and call no `malloc`. A miss of `strip_prefix` / `strip_suffix` answers a view of all
of the receiver (ruling R4). `sleft(n)` / `sright(n)` clamp `n` to `0..len()` (ruling R3).
The first five are rows of `VIEW_ANSWERS` (`semantics/method_effects.py`), so the rules
of the views of `split_once` below apply to them. `sleft` and `sright` are Sushi methods with
a `peek string` return, as the six trims below are.

The six trims of `<collections/strings>` (`trim_matches`, `trim_start_matches`,
`trim_end_matches`, `trim_chars`, `trim_start_chars`, `trim_end_chars`) are Sushi methods
that answer `peek string`: each returns a byte view of `self` (a borrowed
return, [borrow-model.md](borrow-model.md) section 10h). The source set of each holds
`self` and the text argument, so a call freezes both while the answer lives. A trim counts
bytes and ends at a character boundary, so the view needs no scan of the characters. When
`set` or the receiver is ASCII, `trim_*_chars` compares the bytes of the receiver with the
bytes of `set`: a byte of 0x80 or more is never equal to an ASCII byte. Else
`trim_start_chars` reads the receiver with `chars()` and compares each `char` with each
`char` of `set`. `trim_end_chars` reads from the end: it finds the first byte of each
character and searches `set` for the bytes of that character. That search cannot match
part of a character of `set`, because the first byte of a character gives its byte count.
So the end trim reads only the characters that it removes, and one more.

## Update (2026-12-06): `split_once` and `rsplit_once` answer views

`s.split_once(sep)` and `s.rsplit_once(sep)` answer `Maybe@((string, string))`, and each
part is a view of `s`: `{data, at, flags}` and `{data + at + size(sep), size(s) - at -
size(sep), flags}`, with the owned bit clear and the ASCII bit of `s`. They make no copy and
call no `malloc`. The two methods are rows of `VIEW_ANSWERS`
(`semantics/method_effects.py`), so the borrow pass reads the receiver as the owner of the
answer. The rules are the rules of a container get-out
([borrow-model.md](borrow-model.md) section 10i):

- A part bound by `match`, by a destructure of `??` or by a `let` does not escape
  ([`CE2411`](../error-catalog.md#ce2411)), and it freezes the receiver while it lives
  ([`CE2412`](../error-catalog.md#ce2412)).
- A `let` of a part of a temporary string (`make().split_once(":")`, also under
  `.or_err(nom e)??`) is [`CE2437`](../error-catalog.md#ce2437). A `match` of it is legal:
  the temporary lives for the whole statement.
- `.realise(default)` answers an owned copy, so
  `let (k, v) = s.split_once("=").realise(("", ""))` gives two owned strings.
- `.clone()` of a part is a string that owns a copy of the bytes.

## Update (2026-12-05): `s[a..b]` gives a borrowed `string` view

A slice of a string is a `string` that borrows the bytes of its source (ruling Q4a; rule S6
of [the slice design](slices.md)). The bounds are character indexes. The value is
`{data + a', b' - a', flags}`, where `a'` and `b'` are the byte offsets of the characters
`a` and `b` (`emit_byte_offset`). The owned bit of the view is clear, so RAII never frees
the bytes through it, and a stray drop of a view is safe. The ASCII bit is kept: a part of
an ASCII string is ASCII.

The view has no new type and no new layout. Its rules are the rules of a `T[]` slice:

- The check `0 <= a <= b <= count` is against the count of characters (`emit_char_count`),
  and a failed check is [`RE2028`](../error-catalog.md#re2028) with character numbers. A
  slice cuts at a character boundary, so it needs no boundary trap.
- It is read-only ([`CE2426`](../error-catalog.md#ce2426)), it does not escape
  ([`CE2411`](../error-catalog.md#ce2411)), and a `let` of it freezes its source
  ([`CE2412`](../error-catalog.md#ce2412)). A `peek string` return may return a view of a
  source.
- A `let` of a view of a temporary string is [`CE2437`](../error-catalog.md#ce2437). A
  string literal is static storage, so `let string w = "Mostly Harmless"[0..6]` is legal.
- A `let` of a view lowers to a VIEW local, which owns nothing and has no drop.
- `.clone()` of a view is a string that owns a copy of the bytes.

## Update (2026-10-02): `s := s.concat(x)` appends in place

`concat` copies both operands into a new buffer of the exact size. A loop of
`s := s.concat(x)` therefore copied the whole string at every step, and was quadratic: 50k
appends to a 289 KB string copied about 7 GB, which took 240 ms.

The rebind frees the old value right after the copy. So the compiler recognizes the one
form where the receiver is the target, and calls the generated `string_append` instead.
SHIR-to-SLIR lowering makes this peephole:

- When the old value's `owned` bit is 1, the buffer goes to `realloc` and `x` is copied
  to its end. This is the same rule that the destructor uses, so the buffer that the
  general path would free is the buffer that grows. When `x` points into the old buffer,
  it is read at its new address.
- When the bit is 0 (a literal, or the copy that a borrowed parameter holds), the bytes
  are copied, as `concat` does. The result owns its buffer, so the next append grows it.

The target is a local, a unit variable or a `poke` reference. A local that a move may
have emptied (a static move or a drop flag) takes the general path. The representation
does not change: there is no capacity field, so the growth relies on `realloc`, which
extends a large block in place on macOS and on glibc. Other forms (`s := "{s}{x}"`, a
chain of two `concat` calls) still copy; a `string[]` and one `join` is the linear
spelling for them.
