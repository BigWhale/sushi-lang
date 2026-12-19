# JSON

[← Back to Standard Library](../../standard-library.md)

A JSON decoder and encoder (RFC 8259), written in Sushi: `decode`, `decode_bytes`, `encode`,
`encode_pretty`, the value types `JsonValue` and `JsonObject`, and the perks `ToJson` and
`FromJson`, which convert a type to JSON and back.

## Import

```sushi
use <encoding/json>

fn main() i32:
    return 0
```

## Overview

`encoding/json` is a **Sushi-source** standard-library module: it ships as bundled `.sushi`
source and is merged as a compilation unit when you import it. It imports no I/O module:
the caller reads the file or the socket, and gives the text or the bytes to `decode` or
`decode_bytes`. `encode` gives the text, and the caller writes it.

Errors are values: `decode`, `encode` and `from_json` write the `JsonError` channel. A
decode error carries the line and the column of the fault, and an error of `from_json`
carries the path of the value (`users[3].name`).

The decoder is strict. It refuses a comment, a trailing comma, a byte order mark, a bare
key, a single quote, and data after the value. It gives the expected result for each case of
the `JSONTestSuite` parsing tests.

## Types

```
public enum JsonValue:
    Null
    Bool(bool)
    Int(i64)                          # no fraction, no exponent, in the i64 range
    UInt(u64)                         # above the i64 range, in the u64 range
    Float(f64)                        # each other number
    Str(string)
    Arr(JsonValue[])
    Obj(JsonObject)

public struct JsonObject:
    (string, JsonValue)[] entries     # the pairs, in the text order
```

An object is one array of (key, value) pairs, not a hash table: the text order stays
visible, and a lookup is a walk of the pairs. To do many lookups in a large object, convert
it to a `HashMap` with `from_value@(HashMap@(string, JsonValue))(v)`.

The two types compare with `==`. The order of the keys is a part of the comparison, and a
float compares by the total rule (`-0.0` is equal to `0.0`). They implement `Display`, which
gives the compact text, and the perk `Default` of [`<default>`](../core/default.md): the
default of `JsonValue` is `Null`, and the default of `JsonObject` is the empty object.

`Display` cannot fail, so it writes `NaN`, `Infinity` or `-Infinity` for a float that is not
finite. That text is not JSON. To get an error, use `encode`.

```sushi
use <encoding/json>

fn main() i32:
    let JsonObject o = JsonObject.new()
    o.set("name", nom JsonValue.Str("Mostly Harmless"))
    o.set("towels", nom JsonValue.Int(1))
    println(o)                   # {"name":"Mostly Harmless","towels":1}
    return 0
```

## Errors

```
public error JsonError:
    UnexpectedChar(i64, i64)     # line, column: not in the grammar, or after the value
    UnexpectedEof(i64, i64)      # the input ended inside the value, or it is empty
    ControlChar(i64, i64)        # a raw character below U+0020 in a string
    BadEscape(i64, i64)          # an unknown escape, bad hex digits, a lone surrogate
    BadNumber(i64, i64)          # bad grammar, or out of the f64 range
    TooDeep(i64, i64)            # more than 128 levels
    BadUtf8(i64)                 # decode_bytes: the byte offset
    NotFinite                    # encode: a NaN or an infinity
    Mismatch(string, string)     # from_json: the path, and the kind that the type expects
    OutOfRange(string, string)   # from_json: the path, and the name of the type
    MissingField(string)         # field: the path
```

- `e.text()` gives one stable line for each variant, with no payload, so a caller can compare
  it. `"{e}"` gives the same text.
- `e.position()` gives the line and the column as `Maybe@((i64, i64))`, for the first six
  variants. The two count from 1, and the column counts characters. A line ends at a line
  feed. The place of `BadEscape` is the backslash, and the place of `BadNumber` is the start
  of the number.
- `e.path()` gives the path as `Maybe@(string)`, for the last three variants.

When the input is the start of a valid text, the error is always `UnexpectedEof`, also
inside a number, a word or an escape.

```sushi
use <encoding/json>

fn main() i32:
    match decode("\{\n  \"answer\": 042\n\}"):
        Result.Ok(_) -> println("decoded")
        Result.Err(e) ->
            match e.position():
                Maybe.Some((line, col)) -> println("guide.json:{line}:{col}: {e}")
                Maybe.None() -> println("guide.json: {e}")
    return 0
```

Output:

```text
guide.json:2:13: bad number
```

## Functions

### `decode(string text) -> JsonValue | JsonError`

Decode one whole text.

- A number with no fraction and no exponent is an `Int` when it fits `i64`, else a `UInt` when
  it fits `u64`, else a `Float`, the nearest `f64`. Thus an integer above the `u64` range can
  lose digits. `-0` is a `Float`, because an `Int` cannot hold the sign.
