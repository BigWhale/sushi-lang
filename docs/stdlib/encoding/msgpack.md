# MessagePack

[← Back to Standard Library](../../standard-library.md)

A MessagePack decoder and encoder, written in Sushi: `decode`, `decode_prefix`,
`decode_with_depth`, `encode`, `encode_into`, the map readers (`map_index`, `map_get`,
`map_get_str`, `map_get_bool`, `map_get_int`, `map_get_uint`, `map_get_float`,
`map_get_bin`), and the method `MsgValue.text()`.

## Import

```sushi
use <encoding/msgpack>

fn main() i32:
    return 0
```

## Overview

`encoding/msgpack` is a **Sushi-source** standard-library module: it ships as bundled
`.sushi` source and is merged as a compilation unit when you import it. It is the first
source module with concrete (non-generic) public functions.

`decode` reads one whole buffer as exactly one MessagePack value and returns a
`MsgValue` tree. `encode` writes a tree back as bytes. Errors are values, not exits:
`decode` and `encode` write the `MpError` channel, so a call gives
`Result@(MsgValue, MpError)` or `Result@(u8[], MpError)`. The encoder never stops the
program on a tree that a program can build.

The map readers and `text()` are **bare**: they have no error channel, and a call gives the
value itself. A missing key is `Maybe.None`, not an error. Do not write `??` on a call of
one of them. A bare function is the exception in Sushi; these functions are bare because
each one is total over its input and will stay so. [The error
channel](../../design/error-channel.md) gives the rule.

## Types

Both are `public`: a consumer names them, so they are API. The module's own `MpCursor` is
not, which is what keeps it changeable.

```
public enum MsgValue:
    Nil()
    Bool(bool)
    Int(i64)                       # every signed int, and every uint that fits i64
    UInt(u64)                      # only uint64 values above the i64 maximum
    Float(f64)                     # float32 widens to f64
    Str(string)
    Bin(u8[])
    Arr(MsgValue[])
    Map((MsgValue, MsgValue)[])    # (key, value) pairs, wire order kept
    Ext(i8, u8[])                  # an application extension: the type and the payload
    Timestamp(i64, u32)            # extension type -1: seconds since 1970-01-01T00:00:00Z, nanoseconds

public error MpError:
    Truncated(i64)      # offset of the read that could not complete
    Unsupported(u8)     # the never-used 0xc1 tag
    BadUtf8(i64)        # offset just past the offending str payload
    Trailing(i64)       # bytes remain after the root value
    BadTimestamp(i64)   # decode: offset of the timestamp payload; encode: the nanoseconds
    TooLarge(i64)       # encode: a length or a count above 0xffffffff
    TooDeep(i64)        # decode: offset of the container past the depth limit

public const i64 MAX_DEPTH = 128
```

`e.text()` gives one stable line for an `MpError`, with no payload, so a caller can
compare it.

`MpError` implements `Display`: `"{e}"` and `println(e)` give the same text as `e.text()`.

A map is one array of `(key, value)` pairs, not a hash table: MessagePack keys are not
limited to strings, and the wire order stays visible and deterministic. A `foreach`
destructures each pair:

```sushi
use <encoding/msgpack>

fn main() i32:
    let u8[] buf = from([0x82, 0xa1, 0x61, 0x01, 0xa1, 0x62, 0x02])
    match decode(buf):
        Result.Ok(MsgValue.Map(pairs)) ->
            foreach((k, v) in pairs.iter()):
                println("{k.text()} -> {v.text()}")    # "a" -> 1, then "b" -> 2
        Result.Ok(_) -> println("not a map")
        Result.Err(_) -> println("decode error")
    return 0
```

`MsgValue` implements the perk `Default` of [`<default>`](../core/default.md):
`MsgValue.default()` gives `MsgValue.Nil()`.

## Functions

### `decode(u8[] buf) -> MsgValue | MpError`

Decode the whole buffer as one value. Trailing bytes after the root value give
`MpError.Trailing`.

