# TOML

[← Back to Standard Library](../../standard-library.md)

A TOML 1.1.0 decoder, written in Sushi: `decode`, `decode_bytes`, the value types
`TomlValue`, `TomlTable` and `TomlDateTime`, and the table readers. The module has no
encoder yet.

## Import

```sushi
use <encoding/toml>

fn main() i32:
    return 0
```

## Overview

`encoding/toml` is a **Sushi-source** standard-library module: it ships as bundled `.sushi`
source and is merged as a compilation unit when you import it. It imports no I/O module:
the caller reads the file, and gives the text or the bytes to `decode` or `decode_bytes`.

`decode` reads one whole document and gives the root table. A decode error is a value: the
functions write the `TomlError` channel, so a call gives `Result@(TomlTable, TomlError)`.
The error carries the line and the column of the fault. Both count from 1, and the column
counts characters, not bytes.

The readers, `text()`, `position()` and `Display` are **bare**: a call gives the value
itself. A missing key is `Maybe.None`, not an error.

The decoder reads TOML 1.1.0, which is a superset of TOML 1.0.0. The 1.1.0 changes are:

- An inline table can have newlines, comments and a trailing comma.
- A basic string has two more escapes: `\xHH` (a code point up to 0xFF) and `\e` (0x1B).
- The seconds of a time are optional: `14:15` is `14:15:00`. With no seconds there is no
  fraction.

The decoder passes every TOML 1.1.0 case of the `toml-test` suite (v2.2.0).

## Types

All are `public`. The decoder's own cursor and table states are not.

```
public struct TomlDate:
    i32 year         # 0 to 9999
    i32 month        # 1 to 12
    i32 day          # 1 to the days of the month

public struct TomlTime:
    i32 hour         # 0 to 23
    i32 minute       # 0 to 59
    i32 second       # 0 to 59
    i32 nanosecond   # 0 to 999999999

public enum TomlDateTime:
    Offset(TomlDate, TomlTime, i32)   # the offset in minutes: 1979-05-27T07:32:00-08:00
    Local(TomlDate, TomlTime)         # 1979-05-27T07:32:00
    LocalDate(TomlDate)               # 1979-05-27
    LocalTime(TomlTime)               # 07:32:00.999

public struct TomlTable:
    (string, TomlValue)[] entries     # the pairs, in the file order

public enum TomlValue:
    Str(string)
    Int(i64)
    Float(f64)
    Bool(bool)
    DateTime(TomlDateTime)
    Arr(TomlValue[])
    Table(TomlTable)
```

A table is one array of (key, value) pairs, not a hash table: the file order stays
visible, and a lookup is a walk of the pairs. The keys of one table are different from each
other.

- An array of tables (`[[bin]]`) is an `Arr` of `Table` values.
- An inline table is a `Table`, as a header table is.
- A fraction of a second keeps nine digits; more digits drop.
- A leap second (`:60`) is refused, as `<time/date>` refuses it.

`TomlValue`, `TomlTable` and `TomlDateTime` compare with `==`. `TomlValue` and `TomlTable`
implement `Display`: the text is the inline TOML form, on one line. They implement the perk
`Default` of [`<default>`](../core/default.md): the default of each is an empty table.

```sushi
use <encoding/toml>

fn main() i32:
    let TomlTable t = TomlTable.new()
    t.set("name", nom TomlValue.Str("Mostly Harmless"))
    t.set("towels", nom TomlValue.Int(1))
    println(t)                   # { name = "Mostly Harmless", towels = 1 }
    return 0
```

## Errors

```
public error TomlError:
    UnexpectedChar(i64, i64)     # line, column
    UnexpectedEof(i64, i64)
    ControlChar(i64, i64)        # a control character in a string or a comment, a lone CR
    BadString(i64, i64)          # a string with no end, a multi-line key
    BadEscape(i64, i64)          # an unknown escape, a surrogate, a code point above 0x10FFFF
    BadNumber(i64, i64)          # grammar, a leading zero, `_` out of place, out of i64
    BadDateTime(i64, i64)        # grammar, or a field out of its range
    DuplicateKey(i64, i64)
    TableRedefined(i64, i64)     # a header or a dotted key on a table defined in another way
    TooDeep(i64, i64)            # more than 128 levels
    BadUtf8(i64)                 # decode_bytes: the byte offset
    EncodeDuplicateKey(string)   # for the encoder
    EncodeBadDateTime            # for the encoder
```

