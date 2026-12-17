# Term

The terminal: colour, the size of the window, the width of text on the screen, and its
grapheme clusters.

## Import

```sushi
use <cli/term>
```

## Overview

`cli/term` is a **Sushi-source** standard-library module: it ships as bundled `.sushi`
source, and the compiler merges it as a compilation unit when you import it.

The module has three parts:

- `Term` is one output stream. It makes the colour decision one time, and it gives the size
  of the window now.
- `Style` and `Colour` describe how a text looks. `Term.paint` puts the codes of a style
  around a text when colour is on.
- `graphemes`, `width`, `width_cjk`, `visible_width`, `truncate`, `truncate_with`,
  `pad_right` and `pad_left` measure and cut text by the columns that it takes on the
  screen, not by its bytes or its characters.

```sushi
use <cli/term>

fn main() i32:
    let Term out = Term.stdout("auto")
    let i64 cols = out.width().realise(80)
    let Style warn = Style.new().bold().fg(Colour.Yellow)
    println("{out.paint(warn, "warning")}: {truncate_with("a long message", cols - 9, "…")}")
    println("{pad_right("日本", 6)}|")
    return 0
```

The first line prints `warning: a long message`, painted when stdout is a terminal. The
second line prints `日本  |`: each of the two characters takes two columns.

## `Term`

| Member | Gives | Meaning |
|---|---|---|
| `Term.stdout(string choice)` | `Term` | The term of stdout. `choice` is `always`, `never` or `auto`. |
| `Term.stderr(string choice)` | `Term` | The same, for stderr. |
| `Term.plain()` | `Term` | Colour is off. It reads no environment. The size is `None`. |
| `Term.forced()` | `Term` | Colour is on. It reads no environment. The size is `None`. |
| `t.colour()` | `bool` | The colour decision. |
| `t.width()`, `t.height()` | `Maybe@(i64)` | The size of the terminal now, in columns and rows. |
| `t.size()` | `Maybe@((i64, i64))` | The width and the height with one read, in this order: `(columns, rows)`. |
| `t.paint(Style s, string text)` | `string` | `text` with the codes of `s` when colour is on; `text` when it is off. |

`Term` is opaque. Use `Term.plain()` for output that must never have codes, and
`Term.forced()` to make painted text for a file or a test.

### The colour decision

`always` gives colour. `never` gives no colour. `auto` reads, in this order, and the first
rung that matches decides:

1. `NO_COLOR` is set (to any value, the empty value included): no colour.
2. `CLICOLOR_FORCE` is set and is not `0`: colour.
3. `TERM` is `dumb`: no colour.
4. The stream is a terminal (`isatty`): colour.
5. Otherwise: no colour.

The decision is made one time, when the `Term` is made. A `choice` that is not one of the
three words is a fault in the program: it stops the program with RE2026, and the message
names the value. The words are lower case, so `"AUTO"` is a fault. A program usually gets
the word from a `<cli/args>` option with `.choices(from(["always", "never", "auto"]))`, so a
bad value is a bug in the program, not an error of the user.

### The size

`width()` and `height()` call `ioctl(TIOCGWINSZ)` at each call, so they give the size now,
also after the user changes the window. They give `None` when the stream is not a terminal,
when the call fails, when the terminal gives 0, and for `Term.plain()` and `Term.forced()`.
`COLUMNS` and `LINES` are not read: they are often stale or not exported. The program
chooses the fallback: `t.width().realise(80)`.

`size()` gives the two values with one `ioctl`, in this order: `(columns, rows)`. It gives
`None` in the same cases, and also when the terminal gives 0 for only one of the two values.
Use it when you need the two values: the two values then come from the same read.

```sushi
use <cli/term>

fn main() i32:
    let (i64 cols, i64 rows) = Term.stdout("auto").size().realise((80, 24))
    println("{cols}x{rows}")
    return 0
```

