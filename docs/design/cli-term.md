# Design: `<cli/term>`, the terminal module

**Status:** implemented on feat/cli-term, 2026-12-11. FUTURE.md 4.4, second part. `<cli/args>` is done
(`docs/design/cli-args.md`). `<cli/log>` is a separate design.

## 1. Intent

A Sushi program that prints to a terminal does three things by hand today.

- **Colour.** `slib-info` has its own escape constants (`ESC_BOLD`, `ESC_CYAN`, ...) and
  its own colour decision, `want_colour` (`toolchain/src/slib_info.sushi` at `675787be6`).
  The next tools, `nori` and `sushic test`, need the same thing.
- **The size of the terminal.** No program can read it. The FFI accepts a `ptr` in the
  `...` position of a variadic extern, so `ioctl(fd, TIOCGWINSZ, ptr)` works. A probe on
  darwin arm64 under a pseudo-terminal of 42 x 137 printed `rc=0 rows=42 cols=137`.
- **The width of text on the screen.** `string.len()` counts code points. A CJK character
  and most emoji take two columns, a combining mark takes none, and an escape sequence
  takes none. So a table of results with CJK text or with colour does not align.

`<cli/term>` gives one place for these three things. The width is the hard part: no
standard library of Python, Go, Java, Swift or Rust has it. Each language uses an outside
library with a table that a script generates from the Unicode data files (Rust:
`unicode-width` and `unicode-segmentation`; Go: `go-runewidth` and `uniseg`; Python:
`wcwidth`). Sushi does the same, but the table is a part of the language, and a Sushi
program generates it.

## 2. Goals