`e.text()` gives one stable line for each variant, with no payload, so a caller can compare
it. `"{e}"` gives the same text. `e.position()` gives the line and the column of a decode
error as `Maybe@((i64, i64))`, and `Maybe.None` for `BadUtf8` and the encode errors.

```sushi
use <encoding/toml>

fn main() i32:
    match decode("name = \"towel\"\nname = \"fish\"\n"):
        Result.Ok(_) -> println("decoded")
        Result.Err(e) ->
            match e.position():
                Maybe.Some((line, col)) -> println("nori.toml:{line}:{col}: {e}")
                Maybe.None() -> println("nori.toml: {e}")
    return 0
```

Output:

```text
nori.toml:2:1: duplicate key
```

## Functions

### `decode(string text) -> TomlTable | TomlError`

Decode one whole document. A byte order mark at the start is skipped.

```sushi
use <encoding/toml>

fn main() i32:
    let string text = "[package]\nname = \"guide\"\nversion = \"0.42.0\"\n\n[[bin]]\nname = \"towel\"\n"
    match decode(text):
        Result.Ok(doc) -> println(doc)
        Result.Err(e) -> println("error: {e}")
    return 0
```

Output:

```text
{ package = { name = "guide", version = "0.42.0" }, bin = [{ name = "towel" }] }
```

### `decode_bytes(u8[] bytes) -> TomlTable | TomlError`

Check the bytes as UTF-8, then decode them as `decode` does. Bytes that are not UTF-8 give
`TomlError.BadUtf8` with the byte offset of the first bad sequence. Use it on the bytes of a
file.

```sushi
use <encoding/toml>

fn main() i32:
    let u8[] good = from([a'x', a' ', a'=', a' ', a'4', a'2'])
    let u8[] bad = from([a'x', a'=', a'"', 0xff, a'"'])
    println(decode_bytes(good).realise(TomlTable.new()))    # { x = 42 }
    match decode_bytes(bad):
        Result.Ok(_) -> println("decoded")
        Result.Err(TomlError.BadUtf8(offset)) -> println("not UTF-8 at byte {offset}")
        Result.Err(e) -> println("error: {e}")
    return 0
```

## Table readers

| Method | What it does |
|---|---|
| `TomlTable.new()` | An empty table. |
| `len()`, `is_empty()` | The count of pairs. |
| `keys()` | A copy of the keys, in order. |
| `index_of(key)` | The position of a key, as `Maybe@(i64)`. Borrow the value with `t.entries[i].1`. |
| `get(key)` | A copy of the value, as `Maybe@(TomlValue)`. |
| `get_str`, `get_int`, `get_float`, `get_bool` | The scalar under a key, or `Maybe.None` when the key is absent or the value is of another kind. An `Int` is not a float. |
| `get_arr`, `get_table`, `get_datetime` | A copy of the array, the table or the date and time. |
| `at(path)` | A copy of the value at a path of keys (`["package", "version"]`). Each key before the last must name a table; an empty path gives `Maybe.None`. |
| `set(key, nom v)` | Puts a value under a key. A key that the table has keeps its position. |
| `remove(key)` | Removes a key and gives its value. The other pairs keep their order. |

```sushi
use <encoding/toml>

fn main() i32:
    let string text = "[package]\nname = \"guide\"\nedition = 2026\nauthors = [\"Arthur\", \"Ford\"]\n"
    let TomlTable doc = decode(text).realise(TomlTable.new())
    let TomlTable pkg = doc.get_table("package").realise(TomlTable.new())
    println(pkg.get_str("name").realise("?"))           # guide
    println(pkg.get_int("edition").realise(0))          # 2026
    println(pkg.get_arr("authors").realise(from([])).len())    # 2
    match doc.at(from(["package", "name"])):
        Maybe.Some(v) -> println(v)                      # "guide"
        Maybe.None() -> println("no name")
    println(",".join(pkg.keys()))                        # name,edition,authors
    return 0
```

## Limits

- Arrays, inline tables and tables nest 128 levels at most. A deeper document gives
  `TooDeep`, also for hostile input: the decoder never overflows the stack.
- An integer is an `i64`. A value out of its range gives `BadNumber`.
- The decoder never traps on bad input; the only accepted trap is out of memory.