## `Style` and `Colour`

```sushi
use <cli/term>

fn main() i32:
    let Style head = Style.new().bold().underline()
    let Style warn = Style.new().fg(Colour.Yellow).bg(Colour.Index(236))
    let Style brand = Style.new().fg(Colour.Rgb(255, 128, 0)).italic()
    let Term t = Term.stdout("auto")
    println(t.paint(head, "Title"))
    println(t.paint(warn, "warning"))
    println(t.paint(brand, "Sushi"))
    return 0
```

- `Style.new()` is the empty style. With `use <default>`, `Style.default()` gives the
  same empty style. The modifiers are `.fg(Colour)`, `.bg(Colour)`,
  `.bold()`, `.dim()`, `.italic()`, `.underline()` and `.inverse()`. Each gives the style
  back, so they chain. A second `.fg` replaces the first, and so does a second `.bg`.
- `Colour` is an enum: the 16 named colours `Black`, `Red`, `Green`, `Yellow`, `Blue`,
  `Magenta`, `Cyan`, `White`, `BrightBlack`, `BrightRed`, `BrightGreen`, `BrightYellow`,
  `BrightBlue`, `BrightMagenta`, `BrightCyan` and `BrightWhite`; `Index(u8)` for the
  256-colour palette; `Rgb(u8, u8, u8)` for a 24-bit colour.
- A `Style` does not know about a stream. Only `Term.paint` decides if the codes go out.

### The codes (SGR)

`paint` writes `ESC [ p1 ; p2 ; ... m`, then the text, then `ESC [ 0 m`. The empty style
writes the text only. The parameters come in the order of this table:

| Part | Parameter |
|---|---|
| bold, dim, italic, underline, inverse | `1`, `2`, `3`, `4`, `7` |
| fg: named / bright named | `30`-`37` / `90`-`97` |
| bg: named / bright named | `40`-`47` / `100`-`107` |
| fg / bg: `Index(n)` | `38;5;n` / `48;5;n` |
| fg / bg: `Rgb(r, g, b)` | `38;2;r;g;b` / `48;2;r;g;b` |

So `Style.new().bold().underline().fg(Colour.Red)` gives `ESC[1;4;31m`, and
`Style.new().fg(Colour.BrightCyan).bg(Colour.Blue)` gives `ESC[96;44m`.

## Width and graphemes

