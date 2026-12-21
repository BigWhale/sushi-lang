# 5. Strings

Text is everywhere, so a language lives or dies by how pleasant its strings are to work
with. Sushi strings are UTF-8 by default (a full Unicode galaxy, not just ASCII), they are
immutable (every operation returns a *new* string), and they come with one literal syntax
and a tidy interpolation syntax. If you know Python's f-strings or Java's
`String.format`, you'll feel at home quickly — and you'll find Sushi a little stricter
about which quotes do what.

## String literals

A string literal is in double quotes: `"..."`. It supports **interpolation** (embedding
`{expr}`). A literal with no `{...}` is a plain constant, with no run-time cost.

The escape sequences are `\n` (newline), `\t` (tab), `\\` (backslash), `\"` (double
quote), `\{` and `\}` (a literal brace), and the numeric forms `\xNN` / `\uNNNN`.

```sushi
--8<-- "docs/tutorial/examples/05-strings/literals.sushi"
```

Output:

```
Mostly Harmless
no {interpolation} happens here
tab	here
and a new line
a backslash: \
a single quote needs no escape: can't
a quote inside doubles: "quoted"
```

Notice that `\{interpolation\}` printed its braces verbatim: an escaped brace does not
open a hole, so `{interpolation}` is just text there.

!!! note "There is no `+` for strings"
    Unlike Python or Java, Sushi does not overload `+` to glue strings together. The one
    blessed way to build strings is interpolation, which we meet next. This keeps the
    language honest: string building always looks the same.

## Interpolation

Inside a double-quoted string, anything in `{...}` is evaluated and spliced in. The
expression can be a variable, arithmetic, or even a method call.

```sushi
--8<-- "docs/tutorial/examples/05-strings/interpolation.sushi"
```

Output:

```
Hello, Arthur!
The answer is 42, and twice that is 84
Shouted: HELLO WORLD
Padded: 00042
Ford Prefect
```

This is also how you concatenate: `"{first} {last}"` produces a brand-new string. A string
literal can stand inside the braces, as in `"42".pad_left(5, "0")`: the quote that opens it
does not close the outer literal.

## Inspecting strings

The methods that ask questions *about* a string — its length, whether it contains
something, where a substring lives — come from the `<collections/strings>` standard library
module. A method of a built-in type needs no import, so you can call them in any file.

```sushi
--8<-- "docs/tutorial/examples/05-strings/inspect.sushi"
```

Output:

```
len:  11
size: 11
contains Panic: true
starts with Don: true
ends with ic:   true
count of n: 2
Found 'Panic' at 6
```

A few things worth calling out:

- `.len()` counts **characters** (UTF-8 aware) while `.size()` counts **bytes**. For pure
  ASCII like `"Don't Panic"` they match; for `"café"` they won't (`len` 4, `size` 5).
- `.contains()`, `.starts_with()`, and `.ends_with()` return plain `bool`s, so they slot
  straight into an `if`.
- `.count(needle)` counts non-overlapping occurrences.
- `.find(needle)` returns a `Maybe@(i32)` — `Maybe.Some(index)` when found, `Maybe.None()`
  when not. That's Sushi refusing to hand you a magic `-1`; you have to acknowledge the
  "not found" case. We'll dig into `Maybe@(T)` properly in
  [Chapter 6](06-error-handling.md).

## Transforming strings

The other big family of methods returns a *reshaped* string: trimming whitespace, changing
case, padding, and splitting/joining. Because strings are immutable, the original is never
touched — you always get a fresh value back.

```sushi
--8<-- "docs/tutorial/examples/05-strings/transform.sushi"
```

Output:

```
trimmed: 'vogon poetry'
upper:   VOGON POETRY
lower:   loud noises
ticket:  0007
label:   name....
planets:
  - Earth
  - Betelgeuse
  - Magrathea
rejoined: Earth | Betelgeuse | Magrathea
```

Highlights:

- `.trim()` strips leading and trailing whitespace; `.upper()` / `.lower()` change ASCII
  case. They chain freely: `padded.trim().upper()`.
- `.pad_left(width, char)` and `.pad_right(width, char)` pad to a width using the given
  one-character string — handy for lining up columns or zero-padding numbers.
- `.split(delimiter)` gives the parts one at a time, as an iterator: walk it with a
  `foreach`. `.clone_each().collect()` keeps a copy of each part in a `List@(string)`.
  Arrays and lists get their own chapter soon.
- `.join(separator)` is the inverse: it's called on the **parts**, a `string[]` or a
  `List@(string)`, so `planets.join(" | ")` puts the separator between two planets.

!!! note "What's in `<collections/strings>`?"
    The bare essentials — interpolation, escapes, the literal syntax — are built into the
    language. The richer methods (`contains`, `find`, `count`, `upper`, `lower`, `trim`,
    `pad_left`, `pad_right`, `split`, `join`, `replace`, `reverse`, `repeat`, `sleft`,
    `sright`, `get`, and more) need no import either: every method of a built-in type is
    available in every unit. `use <collections/strings>` brings one name, the
    `StringBuilder` type.

## Slices and comparison

Three forms cut a part out of a string. Each counts in characters, not bytes, and each
gives a view of the string, with no copy. The slice `s[start..end]` takes the characters
from `start` up to, but not including, `end`. A range outside the string stops the program
(RE2028), so use the slice when the range is always valid. `.get(start, end)` takes the
same characters in a `Maybe@(string)`: it answers `None` for a range outside the string,
and it never stops the program. `.realise("")` of it gives an owned copy. `.sleft(n)` and
`.sright(n)` take the first and the last `n` characters, and clamp `n` to the length.

Strings compare with the usual operators. `==` and `!=` compare the contents. `<`, `<=`,
`>` and `>=` compare the bytes one by one; when one string is a prefix of the other, the
shorter string is less. This is byte order, not dictionary order, so every upper-case
ASCII letter comes before every lower-case letter.

```sushi
--8<-- "docs/tutorial/examples/05-strings/slices-and-order.sushi"
```

Output:

```
[0..5]:     Heart
get(9, 13): Gold
get(9, 99): none
sright(4):  Gold
equal:     true
Arthur < Ford: true
Zaphod < arthur: true
Ford < Fordo: true
```

## What you learned

- Sushi strings are immutable and UTF-8; a string literal is in double quotes, and `{expr}` interpolates.
- Interpolation `"{expr}"` is the one way to build and concatenate strings — there's no
  string `+`.
- Escape sequences: `\n`, `\t`, `\\`, `\"`, and `\{` / `\}` for a literal brace.
- The string methods need no import: `len`/`size`, `contains`,
  `starts_with`/`ends_with`, `find` (returns `Maybe@(i32)`), `count`, `trim`, `upper`/`lower`,
  `pad_left`/`pad_right`, `split`, `join`, the slice `s[start..end]`, `.get(start, end)`,
  `.sleft(n)` and `.sright(n)`.
- `==`, `!=` and the order operators compare strings byte by byte.

We kept bumping into `Maybe` and `Result`. It's time to meet them head-on. On to
[Error Handling](06-error-handling.md).