```sushi
use <encoding/msgpack>

fn show_or_err(u8[] buf) string | StdError:
    match decode(buf):
        Result.Ok(v) ->
            return Result.Ok(v.text())
        Result.Err(_) ->
            return Result.Ok("decode error")

fn main() i32:
    let u8[] buf = from([0x82, 0xa1, 0x61, 0x01, 0xa1, 0x62, 0x91, 0x02])
    println(show_or_err(buf).realise("error"))    # {"a":1,"b":[2]}
    return 0
```

### `decode_with_depth(u8[] buf, i64 max_depth) -> MsgValue | MpError`

Decode as `decode` does, with a depth limit of the caller. `decode` and `decode_prefix`
use `MAX_DEPTH` (128). Each array and each map counts one level; a container past the
limit gives `MpError.TooDeep` with its offset. A limit of 0 allows a scalar only. The
decoder is recursive, so the limit is what keeps hostile input (`0x91 0x91 0x91 ...`)
from overflowing the stack.

```sushi
use <encoding/msgpack>

fn main() i32:
    let u8[] buf = from([0x91, 0x91, 0x90])
    match decode_with_depth(buf, 2):
        Result.Ok(v) -> println(v.text())
        Result.Err(e) -> println("decode error: {e}")    # decode error: nesting too deep
    return 0
```

### `decode_prefix(u8[] buf) -> (MsgValue, i64) | MpError`

Decode ONE value from the start of the buffer, and answer it with the count of bytes it
used. Bytes after the value are not an error, so a caller can read several values from one
buffer, one after the other. An empty or a truncated buffer fails as `decode` fails.

```sushi
use <encoding/msgpack>

fn main() i32:
    let u8[] buf = from([0x01, 0xa2, 0x68, 0x69])
    match decode_prefix(buf):
        Result.Ok((v, used)) -> println("{v.text()} took {used} bytes")    # 1 took 1 bytes
        Result.Err(_) -> println("decode error")
    return 0
```

### `encode(peek MsgValue v) -> u8[] | MpError`

Encode a tree. Each value goes in its smallest wire form:

| value | wire form |
|---|---|
| `Nil`, `Bool` | `c0`, `c2` / `c3` |
| `Int(n)`, `n >= 0`, and `UInt(u)` | positive fixint up to 127, then uint 8/16/32/64 |
| `Int(n)`, `n < 0` | negative fixint down to -32, then int 8/16/32/64 |
| `Float(x)` | float 64 (`cb`), always; never float 32 |
| `Str(s)` | fixstr up to 31 bytes, then str 8/16/32 |
| `Bin(b)` | bin 8/16/32 |
| `Arr(xs)`, `Map(ps)` | fixarray / fixmap up to 15, then array / map 16/32 |
| `Ext(k, b)` | fixext 1/2/4/8/16 when the payload has that length, else ext 8/16/32 |
| `Timestamp(s, ns)` | 32 bits when `ns` is 0 and `s` fits in `u32`, 64 bits when `s` fits in 34 bits, else 96 bits |

A `UInt` that fits in a small form uses it, as an `Int` does: `UInt(5)` is the one byte
`05`. A map keeps the order of its pairs, and duplicate keys stay. The bytes of each form
are the same as the bytes of Python `msgpack` (`packb(v, use_bin_type=True)`).

Errors: a length or a count above `0xffffffff` gives `MpError.TooLarge`, and a timestamp
with more than 999999999 nanoseconds gives `MpError.BadTimestamp`. The encoder has no
depth limit: the tree is already in memory.

```sushi
use <encoding/msgpack>

fn main() i32:
    let MsgValue v = MsgValue.Arr(from([MsgValue.Int(1), MsgValue.Str("a")]))
    match encode(peek v):
        Result.Ok(bytes) -> println(bytes.len())    # 4: 92 01 a1 61
        Result.Err(e) -> println("encode error: {e}")
    return 0
```

### `encode_into(peek MsgValue v, poke u8[] out) -> ~ | MpError`

