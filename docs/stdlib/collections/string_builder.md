# StringBuilder

[← Back to Standard Library](../../standard-library.md)

## Import

```sushi
use <collections/string_builder>
```

The import brings one name, the type `StringBuilder`. The module imports no I/O module.
`use <collections/strings>` gives the same type, because `<collections/strings>`
re-exports this module with `public use`.

## The type

A `StringBuilder` collects many pieces of text and makes one string at the end. Each
`push` copies its piece one time, into one byte buffer. The builder takes only text (a
`string` or a `char`), so its bytes are always valid UTF-8, and it records if every byte is
ASCII. Thus `finish` gives the string with the buffer itself: the end copies no byte, scans
no byte, and cannot fail.

```sushi
public opaque struct StringBuilder:
    u8[] bytes
    bool is_ascii
```

The struct is `opaque`: outside this module a program cannot construct it with its fields,
and cannot read, write or destructure a field
([CE3025](../../error-catalog.md#ce3025)). Use `StringBuilder.new()` and the methods.
`==`, `hash`, `clone` and the drop still work.

| Method | Signature | What it does |
|---|---|---|
| `new` | `extend StringBuilder static new() StringBuilder` | Makes an empty builder. |
| `default` | `static fn default() StringBuilder` | Makes an empty builder, the same as `new`. It is the perk `Default`: it needs `use <default>`. |
| `with_capacity` | `extend StringBuilder static with_capacity(i64 capacity) StringBuilder` | Makes an empty builder with room for `capacity` bytes. The pushes that fit in this room do not grow the buffer. A count of zero or less gives the same builder as `new`. |
| `push` | `extend StringBuilder push(poke self, string s) ~` | Appends the bytes of `s`. The string is a borrow: it stays yours. |
| `push_char` | `extend StringBuilder push_char(poke self, char c) ~` | Appends the UTF-8 bytes of `c`: 1 to 4 bytes. |
| `size` | `extend StringBuilder size() i64` | Gives the count of BYTES so far. |
| `is_empty` | `extend StringBuilder is_empty() bool` | Gives true when the builder holds no byte. An empty piece appends no byte. |
| `finish` | `extend StringBuilder finish(nom self) string` | Gives the string and spends the builder. The string takes the buffer, with no copy and no scan. The string carries the ASCII bit when every piece carries it. |

`size()` counts bytes, and the `len()` of the result counts characters: `"é"` is 2 bytes
and 1 character. `finish` takes `nom self`, so a use of the builder after `finish` is
**[CE2435](../../error-catalog.md#ce2435)**. A helper that pushes takes the builder as
`poke StringBuilder`. A builder that you drop with no `finish` frees its buffer.

```sushi
use <collections/string_builder>

fn label(poke StringBuilder sb, string key, i32 value) ~:
    sb.push(key)
    sb.push("=")
    sb.push("{value}")
    sb.push_char(';')

fn main() i32:
    let StringBuilder sb = StringBuilder.new()
    label(poke sb, "answer", 42)
    label(poke sb, "towels", 1)
    println("{sb.size()} {sb.is_empty()}")
    let string text = sb.finish()
    println(text)
    return 0
```

Output:

```text
19 false
answer=42;towels=1;
```

When one local string grows in one loop, `s := s.concat(x)` is enough: the compiler appends
to the buffer of `s` in place (see [`.concat`](strings.md#concatstring-other---string)). Use a
`StringBuilder` when the pieces come from more than one function or from a struct
field, when you append single characters, or when the form is not exactly `s := s.concat(x)`.

## A `StringBuilder` is a `Writer`

`<io/contracts>` declares `extend StringBuilder with Writer:`, so a generic over
[`Writer`](../io/contracts.md) can write into a builder. This module does not import an I/O
module; a program that uses the builder as a `Writer` imports `<io/contracts>` (or a module
that re-exports it, such as `<io/fs>`).

- `write(s)` appends the text, as `push` does. It always gives `Ok`.
- `writeln(s)` appends the text and a newline. It always gives `Ok`.
- `write_bytes(data)` checks that the bytes are UTF-8, and then appends them. Bytes that are
  not UTF-8 give `IoError.InvalidUtf8` with the byte offset of the first bad byte, and the
  builder does not change. A character that is cut between two calls is refused. The bytes
  are copied two times: one time to check them and one time into the builder.
- `flush()` does nothing, and gives `Ok`.

```sushi
use <collections/string_builder>
use <io/contracts>

fn emit@(W: Writer)(poke W dst) ~ | IoError:
    dst.writeln("Mostly Harmless")??
    dst.write("42")??
    return Result.Ok(~)

fn main() i32:
    let StringBuilder sb = StringBuilder.new()
    if (emit(poke sb).is_err()):
        return 1
    println(sb.finish())
    return 0
```

Output:

```text
Mostly Harmless
42
```