- A number with a fraction or an exponent is a `Float`, also when its value is an integer
  (`1.0`, `1e2`). A number above the `f64` range (`1e400`) is `BadNumber`. A number too near
  zero (`1e-400`) is zero.
- When a key comes two times in one object, the last value wins, and the key keeps its first
  position.
- Two `\u` escapes that are a surrogate pair give one character. `\u0000` is legal.

```sushi
use <encoding/json>

fn main() i32:
    match decode("\{\"name\": \"towel\", \"sizes\": [1, 2.5, null]\}"):
        Result.Ok(v) -> println(v)
        Result.Err(e) -> println("error: {e}")
    return 0
```

Output:

```text
{"name":"towel","sizes":[1,2.5,null]}
```

### `decode_bytes(u8[] bytes) -> JsonValue | JsonError`

Check the bytes as UTF-8, then decode them as `decode` does. Bytes that are not UTF-8 give
`JsonError.BadUtf8` with the byte offset of the first bad sequence. Use it on the bytes of a
file or a socket.

```sushi
use <encoding/json>

fn main() i32:
    match decode_bytes(from([a'"', 0xff, a'"'])):
        Result.Ok(_) -> println("decoded")
        Result.Err(JsonError.BadUtf8(offset)) -> println("not UTF-8 at byte {offset}")
        Result.Err(e) -> println("error: {e}")
    return 0
```

### `encode(JsonValue v) -> string | JsonError`

Encode a value in the compact form, with no white space.

- A string gets an escape for `"`, `\` and each character below U+0020. All other characters
  go out as they are, in UTF-8.
- A float reads back as a `Float` with the same bits: the text is `f64.to_str_exact()`, with
  `.0` when it has no dot and no exponent (`1.0`, `-0.0`, `1e+20`).
- A NaN or an infinity gives `NotFinite`, because JSON has no text for them.
- `entries` is a public field, so a program can put a key two times in an object. `encode`
  writes the two pairs as they are, and most readers keep one of them. The object readers,
  `field` and a `HashMap` of `from_json` read the first pair.

### `encode_pretty(JsonValue v, i64 indent) -> string | JsonError`

Encode a value with each item on its own line, `indent` spaces for each level, and a space
after the colon. An empty array is `[]` and an empty object is `{}`. A negative `indent`
counts as 0. The text has no newline at the end.

```sushi
use <encoding/json>

fn main() i32:
    let JsonObject o = JsonObject.new()
    o.set("answer", nom JsonValue.Int(42))
    o.set("tags", nom JsonValue.Arr(from([JsonValue.Str("a"), JsonValue.Null])))
    let JsonValue v = JsonValue.Obj(o)
    println(encode(v).realise(""))
    println(encode_pretty(v, 2).realise(""))
    return 0
```

Output:

```text
{"answer":42,"tags":["a",null]}
{
  "answer": 42,
  "tags": [
    "a",
    null
  ]
}
```

## Object readers

| Method | What it does |
|---|---|
| `JsonObject.new()` | An empty object. |
| `len()`, `is_empty()` | The count of pairs. |
| `keys()` | A copy of the keys, in order. |
| `index_of(key)` | The position of a key, as `Maybe@(i64)`. Borrow the value with `o.entries[i].1`. |
| `get(key)` | A copy of the value, as `Maybe@(JsonValue)`. |
| `get_str`, `get_bool` | The scalar under a key, or `Maybe.None` when the key is absent or the value is of another kind. |
| `get_int`, `get_uint` | The integer under a key, from an `Int` or a `UInt`, when it fits `i64` or `u64`. |
| `get_float` | The number under a key as an `f64`, from each of the three number kinds. |
| `get_arr`, `get_obj` | A copy of the array or the object. |
| `at(path)` | A copy of the value at a path of keys (`["package", "version"]`). Each key before the last must name an object; an empty path gives `Maybe.None`. |
| `set(key, nom v)` | Puts a value under a key. A key that the object has keeps its position. |
| `remove(key)` | Removes a key and gives its value. The other pairs keep their order. |

```sushi
use <encoding/json>

fn main() i32:
    match decode("\{\"guide\": \{\"name\": \"Ford\", \"price\": 42\}\}"):
        Result.Ok(JsonValue.Obj(doc)) ->
            let JsonObject guide = doc.get_obj("guide").realise(JsonObject.new())
            println(guide.get_str("name").realise("?"))        # Ford
            println(guide.get_float("price").realise(0.0))     # 42
            match doc.at(from(["guide", "name"])):
                Maybe.Some(v) -> println(v)                     # "Ford"
                Maybe.None() -> println("no name")
        _ -> println("not an object")
    return 0
```

## Types to and from JSON

```
public perk ToJson:
    fn to_json() JsonValue

public perk FromJson:
    static fn from_json(JsonValue v) Self | JsonError