Encode a tree at the end of a buffer. Values that go into one buffer one after the other
make a stream that `decode_prefix` reads back. On an error the buffer gets back its length
from before the call, so no part of the failed value stays in it.

```sushi
use <encoding/msgpack>

fn main() i32:
    let u8[] out = from([])
    let MsgValue one = MsgValue.Int(1)
    let MsgValue bad = MsgValue.Timestamp(0, 1000000000)
    let bool written = encode_into(peek one, poke out).is_ok()
    println("{written} {out.len()}")    # true 1
    match encode_into(peek bad, poke out):
        Result.Ok(_) -> println("written")
        Result.Err(e) -> println("{e}, {out.len()} byte(s)")    # bad timestamp, 1 byte(s)
    return 0
```

### `map_get(MsgValue m, string key) -> Maybe@(MsgValue)`

Scan a `Map` in wire order for a string key. The found value comes back as a clone, so
the tree stays intact. To read a string or a bool, use a typed leaf reader; to walk a
subtree, borrow it through `map_index`. A missing key, a non-string key match, or a non-map argument gives
`Maybe.None`.

```sushi
use <encoding/msgpack>

fn lookup(MsgValue m, string key) string | StdError:
    let Maybe@(MsgValue) found = map_get(m, key)
    match found:
        Maybe.Some(v) ->
            return Result.Ok(v.text())
        Maybe.None() ->
            return Result.Ok("missing")

fn main() i32:
    let u8[] buf = from([0x81, 0xa1, 0x6b, 0x2a])
    match decode(buf):
        Result.Ok(m) ->
            println(lookup(m, "k").realise("error"))    # 42
        Result.Err(_) ->
            println("decode error")
    return 0
```

### `map_index(MsgValue m, string key) -> Maybe@(i64)`

The position of a string key in a `Map`, in wire order; the first key that matches wins.
A missing key, or a non-map argument, gives `Maybe.None`. Nothing is copied: use the
position to borrow the value in place, inside a `MsgValue.Map(pairs)` arm: `pairs[i].1`
is the value.

```sushi
use <encoding/msgpack>

fn count_items(MsgValue m, string key) i32 | StdError:
    match m:
        MsgValue.Map(pairs) ->
            match map_index(m, key):
                Maybe.Some(i) ->
                    match pairs[i].1:
                        MsgValue.Arr(items) -> return Result.Ok(items.len() as i32)
                        _ -> return Result.Ok(0)
                Maybe.None() -> return Result.Ok(0)
        _ ->
            return Result.Ok(0)

fn main() i32:
    let u8[] buf = from([0x81, 0xa1, 0x61, 0x92, 0x01, 0x02])
    match decode(buf):
        Result.Ok(m) ->
            println(count_items(m, "a").realise(0 - 1))    # 2
        Result.Err(_) ->
            println("decode error")
    return 0
```

### `map_get_str(MsgValue m, string key) -> Maybe@(string)`

### `map_get_bool(MsgValue m, string key) -> Maybe@(bool)`

The typed leaf readers. Each one copies only the leaf, never the map. A missing key, a
value of a different kind, or a non-map argument gives `Maybe.None`.

```sushi
use <encoding/msgpack>

fn describe(MsgValue m) string | StdError:
    let string name = map_get_str(m, "name").realise("")
    let bool on = map_get_bool(m, "on").realise(false)
    return Result.Ok("{name} {on}")

fn main() i32:
    let u8[] buf = from([0x82, 0xa4, 0x6e, 0x61, 0x6d, 0x65, 0xa2, 0x6f, 0x6b,
                         0xa2, 0x6f, 0x6e, 0xc3])
    match decode(buf):
        Result.Ok(m) ->
            println(describe(m).realise("error"))    # ok true
        Result.Err(_) ->
            println("decode error")
    return 0
```

### `map_get_int(MsgValue m, string key) -> Maybe@(i64)`

### `map_get_uint(MsgValue m, string key) -> Maybe@(u64)`

