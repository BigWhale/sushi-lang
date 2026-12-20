# String Methods

[← Back to Standard Library](../../standard-library.md)

Comprehensive string manipulation methods. Sushi strings are UTF-8 encoded fat pointers
with three fields: `{i8* data, i64 size, i8 flags}`. The flags are the owned bit and the
ASCII bit ([`string-representation.md`](../../design/string-representation.md)).

The index arguments of `get` are index positions: each takes a value of any integer type, and a
bare literal there takes `i64` (see [ADR 0001](../../adr/0001-index-width-i64.md)). An index above
the size gives `Maybe.None`.

The count of `sleft`, `sright` and `repeat` and the width of `pad_left` and `pad_right` are `i64`
parameters. A bare literal fits, and a value of another integer type needs `as i64`
([CE2006](../../error-catalog.md#ce2006)). `sleft` and `sright` clamp the count. The count of
`repeat` and the width of a pad set the length of the result: the `i64` maximum stops the
program with RE2033, and another count that the memory cannot hold stops it with RE2021.

## String Literals

Sushi has one string literal syntax:

- **Double quotes (`"..."`)**: the one string literal. It supports interpolation with `{expr}` syntax.

The escape sequences are `\n`, `\t`, `\r`, `\0`, `\\`, `\"`, `\'`, `\{`, `\}`, `\xNN` (`\x00` to `\x7f`) and `\uNNNN` (not a surrogate). `\{` and `\}` give a literal brace. A hole can hold a string literal.

```sushi
let string s1 = "double quotes"       # With interpolation
let string s2 = "\{no hole\}"         # The text {no hole}
println("{s1.pad_left(20, "*")}")      # A string literal in a hole
```

## Import

```sushi
use <collections/strings>
```

The import brings one name, the type `StringBuilder`. A string METHOD needs no import:
every method on this page is available in every unit, as every stdlib method on a
built-in type is ([Extension visibility](../../design/extension-visibility.md), R1 and
R2). The program loads the methods that it calls. The examples on this page have no `use`
line, except where they name `StringBuilder`.

Every string also has:

- `hash() -> u64` and `to_str() -> string`, which every primitive type has
- The comparisons `==`, `!=`, `<`, `<=`, `>`, `>=`. A string order compares the BYTES
  (`memcmp` over the common prefix, then the length), so a prefix is less than the
  longer string. It is not a collation.

An extension of your own on `string` cannot take the name of one of these methods
([CE2097](../../error-catalog.md#ce2097)). When a release adds a string method, an
extension of that name in your program becomes this error.

## Overview

String methods do not change their receiver; each one returns a new value or a view of the
receiver. These methods need no import:
- **Inspection**: len, size, is_empty, is_ascii, contains, starts_with, ends_with, find,
  find_last, find_from, count, eq, ieq
- **Slicing**: sleft, sright, get
- **Transformation**: upper, lower, cap, reverse, repeat, replace, trim, tleft, tright
- **Padding**: pad_left, pad_right
- **Stripping**: strip_prefix, strip_suffix
- **Splitting/Joining**: split_once, rsplit_once, join
- **Lazy iterators over the text**: chars, split, lines, split_whitespace (see
  [Lazy iterators over the text](#lazy-iterators-over-the-text))
- **Conversion**: to_bytes, to_i32, to_i64, to_f64
- **Concatenation**: concat
- **Strict parses**: parse_u8, parse_u16, parse_u32, parse_u64, parse_i32, parse_i64
- **Trims of a given text**: trim_start_matches, trim_end_matches, trim_matches,
  trim_start_chars, trim_end_chars, trim_chars
- **Number formatting** (on the integer and float types): to_hex, to_hex_width, to_bin,
  to_bin_width, to_fixed, to_str_exact

The import gives one name: the `StringBuilder` type of
[`<collections/string_builder>`](string_builder.md), which this module re-exports.

## Inspection Methods

### `.len() -> i64`

Character count (UTF-8 aware).

```sushi
let string s = "Hello 🌍"
println(s.len())  # 7 characters
```

### `.size() -> i64`

Byte count.

```sushi
println(s.size())  # 10 bytes
```

### `.is_empty() -> bool`

Check if string is empty.

```sushi
if (s.is_empty()):
    println("Empty string")
```

### `.is_ascii() -> bool`

Gives true when every byte of the string is below 0x80. When the string carries the ASCII
bit, the answer comes at once. Else the method reads the bytes, 8 at a time, and stops at
the first byte at or above 0x80. The answer is always exact: a view of the ASCII part of
a text that is not ASCII gives true.

```sushi
println("Mostly Harmless".is_ascii())  # true
println("héllo".is_ascii())            # false
println("".is_ascii())                 # true
```

### `.contains(string needle) -> bool`

Check if string contains substring.

```sushi
let string text = "hello world"
if (text.contains("world")):
    println("Found!")
```

### `.starts_with(string prefix) -> bool`

Check if string starts with prefix.

```sushi
let string path = "/home/user"
if (path.starts_with("/home")):
    println("Home directory")
```

### `.ends_with(string suffix) -> bool`

Check if string ends with suffix.

```sushi
let string filename = "document.txt"
if (filename.ends_with(".txt")):
    println("Text file")
```

### `.find(string needle) -> Maybe@(i64)`

Find first occurrence position (UTF-8 character index). An empty `needle` gives 0.

```sushi
match text.find("world"):
    Maybe.Some(pos) ->
        println("Found at {pos}")
    Maybe.None() ->
        println("Not found")
```

### `.find_last(string needle) -> Maybe@(i64)`

Find last occurrence position (UTF-8 character index). An empty `needle` gives the character
count.

```sushi
let string text = "hello world hello"
match text.find_last("hello"):
    Maybe.Some(pos) ->
        println("Last at {pos}")  # 12
    Maybe.None() ->
        println("Not found")
```

### `.find_from(string needle, i64 start) -> Maybe@(i64)`

Finds the first match of `needle` at or after the character index `start` (written in
Sushi, see [Methods written in Sushi](#methods-written-in-sushi)). `start` and the answer
are UTF-8 character indexes, as for `find`, so `find_from(needle, 0)` gives the answer of
`find(needle)`. A repeated search moves `start` and cuts no new string.

- A negative `start` counts as 0.
- An empty `needle` matches at `start`.
- A `start` equal to the character count matches only an empty `needle`.
- A `start` more than the character count gives `Maybe.None()`.

```sushi
fn main() i32:
    let string text = "héllo héllo"
    println(text.find_from("llo", 3).realise(-1))   # 8
    println(text.find_from("llo", 9).realise(-1))   # -1
    println(text.find_from("", 11).realise(-1))     # 11
    return 0
```

### `.eq(string other) -> bool`

Compares two texts byte for byte. `.eq()` is the method of the `Eq` contract, which every
string has with no import. It gives the same answer as `==`. The comparison reads bytes,
so a case difference or a different byte length gives `false`. No new string is made.

```sushi
fn main() i32:
    println("Mostly".eq("Mostly"))     # true
    println("HeLLo".eq("hello"))       # false
    println("abc".eq("abcd"))          # false
    return 0
```

### `.ieq(string other) -> bool`

Compares two texts with the ASCII letters folded to lower case (written in Sushi). This is
the case-insensitive twin of [`.eq()`](#eqstring-other---bool). Each byte from 65 to 90
(`A` to `Z`) compares as its lower-case letter. Every other byte compares as it is, so a
non-ASCII letter is not folded: this is the rule of `lower()`. Two texts of different byte
length give `false`, and no byte is read for them. No new string is made.

```sushi
fn main() i32:
    println("HeLLo".ieq("hello"))      # true
    println("a1".ieq("A1"))            # true
    println("É".ieq("é"))              # false
    return 0
```

### `.count(string needle) -> i64`

Count non-overlapping occurrences. An empty `needle` gives 0.

```sushi
let string text = "hello world"
println(text.count("l"))  # 3
println(text.count("oo"))  # 0
```

## Slicing Methods

`sleft`, `sright` and `get(a, b)` answer a VIEW of the receiver, with no copy: the view
does not escape, and the receiver cannot change while the view lives. `.clone()` of a view
is a copy that owns. No slicing method stops the program: `sleft` and `sright` clamp a
count out of range, and `get` answers `Maybe.None` for a range out of range. The slice
`s[a..b]` is not a method. It is a borrowed `string` view with no copy, its bounds are
character indexes, and a range out of `0 <= a <= b <= s.len()` stops the program with
RE2028 (see the String section of the language reference).

Use `s[a..b]` when the range is always valid (for example `0..s.len()`), `sleft` or
`sright` when one end can go out of range, and `get(a, b)` when the range can go out of
range. `s()`, `ss()` and `char_at()` are removed: `s.sleft(n)`, `s.sright(s.len() - a)`
and `s.get(i, i + 1)` replace their clamp forms.

```sushi
fn main() i32:
    let string text = "café au lait"
    println(text[0..4])                   # "café": a view, no copy
    println(text.get(5, 7).realise(""))   # "au": an owned copy
    println(text.get(9, 99).realise(""))  # "": the range is out of range
    return 0
```

### `.sleft(i64 n) -> string`

Get first n UTF-8 characters, as a view of the receiver. A negative `n` gives `""`, and
an `n` more than the length gives all of the receiver.

```sushi
let string text = "hello"
println(text.sleft(3))  # "hel"

let string utf8 = "café"
println(utf8.sleft(3))  # "caf"
```

### `.sright(i64 n) -> string`

Get last n UTF-8 characters, as a view of the receiver. The clamp is the clamp of
`sleft`.

```sushi
let string text = "hello"
println(text.sright(3))  # "llo"
```

### `.get(i64 index) -> Maybe@(char)`

Get the `char` at a character index. An index below zero or at or past `len()` gives
`Maybe.None`, so the call never stops the program. `s[i]` is the same read with a bounds
check (RE2020).

```sushi
fn main() i32:
    let string text = "čaj"
    println(text.get(0).realise('?'))  # č
    println(text.get(3).realise('?'))  # ?
    return 0
```

### `.get(i64 start, i64 end) -> Maybe@(string)`

Get the characters `start..end` as a view of the receiver, in a `Maybe`. A range outside
`0 <= start <= end <= len()` gives `Maybe.None`, so the call never stops the program.
`start == end` gives an empty view. The bounds are character indexes, as the bounds of
`s[a..b]` are. `s[a..b]` is the same read with a bounds check (RE2028).

The payload is a view of the receiver: a `match` binding reads it, and `.realise("")`
gives an owned copy. The `Maybe` does not escape as an owned value
([CE2411](../../error-catalog.md#ce2411)), and the receiver cannot change while the view
lives ([CE2412](../../error-catalog.md#ce2412)).

```sushi
fn main() i32:
    let string text = "čaj na vasi"
    match text.get(4, 6):
        Maybe.Some(word) -> println(word)     # na
        Maybe.None -> println("none")
    println(text.get(8, 12).is_none())        # true
    let string copy = text.get(0, 3).realise("")
    println(copy)                             # čaj
    return 0
```

## Case Conversion

### `.upper() -> string`

Convert to uppercase (ASCII only).

```sushi
let string loud = "hello".upper()  # "HELLO"
```

### `.lower() -> string`

Convert to lowercase (ASCII only).

```sushi
let string quiet = "HELLO".lower()  # "hello"
```

### `.cap() -> string`

Capitalize first character.

```sushi
let string name = "alice"
println(name.cap())  # "Alice"
```

## Transformation Methods

### `.reverse() -> string`

Reverse string preserving UTF-8 characters.

```sushi
let string s = "hello"
println(s.reverse())  # "olleh"

let string utf8 = "café"
println(utf8.reverse())  # "éfac"
```

`.reverse()` gives a new string and does not change its receiver. It only reads the
receiver, so the receiver can be any string: a local, a parameter or a temporary
(`p.reverse()`, `"café".reverse()`). The in-place `.reverse()` of an array is a different
method.

### `.repeat(i64 n) -> string`

Repeat string n times. An `n` of 0 or below gives `""`.

```sushi
let string s = "abc"
println(s.repeat(3))  # "abcabcabc"

println("*".repeat(10))  # "**********"
```

### `.replace(string old, string other) -> string`

Replace all occurrences of `old` with `other`. Two matches do not overlap. An empty `old` has
no match. The answer is a new string, also when there is no match.

```sushi
let string text = "hello world"
println(text.replace("world", "there"))  # "hello there"

let string censored = "damn damn".replace("damn", "****")
println(censored)  # "**** ****"

# Works in interpolation too:
println("{text.replace("world", "there")}")
```

### `.concat(string other) -> string`

Concatenate strings.

```sushi
let string greeting = "Hello".concat(" World")
println(greeting)  # "Hello World"
```

`concat` makes a new string and does not change the receiver. When you rebind a string
to its own concatenation, `s := s.concat(x)`, the compiler appends to the buffer of `s`
in place, so a loop of appends takes linear time:

```sushi
fn main() i32:
    let string csv = ""
    foreach(i in 0..5):
        csv := csv.concat("{i},")
    println(csv)  # "0,1,2,3,4,"
    return 0
```

Only this exact form appends in place. In each of these forms, every step copies the
whole string, so a loop of them takes quadratic time:

- `s := s.concat(a).concat(b)` (the second `concat` copies the first result)
- `s := "{s}{x}"`
- `t := s.concat(x)` (a different target)

To build a string from many pieces in those forms, push the pieces to a `string[]` and
join them one time:

```sushi
fn main() i32:
    let string[] parts = from([])
    foreach(i in 0..5):
        parts.push("{i}")
    println(parts.join(","))  # "0,1,2,3,4"
    return 0
```

## Whitespace Trimming

White space is the bytes 9, 10, 11, 12, 13 and 32 (the C `isspace` set). A byte of 0x80
or more is never white space, so the non-breaking space U+00A0 stays. `char.is_whitespace()`
uses a larger set: see [Two Sets of White Space](#two-sets-of-white-space).

Each method of this section answers a view of the receiver, with no copy. The view does
not escape (a return as an owned `string`, a store and a `nom` argument are CE2411), and
the receiver cannot change while the view lives (CE2412). `.clone()` of the view is a
string that owns a copy of the bytes.

### `.trim() -> string`

Remove leading/trailing whitespace. A view of the receiver.

```sushi
let string clean = "  hello  ".trim()  # "hello"
```

### `.tleft() -> string`

Remove leading whitespace. A view of the receiver.

```sushi
let string clean = "  hello".tleft()  # "hello"
```

### `.tright() -> string`

Remove trailing whitespace. A view of the receiver.

```sushi
let string clean = "hello  ".tright()  # "hello"
```

## Two Sets of White Space

Sushi has two sets of white space. Do not mix them.

| Set | Members | Used by |
|---|---|---|
| ASCII | the bytes 9, 10, 11, 12, 13 and 32 | `trim()`, `tleft()`, `tright()`, `split_whitespace()` |
| Unicode `White_Space` | the ASCII set, and U+0085, U+00A0, U+1680, U+2000 to U+200A, U+2028, U+2029, U+202F, U+205F and U+3000 | `char.is_whitespace()` (see [Chars](../../language-reference.md#chars)) |

So the non-breaking space U+00A0 is white space for `char.is_whitespace()`, but it is part
of a token for `split_whitespace()`, and `trim()` keeps it:

```sushi
fn main() i32:
    let string text = "\u00a0Mostly Harmless".concat("")
    foreach(word in text.split_whitespace()):
        println(word.len())                      # 7, then 8: U+00A0 stays in the first part
    let i64 spaces = 0
    foreach(c in text.chars()):
        if (c.is_whitespace()):
            spaces := spaces + 1
    println(spaces)                              # 2: U+00A0 and the space
    println(text.trim().len())                   # 16: trim() keeps U+00A0
    return 0
```

## Padding Methods

### `.pad_left(i64 width, string pad) -> string`

Write copies of `pad` before the text, one for each character that is missing to `width`. A
`pad` of more than one character gives a wider text: `"ab".pad_left(5, "xy")` is `xyxyxyab`. An
empty `pad`, or a text that is wide enough, gives a copy of the text.

```sushi
let string s = "42"
println(s.pad_left(5, "0"))  # "00042"

let string name = "Alice"
println(name.pad_left(10, " "))  # "     Alice"

# Works in interpolation too:
println("{s.pad_left(5, "0")}")
```

### `.pad_right(i64 width, string pad) -> string`

Write copies of `pad` after the text, with the rules of `pad_left`.

```sushi
let string s = "42"
println(s.pad_right(5, "0"))  # "42000"
```

## Stripping Methods

Each method of this section answers a view of the receiver, with no copy, with the rules
of the views of `trim()`. When the receiver does not start (or end) with the text, the
answer is a view of all of the receiver.

### `.strip_prefix(string prefix) -> string`

Remove prefix if present. A view of the receiver.

```sushi
let string path = "/home/user/file.txt"
println(path.strip_prefix("/home/user/"))  # "file.txt"

let string text = "hello"
println(text.strip_prefix("bye"))  # "hello" (unchanged)
```

### `.strip_suffix(string suffix) -> string`

Remove suffix if present. A view of the receiver.

```sushi
let string filename = "document.txt"
println(filename.strip_suffix(".txt"))  # "document"

let string text = "hello"
println(text.strip_suffix("bye"))  # "hello" (unchanged)
```

## Splitting and Joining

### `.split_once(string sep) -> Maybe@((string, string))`

### `.rsplit_once(string sep) -> Maybe@((string, string))`

Split at the FIRST (`split_once`) or the LAST (`rsplit_once`) occurrence of `sep`, into the
part before it and the part after it. The separator is in neither part. Each part is a
view of the receiver, with no copy: it does not escape, and the receiver cannot change
while a part lives. `.realise(default)` gives two owned copies, and `.clone()` gives an
owned copy of one part. No occurrence gives `Maybe.None`. An empty separator matches at the
start for `split_once`, `Some(("", s))`, and at the end for `rsplit_once`, `Some((s, ""))`.
The search is by bytes, so a multi-byte UTF-8 separator works.

```sushi
fn main() i32:
    let (key, value) = "name=Arthur=Dent".split_once("=").realise(("", ""))
    println("{key} {value}")                             # name Arthur=Dent
    match "a/b/c".rsplit_once("/"):
        Maybe.Some((dir, file)) -> println("{dir} {file}")   # a/b c
        Maybe.None -> println("no separator")
    return 0
```

### `string[].join(string sep) -> string`

Join the parts with the separator between two parts. `join` is a method of the parts, not of
the separator: the receiver is a `string[]`, a slice of one, or a `List@(string)`, which
lends itself as a `string[]`. The two give the same result for the same elements. No part
gives an empty string, and one part gives a copy of that part. The call borrows the parts,
so you can use them again after the call.

A fixed array is not a receiver ([CE2008](../../error-catalog.md#ce2008)): take a slice of
it, `fixed[0..].join(",")`.

```sushi
let string[] words = from(["a", "b", "c"])
println(words.join(","))  # "a,b,c"

println(words.join(""))  # "abc"

println("{words.join(",")}")

let List@(string) crew = List.new()
crew.push("Arthur")
crew.push("Ford")
println(crew.join(" & "))  # "Arthur & Ford"
println(crew.len())        # 2
```

## Lazy iterators over the text

Four methods give the parts of a text one at a time, as an iterator
([Iteration](../../design/iteration.md), ruling 10). They copy nothing. `split`, `lines`
and `split_whitespace` give each part as a view of the text (`Iterator@(peek string)`),
and `chars` gives each character as a `char` (`Iterator@(char)`). Walk the iterator with
`foreach`, read one item with `next()`, or adapt it (`take`, `skip`, `enumerate`, and the
other adapters of ruling 11). To keep the parts after the text changes, take a copy of
each part: `.clone_each().collect()` gives a `List@(string)`. The methods need no import.
The name `Iterator@(...)` in a `let` needs `use <collections/iter>`.

**The borrow.** Over a place (a `let`, a parameter, a field), the iterator borrows the
text, and `split` also borrows a delimiter that is a place. A change of the text or of the
delimiter while the iterator lives is [CE2412](../../error-catalog.md#ce2412), and a part
cannot leave the function as an owned string ([CE2411](../../error-catalog.md#ce2411)):
return `part.clone()`. Over a temporary (a call result), the iterator takes the text, and
`split` holds its own copy of a delimiter that is a place. Such an iterator owns what it
walks: it can leave its function, and it frees the text when it ends.

```sushi
use <collections/iter>

fn main() i32:
    let string csv = "a,b,c".concat("")
    foreach(part in csv.split(",")):
        println(part)                            # a, then b, then c
    let Iterator@(peek string) it = csv.split(",")
    println(it.next().realise("-"))              # a
    let List@(string) parts = csv.split(",").clone_each().collect()
    println(parts.len())                         # 3
    return 0
```

### `.split(string delimiter) -> Iterator@(peek string)`

Gives the parts of the text between the matches of `delimiter`, from the start. An empty
part stays: a delimiter at the start or at the end gives an empty first or last part, and
two delimiters together give an empty part between them. A text with no bytes gives one
empty part. An empty delimiter matches nowhere, so the whole text is the one part.

| Text | Delimiter | Parts |
|---|---|---|
| `"a,b,c"` | `","` | `a`, `b`, `c` |
| `",a,"` | `","` | `""`, `a`, `""` |
| `"a,,b"` | `","` | `a`, `""`, `b` |
| `""` | `","` | `""` |
| `"abc"` | `""` | `abc` |

```sushi
fn main() i32:
    let string path = "usr/local/bin".concat("")
    foreach(part in path.split("/")):
        println("[{part}]")                      # [usr], then [local], then [bin]
    return 0
```

### `.lines() -> Iterator@(peek string)`

Gives the lines of the text. A line ends at each `\n`. One `\r` immediately before the
`\n` is not part of the line, and a `\r` anywhere else stays. A final `\n` does not start
an empty last line.

| Text | Lines |
|---|---|
| `""` | no line |
| `"a"` | `a` |
| `"a\n"` | `a` |
| `"a\r\nb"` | `a`, `b` |
| `"\n"` | `""` |
| `"a\n\nb"` | `a`, `""`, `b` |
| `"a\rb"` | `a\rb` |

```sushi
fn main() i32:
    let string text = "Mostly\r\nHarmless\n".concat("")
    foreach(line in text.lines()):
        println("[{line}]")                      # [Mostly], then [Harmless]
    return 0
```

### `.split_whitespace() -> Iterator@(peek string)`

Gives each run of bytes that is not white space. No part is empty, so `""` and `"   "`
give no part. White space is the set of `trim()`: the bytes 9, 10, 11, 12, 13 and 32.
Every other byte is part of a token (see [Two Sets of White Space](#two-sets-of-white-space)).

```sushi
fn main() i32:
    let string text = " Mostly \t Harmless\n".concat("")
    foreach((i, word) in text.split_whitespace().enumerate()):
        println("{i} {word}")                    # 0 Mostly, then 1 Harmless
    return 0
```

### `.chars() -> Iterator@(char)`

Gives each character of the text as a `char`, in order. A `char` is a value, so the
iterator gives owned items, and the count of items is `len()`.

```sushi
fn main() i32:
    let string word = "café".concat("")
    let i64 count = 0
    foreach(c in word.chars()):
        count := count + 1
        if (c == 'é'):
            println("é at {count - 1}")          # é at 3
    println("{count} {word.len()}")              # 4 4
    return 0
```

## Conversion Methods

### `.to_bytes() -> u8[]`

Convert to byte array.

```sushi
let string text = "Hi"
let u8[] bytes = text.to_bytes()
# bytes = [72, 105]
```

The inverse conversion is `string.from_bytes(nom bytes) -> string | Utf8Error` (core, no
import). It checks the bytes as UTF-8, and bad bytes give `Utf8Error.Invalid(offset)`.

## Byte access in place (core, no import)

Three primitives of the string itself need no import and copy nothing (#1091, #1359). With
them a string method or I/O call can read or build string bytes without copying.

- **`s[i] -> char`**: the `char` at character index `i`, which counts characters as
  `len()` does, bounds-checked ([`RE2020`](../../error-catalog.md#re2020) at or past `len()`). A read only: `s[i] := v`
  is [`CE2113`](../../error-catalog.md#ce2113). The byte at offset `i` is `s.as_bytes()[i]`.
- **`s.get(i) -> Maybe@(char)`**: the `char` at character index `i`, or `None` when `i` is
  negative or at or past `len()`. It never stops the program. The index is of any integer
  type.
- **`s.as_bytes() -> u8[]`**: a borrowed, read-only `u8[]` view over the string's own bytes
  with no copy (#1359). It follows the borrow rules of a slice: it cannot be written
  ([`CE2426`](../../error-catalog.md#ce2426)), cannot escape ([`CE2411`](../../error-catalog.md#ce2411)), freezes the source string while bound
  ([`CE2412`](../../error-catalog.md#ce2412)), and lives for one statement on a temporary string ([`CE2437`](../../error-catalog.md#ce2437)). Use
  `s.to_bytes()` when you need an owned mutable copy.
- **`string.from_bytes(nom u8[] b) -> string | Utf8Error`**: the bytes are checked as
  UTF-8, then the string takes the array's buffer. No byte is copied. Bytes that are not
  UTF-8 give `Utf8Error.Invalid(offset)`, the byte offset of the first bad sequence, and
  the buffer is freed. `Utf8Error` is predefined and needs no `use`.

```sushi
extend string upper_ascii() string:
    let u8[] out = from([0; self.size()])
    let u8[] bytes = self.as_bytes()
    foreach(i in 0..self.size()):
        let u8 b = bytes[i]
        if (b >= a'a' and b <= a'z'):
            out[i] := b - 32
        else:
            out[i] := b
    return string.from_bytes(nom out).realise("")   # ASCII in, ASCII out: never Err

fn main() i32:
    println("Mostly Harmless".upper_ascii())   # MOSTLY HARMLESS
    return 0
```

`a'a'` and `a'z'` are byte literals: the bytes 97 and 122, typed `u8` here (see
[Numeric Literals](../../language-reference.md#numeric-literals)).

`upper_ascii` allocates once and copies once, as `upper()` does; written
over `to_bytes()` and a conversion back to a string it would copy twice.

### `.to_i32() -> Maybe@(i32)`

Parse a decimal `i32`. White space at the start and one `+` or `-` are legal. The end of the
text or a NUL byte must follow the digits, so `"42 "` is `Maybe.None()`. A value out of the
`i32` range is `Maybe.None()` too.

```sushi
match "42".to_i32():
    Maybe.Some(n) ->
        println("Parsed: {n}")
    Maybe.None() ->
        println("Invalid number")
```

### `.to_i64() -> Maybe@(i64)`

Parse a decimal `i64`, by the rules of `to_i32()` but for the range: a value out of the `i64`
range gives the nearest limit, not `Maybe.None()`.

```sushi
let Maybe@(i64) result = "9223372036854775807".to_i64()
```

### `.to_f64() -> Maybe@(f64)`

Parse an `f64`, as C `strtod` reads it. White space at the start, one `+` or `-`, `inf`, `nan`
and a hexadecimal number are legal. The end of the text or a NUL byte must follow the number.

```sushi
match "3.14".to_f64():
    Maybe.Some(pi) ->
        println("Pi: {pi}")
    Maybe.None() ->
        println("Invalid float")
```

## Methods written in Sushi

The module has two halves. Most of the methods above are built into the stdlib bitcode. The
methods below, and `upper`, `lower`, `cap`, `reverse`, `to_bytes`, `to_i32`, `to_i64`,
`to_f64`, `starts_with`, `ends_with`, `find_from`, `ieq`, `sleft`, `sright`, `repeat`,
`pad_left`, `pad_right` and `join`, are written in Sushi
(`src_sushi/collections/strings.sushi`). They need no import either: the program loads the
module when a unit calls one of them. Each one is bare and total: a call gives the value
itself, with no `??`.

### Strict parses: `.parse_u8(i32 base)` to `.parse_i64(i32 base)`

```sushi
extend string parse_u8(i32 base) Maybe@(u8)
extend string parse_u16(i32 base) Maybe@(u16)
extend string parse_u32(i32 base) Maybe@(u32)
extend string parse_u64(i32 base) Maybe@(u64)
extend string parse_i32(i32 base) Maybe@(i32)
extend string parse_i64(i32 base) Maybe@(i64)
```

Each method parses the text as a number of its type, in the base `base`. The rule is
strict:

- The text holds the digits of `base` and nothing else. A space, a `+`, a `0x` or `0b`
  prefix and a `_` are refused. An empty text is refused.
- A digit is `0`-`9`, then `a`-`z` or `A`-`Z` for 10 to 35. Each digit must be less than
  `base`.
- A leading zero is legal: `"007"` is 7.
- `parse_i32` and `parse_i64` take ONE leading `-` and no other sign. `"-0"` is 0. `"-"`,
  `"--5"` and `"-+5"` are refused. The negative side reaches the minimum of the type:
  `"-2147483648".parse_i32(10)` is `-2147483648`. The unsigned methods refuse every sign.
- A value out of the range of the type is refused, and so is a base outside 2 to 36.

A refused text gives `Maybe.None()`; a correct text gives `Maybe.Some(value)`.

```sushi
fn main() i32:
    println("ff".parse_u8(16).realise(0))
    println("-80000000".parse_i32(16).realise(0))
    println("007".parse_u32(10).realise(0))
    println("0x1f".parse_u32(16).is_some())
    println(" 42".parse_u32(10).is_some())
    println(" 42".trim().parse_u32(10).realise(0))
    println("256".parse_u8(10).is_some())
    return 0
```

Output:

```
255
-2147483648
7
false
false
42
false
```

`to_i32()` is the lenient decimal parse: it takes a leading space and a `+`. To get the
lenient form of a strict parse, trim the text first: `s.trim().parse_u32(10)`.

The six trims that follow (`trim_start_matches`, `trim_end_matches`, `trim_matches`,
`trim_start_chars`, `trim_end_chars`, `trim_chars`) answer `peek string`. The answer
borrows the receiver AND the `t` / `set` argument. So a change of the argument while the
answer lives is an error (CE2412), as a change of the receiver is. When the argument is a
temporary (a call result), bind it with `let` first, and then bind the answer. A string
literal argument is no temporary.

```sushi
use <collections/strings>

fn main() i32:
    let string s = "/a/b/".concat("")
    let string set = "/".concat("")
    let string v = s.trim_chars(set)     # v borrows s and set
    println(v)                           # a/b
    return 0
```

### `.trim_start_matches(string t) -> string`

Removes every repeat of `t` at the start of the text, and gives a view of the receiver
(a `peek string`, with the rules of the views of `trim()`). The repeats
must touch: `"ab ab".trim_start_matches("ab")` gives `" ab"`. An empty `t` gives the text
unchanged. A `t` that is longer than the text removes nothing, and a text of repeats alone
gives `""`. The compare is by bytes, so a multi-byte `t` works.

```sushi
fn main() i32:
    println("0042".trim_start_matches("0"))      # 42
    println("ababx".trim_start_matches("ab"))    # x
    println("ééx".trim_start_matches("é"))       # x
    println("abc".trim_start_matches(""))        # abc
    return 0
```

### `.trim_end_matches(string t) -> string`

Removes every repeat of `t` at the end of the text, and gives a view of the receiver.
The rules are the rules of `trim_start_matches`. The repeats are counted from the end, so
a part of a repeat stays: `"aaa".trim_end_matches("aa")` gives `"a"`.

```sushi
fn main() i32:
    println("a/b///".trim_end_matches("/"))      # a/b
    println("babab".trim_end_matches("ab"))      # b
    println("aaa".trim_end_matches("aa"))        # a
    return 0
```

### `.trim_matches(string t) -> string`

Removes every repeat of `t` at both ends of the text, and gives a view of the receiver.
It is `trim_start_matches(t)` and then `trim_end_matches(t)`, with their rules. An empty
`t` gives the text unchanged.

```sushi
fn main() i32:
    println("abxab".trim_matches("ab"))          # x
    println("aaa".trim_matches("aa"))            # a
    println("abab".trim_matches("ab").len())     # 0
    return 0
```

### `.trim_start_chars(string set) -> string`

Removes the characters of `set` at the start of the text, and gives a view of the
receiver (a `peek string`, with the rules of the views of `trim()`). The text is read one
`char` at a time. A `char` is removed when it is equal to a `char` of `set`, and the
removal stops at the first `char` that is not in `set`. The order of `set` has no effect.
An empty `set` gives the text unchanged.

```sushi
fn main() i32:
    println("0042".trim_start_chars("0"))        # 42
    println("baXab".trim_start_chars("ab"))      # Xab
    return 0
```

### `.trim_end_chars(string set) -> string`

Removes the characters of `set` at the end of the text, and gives a view of the
receiver. The rules are the rules of `trim_start_chars`, read from the end.

```sushi
fn main() i32:
    println("4200".trim_end_chars("0"))          # 42
    println("éaé".trim_end_chars("é"))           # éa
    return 0
```

### `.trim_chars(string set) -> string`

Removes the characters of `set` at both ends of the text, and gives a view of the
receiver. It is `trim_start_chars(set)` and then `trim_end_chars(set)`. A set of whole
code points does not cut a character: `"èaé".trim_chars("é")` gives `"èa"`, because `è`
is not in the set, although `è` and `é` start with the same byte.

```sushi
fn main() i32:
    println("/a/b//".trim_chars("/"))            # a/b
    println("baXab".trim_chars("ab"))            # X
    println("abc".trim_chars(""))                # abc
    return 0
```

## Number formatting

### `.to_hex()`, `.to_hex_width(i32 w)`, `.to_bin()`, `.to_bin_width(i32 w)`

These four methods are on each integer type: `u8`, `u16`, `u32`, `u64`, `i8`, `i16`,
`i32` and `i64`. Each one gives a new string.

- `to_hex()` writes the value in base 16, in lower case, with no leading zero. The value
  0 gives `"0"`.
- `to_bin()` writes the value in base 2, with no leading zero.
- `to_hex_width(w)` and `to_bin_width(w)` add leading zeros until the text has `w`
  digits. A value that has more digits than `w` is never cut. A `w` of 0 or less adds no
  zero.
- A signed value gives the two's complement bits of its own width, with no minus sign:
  `(-1 as i8).to_hex()` is `"ff"`, and `(-1).to_hex()` on an `i32` is `"ffffffff"`.

The methods write digits only, with no `0x` or `0b` prefix. For a width with spaces, or
for an alignment, use `pad_left` or `pad_right` on the result.

```sushi
fn main() i32:
    let u8 b = 10
    let i8 m = -1
    let i32 port = 8080
    println(b.to_hex())
    println(b.to_hex_width(2))
    println(m.to_hex())
    println(port.to_hex_width(8))
    println(b.to_bin())
    println(b.to_bin_width(8))
    println(m.to_bin())
    return 0
```

Output:

```text
a
0a
ff
00001f90
1010
00001010
11111111
```

### `.to_fixed(i32 p) -> string`

This method is on `f64` and `f32`. It writes the value with exactly `p` digits after the
point, and gives a new string.

- The value is rounded as C `printf("%.*f")` rounds it. The rounding uses the exact
  binary value, so 2.5 with `p = 0` gives `"2"`, and 0.125 with `p = 2` gives `"0.12"`.
- A `p` of 0 writes no point. A `p` below 0 is the same as 0.
- An `f32` value is first changed to `f64`, with no change to its value. Thus the digits
  show the precision of the `f32`: `0.1` as an `f32` with `p = 10` is `"0.1000000015"`.
- There is no limit on the length: a very large value gives all its integer digits.

For a width with spaces, or for an alignment, use `pad_left` or `pad_right` on the
result.

```sushi
fn main() i32:
    let f64 pi = 3.14159
    let f64 half = 2.5
    let f32 tenth = 0.1
    println(pi.to_fixed(2))
    println(pi.to_fixed(0))
    println(half.to_fixed(0))
    println(tenth.to_fixed(10))
    println("[{pi.to_fixed(3).pad_left(8, " ")}]")
    return 0
```

Output:

```text
3.14
3
2
0.1000000015
[   3.142]
```

### `.to_str_exact() -> string`

This method is on `f64`. It writes the value as a text that `to_f64` reads back to the same
value, bit for bit.

- The method tries 15, 16 and 17 significant digits, as C `printf("%.*g")` writes them, in
  that sequence. It gives the first text that reads back. 17 digits are always sufficient.
- A large or a small value has an exponent: `1e20` gives `"1e+20"`, and `1e-7` gives
  `"1e-07"`. A value with no fraction has no point: `1.0` gives `"1"`.
- An infinity gives `"inf"` or `"-inf"`. Each NaN gives `"nan"`, for each sign and payload.
- `-0.0` gives `"-0"`, so the sign stays.

The float hole (`"{x}"`) writes 6 significant digits, and that text does not always read
back. Use this method when a program writes a float that it, or another program, reads again.

```sushi
fn main() i32:
    let f64 a = 0.1
    let f64 b = 0.2
    let f64 sum = a + b
    let f64 big = 1.0e20
    println(a.to_str_exact())
    println(sum.to_str_exact())
    println(big.to_str_exact())
    println("{sum}")
    return 0
```

Output:

```text
0.1
0.30000000000000004
1e+20
0.3
```

## StringBuilder

`StringBuilder` collects many pieces of text and makes one string at the end. Its home is
[`<collections/string_builder>`](string_builder.md). `use <collections/strings>` gives the
type too, through a `public use`.

## Best Practices

- The methods do not change their receiver. Some answer a new string. Some answer a view
  of the receiver with no copy: `sleft`, `sright`, `get(a, b)`, `trim`, `tleft`, `tright`,
  `strip_prefix`, `strip_suffix`, `split_once` and `rsplit_once`. `chars`, `split`,
  `lines` and `split_whitespace` answer a lazy iterator
- Use `.len()` for character count, `.size()` for byte count
- UTF-8 aware methods: len, sleft, sright, get, find, find_last
- Byte-based methods: size, contains, starts_with, ends_with
- Case conversion is ASCII-only (upper, lower, cap)
- Use `.realise()` or pattern matching to handle Maybe results from find/parse