| Function | Gives | Meaning |
|---|---|---|
| `graphemes(string text)` | `Iterator@(string)` | The extended grapheme clusters of `text` (UAX #29), in order. |
| `width(string text)` | `i64` | The columns that `text` takes. |
| `width_cjk(string text)` | `i64` | The same, but an East Asian Ambiguous character takes 2. |
| `visible_width(string text)` | `i64` | `width` of `text` without its escape sequences. |
| `truncate(string text, i64 cols)` | `string` | The longest start of `text` that fits in `cols`. |
| `truncate_with(string text, i64 cols, string tail)` | `string` | The same, with `tail` (for example `"…"`) at the cut when text was cut. The result, with `tail`, fits in `cols`. |
| `pad_right(string text, i64 cols)`, `pad_left(string text, i64 cols)` | `string` | `text` with spaces after it (or before it) up to `cols`. A text that is already as wide or wider comes back the same. |

A grapheme cluster is what a reader sees as one character: a letter with its accents, an
emoji with its modifiers, a flag, or `\r\n`. An empty text gives no cluster and has width 0.

```sushi
use <cli/term>

fn main() i32:
    foreach(g in graphemes("e\u0301🇸🇮")):
        println("[{g}] {width(g)}")
    println(truncate("a日本", 2))
    println(pad_left("ab", 4))
    return 0
```

This prints `[é] 1`, `[🇸🇮] 2`, `a` and `  ab`.

### The width of one grapheme cluster

- A cluster with a control character (Cc) takes 0. (A tab, a new line and ESC are Cc.)
- A Regional Indicator pair (a flag) takes 2.
- A cluster with U+FE0F (the emoji presentation selector) after a code point with the
  `Emoji` property takes 2. So a keycap (`1` U+FE0F U+20E3) takes 2.
- A cluster with U+FE0E (the text presentation selector) takes 1.
- Otherwise the cluster takes the width of its first code point that is not a Prepend
  character. A cluster of Prepend characters only takes the width of its first one:
  - 0 for a combining mark (Mn, Me), a format character (Cf, but U+00AD soft hyphen is 1),
    U+200B, and Hangul Jungseong and Jongseong (U+1160-U+11FF);
  - 2 for East Asian Wide (W) and Fullwidth (F), and for `Emoji_Presentation`;
  - 2 for East Asian Ambiguous (A) in `width_cjk`, 1 in `width`;
  - 1 for all other code points.
- The width of a text is the sum of the widths of its clusters.

### Escape sequences

`visible_width`, `truncate`, `truncate_with`, `pad_left` and `pad_right` skip escape
sequences. These forms take 0 columns:

- CSI: `ESC [`, the parameters, and a final byte from `0x40` to `0x7E`.
- OSC: `ESC ]`, ended by BEL or `ESC \`. Hyperlinks use it.
- Any other form: ESC, zero or more intermediate bytes from `0x20` to `0x2F`, and one final
  character. So `ESC x` and `ESC ( B`.

A sequence with no end (a lone ESC at the end, `ESC [` with no final byte, an OSC with no
BEL or `ESC \`) takes 0 columns up to the end of the text. `width` does not skip escape
sequences: ESC is a control character and takes 0, but the bytes after it are counted.

### Truncation and padding

- The four functions measure with `visible_width`, so painted text pads and cuts correctly.
- The built-in `string.pad_left(n, fill)` counts code points. The free `pad_left(text, cols)`
  of `<cli/term>` counts screen columns.
- A cut never splits a grapheme cluster. When a wide cluster does not fit at the edge, the
  result is one column short; a pad after it fills that column:
  `pad_right(truncate("a日本", 2), 2)` is `"a "`.
- `truncate` keeps every escape sequence of `text`, also those after the cut, so a reset at
  the end of a painted text stays in the result.
- `truncate_with` puts `tail` at the cut, before the escape sequences that are kept after
  the cut. So the tail has the style that is open at the cut, and the reset still ends the
  text: `ESC[1mabc…ESC[0m`.
- A text that fits comes back the same, with no tail.
- A cluster of width 0 at the start of the text fits in 0 columns, so `truncate(text, 0)`
  keeps it.
- `cols` less than 0 is the same as 0. A `tail` wider than `cols` gives the start of `tail`
  that fits: `truncate_with("日本", 1, "…")` is `"…"`.

## The Unicode data

The data comes from a unit that is generated from the Unicode Character Database by
`toolchain/bin/unicode-tables` (see `toolchain/README.md`). Only `<cli/term>` uses that
unit. The function `unicode_version` gives the version of Unicode of the table:

```sushi
use <cli/term>

fn main() i32:
    println(unicode_version())
    return 0
```

This prints `18.0.0`.

## Known limits

- **A painted text inside another painted text.** `paint` ends its text with `ESC [ 0 m`,
  which ends all styles. So the outer style stops at the reset of the inner text. Paint the
  parts one after the other instead.
- **Control characters.** Each control character (Cc) takes 0 columns. But on a terminal,
  a tab moves to the next tab stop, a backspace moves one column left, and CR moves to
  column 0. So a text that you measure, truncate or pad must not contain them.
- **A clone of the iterator of `graphemes`.** The iterator walks a value that holds the
  data of the table, so `it.clone()` stops the program with RE2027. Call `graphemes` a
  second time instead.
- **Very large texts.** A text of 2 GiB or more is not supported.

Back to the [Command line](index.md).