### `map_get_float(MsgValue m, string key) -> Maybe@(f64)`

### `map_get_bin(MsgValue m, string key) -> Maybe@(u8[])`

The numeric and binary leaf readers. `map_get_int` gives an `Int`, and a `UInt` that fits
in `i64`. `map_get_uint` gives a `UInt`, and an `Int` of 0 or more. `map_get_float` gives
a `Float` only: an integer is not a float. `map_get_bin` gives a copy of a `Bin` payload.

```sushi
use <encoding/msgpack>

fn main() i32:
    let u8[] buf = from([0x82, 0xa1, 0x6e, 0x05, 0xa1, 0x62, 0xc4, 0x02, 0x01, 0x02])
    match decode(buf):
        Result.Ok(m) ->
            println(map_get_uint(m, "n").realise(0))           # 5
            println(map_get_bin(m, "b").realise(from([])).len())    # 2
        Result.Err(_) ->
            println("decode error")
    return 0
```

### `v.text() -> string` (on `MsgValue`)

Render a value on one line, deterministically:

| value | rendering |
|---|---|
| `Nil` | `nil` |
| `Bool` | `true` / `false` |
| `Int(42)` | `42` |
| `UInt(v)` | `18446744073709551615u` (`u` suffix) |
| `Float(x)` | `f64(4614253070214989087)` — the raw IEEE-754 bits of the f64 |
| `Str("s")` | `"s"` — quoted; `"`, `\` and control characters escaped |
| `Bin` | `bin(1,2,3)` |
| `Ext(5, b)` | `ext(5,bin(1,2))` |
| `Timestamp(s, ns)` | `ts(1700000000,500)` |
| `Arr` | `[1,[2],nil]` |
| `Map` | `{"k":42,"other":[1]}` |

Floats render through `.to_bits()` so the output never depends on float formatting. A
string escapes a double quote (`\"`), a backslash (`\\`), a newline (`\n`), a tab
(`\t`), a carriage return (`\r`) and each other control character (`\u00XX`). Text that
is not ASCII stays as it is.
`text()` writes all the text into one buffer, so its cost is linear in the length of the text.

`MsgValue` implements `Display`: `"{v}"` and `println(v)` give the same text as `v.text()`.

## Error handling

```sushi
use <encoding/msgpack>

fn classify(u8[] buf) string | StdError:
    match decode(buf):
        Result.Ok(v) ->
            return Result.Ok(v.text())
        Result.Err(e) ->
            match e:
                MpError.Truncated(off) ->
                    return Result.Ok("input ended in the value at byte {off}")
                MpError.Unsupported(t) ->
                    return Result.Ok("unsupported tag {t}")
                MpError.BadUtf8(off) ->
                    return Result.Ok("invalid UTF-8 before byte {off}")
                MpError.Trailing(p) ->
                    return Result.Ok("trailing bytes after offset {p}")
                MpError.BadTimestamp(off) ->
                    return Result.Ok("bad timestamp at byte {off}")
                MpError.TooLarge(n) ->
                    return Result.Ok("length {n} is too large")
                MpError.TooDeep(off) ->
                    return Result.Ok("nesting too deep at byte {off}")

fn main() i32:
    let u8[] truncated = from([0xa5, 0x68])
    println(classify(truncated).realise("error"))    # input ended in the value at byte 1
    return 0
```

## Limitations

- `decode_prefix` reads one value from the start of a buffer; there is no entry point that
  reads from a handle or writes to one.
- The encoder writes a float as float 64 only.
- `Timestamp` has no conversion to the `DateTime` of `<time/date>`.
- The decoder compares each length prefix with the bytes that are left in the buffer when
  it reads the prefix. Thus a length that the input cannot supply, a hostile `0xffffffff`
  included, is `Truncated` at the header and not part way through the payload.

## See also

- [Files](../io/files.md) — `read_bytes(max)`, one read of at most `max` bytes; call it in a loop to read a whole MessagePack file
- [Arrays](../collections/arrays.md) — the `u8[]` input type