- A `Term` value for each output stream. It holds the colour decision and reads the size.
- A `Style` value (colours and attributes) that a `Term` paints on text.
- One colour decision, the five-rung ladder that `slib-info` uses now.
- The terminal size, on darwin and Linux.
- The width of text in screen columns, with grapheme clusters (UAX #29) from the start.
- Graphemes as an iterator, truncation to N columns and padding to N columns.
- A generator, written in Sushi in `toolchain/`, that makes the Unicode table from the
  Unicode data files.
- `slib-info` uses the module. It is the first user.

## 3. Non-goals and anti-goals

**Non-goals (not now; a later change can add them):**
- Input: raw mode, single keys, `termios`.
- Cursor movement, clearing the screen, a progress line that redraws itself.
- Wrapping text to N columns (word breaks need UAX #14).
- Windows consoles.
- A reduction of an RGB colour to 256 or 16 colours for a terminal that cannot show it.
- Colour in the help text of `<cli/args>`. A later change can use `<cli/term>` for it.
- One global colour switch. A program gives a `Term` to the code that prints.
- Unicode data that a program loads at run time, or a table shipped as a separate package.
  `TODO.md` records this idea (data packages).

**Anti-goals (these make the module a failure, even if it works):**
- A program that prints escape codes into a file or a pipe when the user did not ask for
  them.
- A width that cuts a grapheme in two (an emoji with its modifier, a flag, a letter with its
  accent).
- A result that is different on macOS and on Linux for the same text.
- A table that someone edits by hand.

## 4. Approaches

### 4.1 Where the colour decision lives

- **A. One global switch.** `"x".red()` paints, and the module reads one switch. Go's
  `fatih/color` and Rust's `colored` work like this. It is short to write. But the codes go
  into the string before `println` or `eprintln` chooses the stream, so `tool > out.txt`
  cannot have plain stdout and coloured stderr. It is also hidden, mutable state.
- **B. An explicit `Term` value for each stream (taken).** The value holds the decision and
  paints. Go's lipgloss and Rust's `console` (`Term::stdout()`) work like this. The decision
  and the destination are the same thing, and the size belongs to the same value. A library
  that prints takes a `Term` parameter.
- A middle way (two module-level values) was considered and dropped: it keeps the hidden
  state.

### 4.2 Where the width comes from

- **libc `wcwidth`.** No table, but the result depends on the locale and on the libc: macOS
  and glibc do not agree. This breaks the anti-goal "the same result on macOS and Linux".
  Dropped.
- **Code points only, no table.** Wrong for CJK and emoji. Dropped.
- **A generated table (taken).** The same result on each platform, and the Unicode version
  is ours to choose.

### 4.3 Who generates the table

- **A Python script** (Rust's `unicode-width` does this). The fastest to write. Dropped:
  it is one more Python tool on the path to self-hosting.
- **A Sushi program in `toolchain/` (taken).** It uses `<io/fs>`, `<cli/args>` and string
  parsing, so it is real use of the stdlib. Fixtures test it. A language gap that blocks it
  blocks the table: that is a finding, not a failure.
- Data read at run time was dropped (no system copy of these tables exists), and a table
  made inside the compiler was dropped (Sushi does not run code at compile time).

## 5. The API

The names below are the decided names. The exact Sushi spelling (a `nom self` receiver, a
`Maybe` return) follows `docs/agents/language-rules.md`.

### 5.1 `Term`

```sushi
let Term out = Term.stdout(m.value("color").realise("auto"))
let Term err = Term.stderr("auto")
if (out.colour()):
    ...
let i64 cols = out.width().realise(80)
println(out.paint(Style.new().bold().fg(Colour.Yellow), "warning"))
```

| Member | Gives | Meaning |
|---|---|---|
| `Term.stdout(string choice)` | `Term` | The term of stdout. `choice` is `always`, `never` or `auto`. |
| `Term.stderr(string choice)` | `Term` | The same, for stderr. |
| `Term.plain()` | `Term` | Colour is off. It reads no environment. The size is `None`. |
| `Term.forced()` | `Term` | Colour is on. It reads no environment. The size is `None`. |
| `t.colour()` | `bool` | The colour decision. |
| `t.width()`, `t.height()` | `Maybe@(i64)` | The size of the terminal now, in columns and rows. |
| `t.paint(Style s, string text)` | `string` | `text` with the codes of `s` when colour is on; `text` when it is off. |

**The colour decision.** `always` gives colour. `never` gives no colour. `auto` reads, in
this order, and the first rung that matches decides:

1. `NO_COLOR` is set (to any value, the empty value included): no colour.
2. `CLICOLOR_FORCE` is set and is not `0`: colour.
3. `TERM` is `dumb`: no colour.
4. The stream is a terminal (`isatty`): colour.
5. Otherwise: no colour.

The decision is made once, when the `Term` is made. A `choice` that is not one of the three
words is a fault in the program: RE2026, with a message that names the value. (A program
gets the value from a `<cli/args>` option with `.choices`, so a bad value is a bug.)

**The size.** `width()` and `height()` call `ioctl(fd, TIOCGWINSZ, ptr)` at each call, so
they give the size now, also after the user changes the window. They give `None` when the
stream is not a terminal, the call fails or the value is 0 (a pseudo-terminal with no size
set gives 0), and for `Term.plain()` and `Term.forced()`.
`COLUMNS` and `LINES` are not read: they are often stale or not exported. The program
chooses the fallback (`.realise(80)`). The request number comes from the platform unit:
`0x40087468` on darwin, `0x5413` on Linux. The `winsize` record is four `u16` values: rows,
columns, x pixels, y pixels.

### 5.2 `Style` and `Colour`

```sushi
let Style head = Style.new().bold().underline()
let Style warn = Style.new().fg(Colour.Yellow).bg(Colour.Index(236))
let Style brand = Style.new().fg(Colour.Rgb(255, 128, 0)).italic()
```

- `Style.new()` is the empty style. Modifiers: `.fg(Colour)`, `.bg(Colour)`, `.bold()`,
  `.dim()`, `.italic()`, `.underline()`, `.inverse()`. A second `.fg` replaces the first.
- `Colour` is an enum: the 16 named colours `Black`, `Red`, `Green`, `Yellow`, `Blue`,
  `Magenta`, `Cyan`, `White` and `BrightBlack` ... `BrightWhite`; `Index(u8)` for the
  256-colour palette; `Rgb(u8, u8, u8)`.
- A `Style` does not know about any stream. Only `Term.paint` decides if the codes go out.

**The codes (SGR).** `paint` writes `ESC [ p1 ; p2 ; ... m`, then the text, then
`ESC [ 0 m`. An empty style writes the text only. The parameters, in this order:

| Part | Parameter |
|---|---|
| bold, dim, italic, underline, inverse | `1`, `2`, `3`, `4`, `7` |
| fg: named / bright named | `30`-`37` / `90`-`97` |
| bg: named / bright named | `40`-`47` / `100`-`107` |
| fg / bg: `Index(n)` | `38;5;n` / `48;5;n` |
| fg / bg: `Rgb(r, g, b)` | `38;2;r;g;b` / `48;2;r;g;b` |

A painted text inside another painted text ends the outer style at its reset. This is a
known limit, as in most of these libraries; the docs say so.

### 5.3 Width and graphemes

| Function | Gives | Meaning |
|---|---|---|
| `graphemes(string text)` | `Iterator@(string)` | The extended grapheme clusters of `text` (UAX #29), in order. |
| `width(string text)` | `i64` | The columns that `text` takes. |
| `width_cjk(string text)` | `i64` | The same, but an East Asian Ambiguous character takes 2. |
| `visible_width(string text)` | `i64` | `width` of `text` without its escape sequences. |
| `truncate(string text, i64 cols)` | `string` | The longest start of `text` that fits in `cols`. |
| `truncate_with(string text, i64 cols, string tail)` | `string` | The same, with `tail` (for example `"…"`) at the end when text was cut. The result, with `tail`, fits in `cols`. |
| `pad_right(string text, i64 cols)`, `pad_left(string text, i64 cols)` | `string` | `text` with spaces after it (or before it) up to `cols`. A text that is already wider comes back the same. |

**The width of one grapheme cluster:**
- A cluster with a control character (Cc) takes 0. (A tab, a new line and ESC are Cc.)
- A Regional Indicator pair (a flag) takes 2.
- A cluster with U+FE0F (the emoji presentation selector) after a code point with the
  `Emoji` property takes 2. So a keycap (`1` U+FE0F U+20E3) takes 2.
- A cluster with U+FE0E (the text presentation selector) takes 1.
- Otherwise the cluster takes the width of its first code point that is not a Prepend
  character (GB9b). A cluster of Prepend characters only takes the width of its first one:
  - 0 for a combining mark (Mn, Me), a format character (Cf, but U+00AD soft hyphen is 1),
    U+200B, and Hangul Jungseong and Jongseong (U+1160-U+11FF);
  - 2 for East Asian Wide (W) and Fullwidth (F), and for `Emoji_Presentation`;
  - 2 for East Asian Ambiguous (A) in `width_cjk`, 1 in `width`;
  - 1 for all other code points.
- The width of a text is the sum of the widths of its clusters.

**Escape sequences** (for `visible_width`, `truncate`, `truncate_with`, `pad_left` and
`pad_right`): CSI (`ESC [`, parameters, a final byte `0x40`-`0x7E`), OSC (`ESC ]`, ended by
BEL or `ESC \`; hyperlinks use it) and any other form as ECMA-35 gives it: ESC, zero or more
intermediate bytes `0x20`-`0x2F`, and one final character (so the two-byte `ESC x`, and also
`ESC ( B`). They take 0 columns. A sequence with no end (a lone ESC at the end, `ESC [` with
no final byte, an OSC with no BEL or `ESC \`) takes 0 columns up to the end of the text.

**Truncation and padding:**
- They measure with `visible_width`, so painted text pads and cuts correctly.
- A cut never splits a grapheme cluster. When a wide cluster does not fit at the edge, the
  result is one column short; a pad after it fills that column.
- `truncate` keeps every escape sequence of `text`, also those after the cut, so a reset at
  the end of a painted text stays in the result.
- `truncate_with` puts `tail` at the cut, before the escape sequences that are kept after
  the cut (`ESC[1mabc…ESC[0m`). So the tail has the style that is open at the cut, and the
  reset still ends the text.
- A cluster of width 0 at the start of the text fits in 0 columns, so `truncate(text, 0)`
  keeps it.
- `cols` less than 0 is the same as 0. A `tail` wider than `cols` gives the start of `tail`
  that fits.
- A text of 2 GiB or more is not supported.

## 6. The Unicode table

### 6.1 The inputs

One Unicode version, the latest release when the table is generated. The generator reads
these files of that version from a directory that the user gives:

- `EastAsianWidth.txt` (W, F, A)
- `DerivedGeneralCategory.txt` (Mn, Me, Cf, Cc)
- `emoji/emoji-data.txt` (`Emoji`, `Emoji_Presentation`, `Extended_Pictographic`)
- `auxiliary/GraphemeBreakProperty.txt` (the break classes)
- `DerivedCoreProperties.txt` (`InCB`, for rule GB9c)
- `auxiliary/GraphemeBreakTest.txt` (the official test cases)

The full files are not committed. The fixtures of the generator use small extracts, made by
hand in the format of the real files, committed beside the fixtures.

### 6.2 The generator

- `toolchain/src/unicode_tables.sushi`, built by `toolchain/build.py` as `unicode-tables`.
  Its command line uses `<cli/args>`: the input directory and the output directory.
- It writes two files:
  - the table unit of the stdlib (6.3);
  - a fixture that holds every case of `GraphemeBreakTest.txt` and checks `graphemes`.
- The output is deterministic: the same inputs give the same bytes.
- All six inputs must have one Unicode version. The first line of a file is
  `# <Name>-<version>.txt`, where `<Name>` is the base name of the file. The first line of
  `emoji-data.txt` has no version, so the generator reads its line `# Version: <version>`.
  A file with no version line, or two files with different versions, is an error (exit 2).
  The header of the fixture names the version.
- The parsing code that fixtures must reach goes in a stdlib unit under
  `src_sushi/toolchain/` (the rule of `toolchain/README.md`), and the program stays thin.

### 6.3 The generated table

- One stdlib source file, separate from `cli/term.sushi`. Only `<cli/term>` imports it. It
  is a separate unit so that a later data package can replace exactly this file.
- `const` arrays of sorted, merged code-point ranges, one set for each property, and a
  `const string` with the Unicode version. A lookup is a binary search.
- The file header says that it is generated, by which tool, from which version, and that no
  one edits it by hand. It also records the SHA-256 of each input file and the SHA-256 of the
  body of the file (all the lines after the header).
- **The gate against hand edits:** a pytest test reads the generated file as text, computes
  the SHA-256 of its body and compares it with the header. It does not run the compiler. A
  hand edit fails CI. A new Unicode version is a run of the generator by hand, with the new
  files; CI does not download them.
- Hangul LV and LVT syllables are computed from the code point (U+AC00 + n * 28), not
  listed.

**The cost.** The table has about 3,000 merged ranges, much more than any `const` array in
the stdlib today (`<crypto/sha2>` has 80 elements at most). The first task is a measured
prototype: generate the full table and measure, against a program that does not import
`<cli/term>`:
- the added compile time of a program that imports `<cli/term>` (cold cache): at most 2 s;
- the added size of the binary: at most 200 KB;
- `width` on 1 MB of mixed text (ASCII, CJK, emoji): at most 100 ms.

If the `const` arrays pass these limits, they stay. If they do not, the table uses a packed
form (for example the ranges as a `const string`, decoded in the lookup). No compiler task
goes on the critical path of this module. A lookup for each code point never copies a whole
array. ASCII (below U+0300 for width, with the Cc rule) takes a fast path with no lookup.

**#1487.** The code generator copied a `const` array at each read in a loop. Since #1512
it reads a part of a constant in place, and an open slice of an imported constant
(`WIDE_LO[0..]`) is a view of the read-only global with no copy. The table code reads the
constants in place (#1508).

## 7. The first user: `slib-info`

- `want_colour` goes away. `run_tool` makes `Term.stdout(colour)` and gives it to the
  report.
- The `ESC_*` constants become `Style` values, and each coloured print uses `t.paint`.
- The report output, byte for byte, and the exit codes do not change, for `--color=never`
  and for `--color=always`. (The SGR codes of 5.2 must give the same bytes as the constants
  of today; a check before the change confirms this.)
- The Python side keeps its own ladder (`internals/styling.py:should_colour`).
  `toolchain/README.md` already says that the two must stay one ladder.

## 8. Constraints

- The module is Sushi source in `sushi_lang/sushi_stdlib/src_sushi/cli/`, registered in
  `stdlib_registry.py:SOURCE_STDLIB_MODULES` and `stdlib_linker.py:_virtual_units`.
- The FFI (`isatty`, `ioctl`, `malloc`, `free`) stays inside the module. No `ptr` in a
  public signature (CE5008).
- `TIOCGWINSZ` lives in the platform units (`_platform/darwin_arm64.sushi`,
  `_platform/linux_x86_64.sushi`).
- Fixtures have no terminal: `is_terminal` is false and the size is `None`. Fixtures use
  `Term.plain()`, `Term.forced()` and `TEST_ENV` for the ladder.
- No leak: every fixture that does not trap carries `EXPECT_NO_LEAKS: true`.
- The dead-code gate: every function of the module and of the generator is reached.
- All prose is in ASD-STE100.

## 9. Left to the builder

- The name of the table unit and of the `toolchain/` stdlib unit.
- The layout of the range arrays (one array of starts and one of ends, or one packed
  array, or the packed form of 6.3), as long as the lookup is a binary search.
- How `graphemes` holds its state.
- The order of the work, and the split into tasks.