public fn from_value@(T: FromJson)(JsonValue v) T | JsonError
public fn field@(T: FromJson)(JsonValue v, string name) T | JsonError
public fn optional_field@(T: FromJson)(JsonValue v, string name) Maybe@(T) | JsonError
```

The module implements the two perks for these types:

| Type | `to_json` | `from_json` takes |
|---|---|---|
| `bool` | `Bool` | `Bool` |
| `i8` to `i64`, `u8` to `u64` | `Int`, or `UInt` for a `u64` above the `i64` range | `Int` and `UInt` in the range of the type, else `OutOfRange`. A `Float` is `Mismatch`. |
| `f64` | `Float` | `Int`, `UInt` and `Float` |
| `f32` | `Float` | the same; a number that becomes an infinity is `OutOfRange` |
| `string` | `Str` | `Str` |
| `T[]`, `List@(T)` | `Arr` | `Arr` |
| `Maybe@(T)` | `Null` for `None`, else the payload | `Null` gives `None` |
| `HashMap@(string, V)` | `Obj`, with the keys in the order of the map | `Obj` |
| `JsonValue` | a copy | each kind |

The iteration order of a `HashMap` is not specified, so the order of the keys in the text is
not specified. Use a `JsonObject` when the order is important.

`from_value` reads a whole value as a type. Use it for the root of a text: an array type and
a type with type arguments cannot stand before a dot, so `i32[].from_json(v)` is not legal.

```sushi
use <collections/hashmap>
use <encoding/json>

fn main() i32:
    let JsonValue doc = decode("[\{\"towel\": 1\}, \{\"fish\": \"no\"\}]").realise(JsonValue.Null)
    match from_value@(HashMap@(string, JsonValue)[])(doc):
        Result.Ok(rows) -> println("{rows.len()} rows")
        Result.Err(e) -> println("error: {e}")
    match from_value@(HashMap@(string, i32)[])(doc):
        Result.Ok(rows) -> println("{rows.len()} rows")
        Result.Err(e) ->
            let string path = e.path().realise("")
            println("{path}: {e}")
    return 0
```

Output:

```text
2 rows
[1].fish: value of a different kind
```

There is no derive. A struct implements the perks with `set`, `field` and `optional_field`:

- `field` gives `MissingField` when the key is absent, and `Mismatch` when the value is not
  an object. A field of type `Maybe@(T)` needs the key, and takes `null`.
- `optional_field` gives `Maybe.None` when the key is absent or its value is `null`.
- A key that the struct does not read is no error.

An error carries the path from the value that the program gave to `from_value` or `from_json`. A key that is
not a name (`[A-Za-z_][A-Za-z0-9_]*`) is in brackets and quotes: `["a b"].size`. The path of
the value itself is empty.

```sushi
use <encoding/json>

struct Traveller:
    string name
    u8 age
    Maybe@(string) nick

extend Traveller with ToJson:
    fn to_json() JsonValue:
        let JsonObject o = JsonObject.new()
        o.set("name", nom self.name.to_json())
        o.set("age", nom self.age.to_json())
        o.set("nick", nom self.nick.to_json())
        return JsonValue.Obj(o)

extend Traveller with FromJson:
    static fn from_json(JsonValue v) Traveller | JsonError:
        let string name = field@(string)(v, "name")??
        let u8 age = field@(u8)(v, "age")??
        let Maybe@(string) nick = optional_field@(string)(v, "nick")??
        return Result.Ok(Traveller(name, age, nick))

fn read_crew(string text) Traveller[] | JsonError:
    let JsonValue doc = decode(text)??
    return Result.Ok(field@(Traveller[])(doc, "crew")??)

fn show(string text) ~:
    match read_crew(text):
        Result.Ok(crew) -> println(crew.to_json())
        Result.Err(e) ->
            let string path = e.path().realise("")
            println("{path}: {e}")

fn main() i32:
    show("\{\"crew\": [\{\"name\": \"Arthur\", \"age\": 42\}]\}")
    show("\{\"crew\": [\{\"name\": \"Marvin\", \"age\": 37000000000\}]\}")
    return 0
```

Output:

```text
[{"name":"Arthur","age":42,"nick":null}]
crew[0].age: number out of range
```

## Limits

- Arrays and objects nest 128 levels at most. A deeper text gives `TooDeep`, also for hostile
  input: the decoder never overflows the stack.
- `encode`, `encode_pretty` and `Display` have no depth limit. A tree of more than 128 levels
  that a program builds gives text that `decode` refuses with `TooDeep`. The encoder is
  recursive, so a very deep tree (for example 100000 levels) overflows the stack and stops the
  program.
- The time to decode is linear for usual keys, also for an object of many keys. The string
  hash of `HashMap` has a fixed seed, so keys that are chosen to collide make a large object
  take quadratic time. A program that reads untrusted text must limit its size before it calls
  `decode`.
- The decoder never traps on bad input; the only accepted trap is out of memory.
