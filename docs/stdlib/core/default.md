# Default

[← Back to Standard Library](../../standard-library.md)

The module `<default>` declares the perk `Default`: a type that has a default value. The
perk has one static method, `default()`.

## Import

```sushi
use <default>
```

The import brings the name `Default`. A program that does not import the module gets
`CE2102` for `i32.default()`: `i32` has no static method `default`. Each unit that calls
`default()` on a concrete type needs the import, also when another unit of the program
imports the module: else the call is `CE3022`. A call through a type parameter
(`T.default()`) needs no import of its own.

## The perk

```text
public perk Default:
    static fn default() Self
```

## The implementations

| Type | `default()` gives |
|---|---|
| `i8`, `i16`, `i32`, `i64`, `u8`, `u16`, `u32`, `u64` | `0` |
| `f32`, `f64` | `0.0` |
| `bool` | `false` |
| `char` | `'\0'`, the code point 0 |
| `string` | `""` |
| `T[]` | an empty array |
| `Maybe@(T)` | `Maybe.None()` |
| `List@(T)` | an empty list |
| `HashMap@(K, V)` | an empty map |
| `StringBuilder` | an empty builder, the same as `StringBuilder.new()` |

The generic implementations put no bound on their type parameters: `Maybe@(Socket)` has a
default when `Socket` has none.

A `char` has no empty value, so its default is the lowest code point, as for a number.

`<default>` imports `<collections/string_builder>` for the `StringBuilder` row. Some
modules of the standard library implement `Default` for their own types. Each of these
modules imports `<default>`, so the type gets its default when you import the module and
`<default>`:

| Type | Module | `default()` gives |
|---|---|---|
| `Duration` | [`<time>`](../system/time.md) | the duration of zero, the same as `Duration.zero()` |
| `Style` | [`<cli/term>`](../cli/term.md) | the empty style, the same as `Style.new()` |
| `Sha256`, `Sha512` | [`<crypto/sha2>`](../crypto/sha2.md) | a new computation, the same as `new()` |
| `MsgValue` | [`<encoding/msgpack>`](../encoding/msgpack.md) | `MsgValue.Nil()` |
| `Crc32` | [`<encoding/crc32>`](../encoding/crc32.md) | a new computation, the same as `Crc32.new()` |

## The call forms

- On a type name: `i32.default()`, `string.default()`, `Point.default()`.
- On a generic base: `List.default()`, `HashMap.default()`, `Maybe.default()`. The type
  arguments come from the declared type.
- On a type parameter with the bound `T: Default`: `T.default()`.

There is no spelling for a direct call on an array type (`i32[].default()`). Use a type
parameter: `make@(i32[])()` in the example below.

```sushi
use <default>
use <collections/hashmap>

fn make@(T: Default)() T:
    return T.default()

fn main() i32:
    let i32 n = make@(i32)()
    let string s = make@(string)()
    let Maybe@(i32) m = make@(Maybe@(i32))()
    let i32[] xs = make@(i32[])()
    let HashMap@(string, i32) counts = HashMap.default()
    println("{n} [{s}] {m.is_none()} {xs.len()} {counts.len()} {f64.default()}")
    return 0
```

This prints `0 [] true 0 0 0`.

## A user type

There is no derive of `Default`. A user type writes its own implementation:

```sushi
use <default>

struct Point:
    i32 x
    i32 y

extend Point with Default:
    static fn default() Point:
        return Point(0, 0)

struct Box@(T):
    T value

extend@(T: Default) Box@(T) with Default:
    static fn default() Box@(T):
        return Box(T.default())

fn main() i32:
    let Point p = Point.default()
    let Box@(string) b = Box.default()
    println("{p.x} {p.y} [{b.value}]")
    return 0
```

This prints `0 0 []`. A type argument that does not implement `Default` is `CE4006`: for
example `Box@(Socket)`, when `Socket` has no `Default`.

`Default` is a perk of the standard library, not a predefined perk: a program must import
`<default>` to use it.
