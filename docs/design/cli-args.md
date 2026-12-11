# Design: `<cli/args>`, the command-line parser

**Status:** design, approved for planning. FUTURE.md 4.4, first part. `<cli/term>` and
`<cli/log>` are separate designs.

## 1. Intent

Sushi programs read their command line by hand. The one toolchain binary, `slib-info`, has
its own loop (`toolchain/src/slib_info.sushi:1766` at `20b62ba40`): it compares each word,
handles `-h`/`--help`, `--docs` and `--color=WHEN`, takes one path, and prints a help text
that is written by hand. The next tools are larger: `nori` (the package manager) and
`sushic test` have commands and subcommands, flags, options with values, and repeated
options. Each of them would write the same loop again, with small differences in the rules.

`<cli/args>` gives one parser with the GNU rules. A program declares its command line once,
as a table. The parser reads the words, checks them against the table, and gives the
result. The help text and the usage errors come from the same table, so they always agree
with what the parser accepts.

## 2. Goals

- Commands and subcommands, to any depth (`nori registry login`).
- Flags, options with a value, and positionals, at each level.
- Short forms (`-v`) and long forms (`--verbose`).
- The GNU rules of section 4, exactly.
- Checks that the table declares (section 5.3), done by the parser. A bad value is a usage
  error, not a fault in the program.
- A generated `--help` at each level.
- A usage error that tells the user what is wrong, on stderr, with exit code 2.
- `slib-info` uses the module. It is the first user and the proof that the API is good.

## 3. Non-goals and anti-goals

**Non-goals (not now; a later change can add them):**
- Global options after the command (the Cargo/clap rule). The rule now is the Git rule:
  an option belongs to the level that declares it.
- Typed results. Each value is a `string`; a declared check (`integer`) makes a read as a
  number safe.
- An option with an optional value (`--color[=WHEN]`).
- Abbreviations of long names (`--form` for `--format`).
- A value from an environment variable, shell completion scripts, colour in the help text.
- Arguments that are not UTF-8. `main(string[] args)` gives strings; `args_bytes()` stays
  the way to read raw bytes.

**Anti-goals (these make the module a failure, even if it works):**
- The parser changes a value. It never removes quotes, spaces or escapes: the shell did
  that before the program started.
- The parser accepts a word that is not clear. A word that the table does not explain is a
  usage error, never a positional by guess and never ignored.
- A table that needs a long literal for each option. A simple option is one short line.
- A function of the module that stops the process, other than `parse_or_exit`.

## 4. The rules of a command line

The program name is `args[0]`. The parser reads `args[1..]` from left to right.

**Levels.** A command line has the root level, then zero or more command levels. At each
level the words are options and positionals of that level. A word that names a command of
the current level starts the next level, if the current level has commands and the word is
in the position of a command (section 5.2). An option belongs to the level that declares
it: `nori --verbose install foo` is correct; `nori install --verbose foo` is a usage error,
unless `install` also declares `--verbose`.

**Long options.**
- `--name` for a flag.
- `--name value` and `--name=value` for an option with a value. The value can be empty
  (`--name=`).
- `--name=value` for a flag is a usage error.
- The name must be exact. There are no abbreviations.

**Short options.**
- `-n` for a flag. `-abc` is the same as `-a -b -c` when all three are flags.
- `-n value` and `-nvalue` for an option with a value. In a group, the first letter that
  takes a value takes the rest of the word as the value: `-vfx` is `-v -f x` when `f` takes
  a value. If nothing is left of the word, the value is the next word: `-vf x`.
- `-n=value` is not special: for an option `n`, the value is `=value`. This is the POSIX
  rule; GNU `getopt` does the same.

**Values.**
- An option that needs a value always takes the next word, even if the word starts with
  `-` (`--offset -5`). If there is no next word, it is a usage error.

**Special words.**
- `--` ends the options. Each word after it is a positional of the current level, and it
  is never a command.
- A single `-` is a positional (by convention it means stdin or stdout).
- A word that starts with `-`, is not `-` or `--`, and does not name an option of the
  current level is a usage error ("unknown option").

**Order and repetition** (GNU behaviour; the calls of the design author, not ruled by David):
- At one level, options and positionals can mix in each order: `nori install foo -j 4` and
  `nori install -j 4 foo` are the same. This is the GNU permutation.
- The parser fills the positionals of the level in order. When they are full, the next word
  that is not an option must be a command of the level. If the level has no commands, it is
  a usage error ("too many arguments"); if the word is not a command of the level, it is a
  usage error ("unknown command"), and the message lists the commands.
- An option with a value that is given twice, without `.repeat()`, takes the last value
  (`--color never --color always` gives `always`). A script can then add an option to
  change an earlier one. A flag that is given twice, without `.repeat()`, is the same as
  one time.

**Integers.** A value for `.integer()` is an optional `-`, then one or more ASCII digits, and
it fits in `i64`. `+5`, `0x10`, `1_000`, spaces and a value out of the range are usage errors.
`-0` is `0`.

**Help.** `-h` and `--help` exist at each level. They are not in the table, and a table
that declares `help` or `h` is a fault in the program (section 5.4). When the parser finds
one, it stops and gives the help of the current level, even if other words are wrong. The
words before it set the level: `nori install --help` gives the help of `install`.

## 5. The API

### 5.1 Approaches

| | Form | Why it was taken or not |
|---|---|---|
| **A** (taken) | A builder (`Command.new(...).flag(...).option(...)`), and a result that the program reads by name | Short; a method supplies each default; a new check is a new method and changes no caller. A misspelled name is found at the first run (section 5.4) |
| B | A table of struct literals (`Opt(short: ..., long: ..., ...)`) | Sushi has no default field values, so each option must give each field. The table is long, and reads are still by name |
| C | A getopt-style loop, with no table | No table gives no generated help, and 4.4 asks for it |
| D | Handlers as closures, one function for each command | A closure parameter cannot own a `Matches` today (Tier 2 closures). A `match` on the command name is clear |

David took A, with the checks of 5.3 (option B of the values question: declared checks, the
values stay strings).

### 5.2 The table

```sushi
use <cli/args>

fn table() Command:
    return (Command.new("nori", "The Sushi package manager")
        .flag("verbose", "Print more").short('v').repeat()
        .option("color", "WHEN", "Use colour: always, never or auto")
            .choices(from(["always", "never", "auto"])).default("auto")
        .command(Command.new("install", "Install a package")
            .option("jobs", "N", "Parallel jobs").short('j').integer().default("4")
            .option("include", "DIR", "A search directory").short('I').repeat()
            .positional("package", "The package name"))
        .command(Command.new("registry", "Work with a registry")
            .command(Command.new("login", "Log in to a registry")
                .positional("url", "The registry URL"))))
```

A multi-line chain after `return` needs parentheses.

- `Command.new(name, about)`: a level. `name` is the program name at the root, and the
  word that selects the command below the root.
- `.flag(long, help)`: a flag. The long name is the key for reads.
- `.option(long, metavar, help)`: an option with a value. `metavar` is the name of the
  value in the help text (`--jobs N`).
- `.positional(name, help)`: a positional. The positionals are taken in the order of their
  declaration.
- `.command(cmd)`: a command of this level.
- **Modifiers.** Each one changes the flag, option or positional that was declared last:

  | Modifier | On | Effect |
  |---|---|---|
  | `.short(c)` | flag, option | The short form `-c`. `c` is an ASCII letter or digit |
  | `.repeat()` | flag | The flag can occur more than once; `count` gives how many |
  | `.repeat()` | option | The option can occur more than once; `values` gives each value, in order |
  | `.repeat()` | positional | The positional takes all the positionals that are left. It must be the last positional |
  | `.required()` | option | A usage error when the option is not given |
  | `.optional()` | positional | The positional can be absent |
  | `.default(v)` | option, positional | The value when the word is not given. A positional with a default is optional |
  | `.choices(list)` | option, positional | The value must be one of the words in `list` |
  | `.integer()` | option, positional | The value must be a decimal `i64` (an optional `-`, then digits). The default must be one too |

- A positional is required, unless it has `.optional()` or `.default`. A repeated
  positional takes one value or more; with `.optional()` it takes zero or more. A repeated
  positional cannot have a default (fault, 5.4).
- **A level with commands has no optional or repeated positional.** Such a positional
  would take the word of a command, so the table is a fault (5.4). This holds in either
  order of declaration. A required positional before the commands is legal.
- **Commands and positionals at one level.** A level can have both. The positionals of the
  level come first; the first word after them that is not an option is the command. At a
  level with commands, a command must be given: when none is, it is a usage error, and its
  message lists the commands of the level (so `nori` alone tells the user what to type).

The builder methods take their arguments by borrow and copy them, so a caller never writes
`nom` (a probe at `20b62ba40` showed that `.command(Command.new(...))` with a borrowed
`Command` parameter and a `.clone()` inside compiles and runs).

### 5.3 Parse and read

<!-- docs-sweep: skip (fragment: it uses the function table of section 5.2) -->
```sushi
fn main(string[] args) i32:
    let Matches m = table().parse_or_exit(args)
    let i64 loud = m.count("verbose")
    match m.subcommand():
        Maybe.Some(sub) ->
            if (sub.name == "install"):
                println("install {sub.matches.value("package").realise("")}, loud {loud}")
            else:
                println("registry")
        Maybe.None() ->
            println("no command")
    return 0
```

- `parse(args) Matches | ArgsError`: reads the words (`args[0]` is the program name). It
  never prints and never stops the process.
- `parse_or_exit(args) Matches`: calls `parse`. For help it prints the help on stdout and
  exits 0. For a usage error it prints the error on stderr (5.5) and exits 2.
- `ArgsError` is an `error` type with payloads. At least: help asked (with the text and the
  level), and a usage error (with the message and the usage line of the level). **Builder's
  call**: more variants for the kinds of usage error, if a test or a caller needs them.

Reads on a `Matches` (each one is for the level of that `Matches`):

| Read | Gives |
|---|---|
| `flag(name) bool` | true when the flag was given |
| `count(name) i64` | how many times the flag was given (0 when not) |
| `value(name) Maybe@(string)` | the value of an option or a positional; the default when it was not given; `None` when there is no value and no default |
| `values(name) List@(string)` | each value of a repeated option or positional, in order |
| `int(name) Maybe@(i64)` | as `value`, for an option or positional with `.integer()` |
| `subcommand() Maybe@(Subcommand)` | the command that was given, and its own `Matches` |

`Subcommand` has the command name and its `Matches`. **Builder's call:** the exact form (a
struct with two fields, or a tuple), if the struct does not work with the ownership rules.

**The recursive types.** A `Command` holds its commands in a `List@(Command)`. The probe of
5.2 showed that this compiles and runs, and that a chain of `nom self` methods that return
`self` works. A `Matches` can hold the `Matches` of its command the same way (a list with
zero or one item, behind the public `subcommand()`). If a recursive type gives a compiler
fault, a flat store (one list of levels, with an index to the parent) is the fallback; it
needs no compiler change.

### 5.4 Faults in the program

A fault in the table, or a read that does not agree with the table, is a fault in the
program, not an error of the user. It stops the program with `assert` (RE2026) and a
message that names the problem. The program finds it at its first run. These are faults:

- Two flags, options or positionals with the same long name at one level, or the same short
  letter; a name `help` or a short `h`.
- A modifier with nothing to change, or on a kind that it does not apply to (`.short` on a
  positional, `.integer` on a flag).
- A `default` that is not in the `choices`, or that is not an integer when `.integer()` is
  set.
- A positional after a repeated positional; a required positional after an optional one.
- An optional, defaulted or repeated positional at a level that has commands (the message
  names the level and the positional).
- A read with a name that the level does not declare, or a read of the wrong kind
  (`flag` on an option, `int` on an option without `.integer()`).
- Two commands with the same name at one level.

**Builder's call:** check the table when it is built (in each builder method) or once at the
start of `parse`. The message must name the level and the item in each case.

### 5.5 What the user sees

A usage error, on stderr, exit code 2:

```
nori install: unknown option: --verbos
usage: nori install [-j N] [-I DIR]... <package>
Try 'nori install --help' for more information.
```

The help, on stdout, exit code 0:

```
Install a package

usage: nori install [-j N] [-I DIR]... <package>

Arguments:
  <package>         The package name

Options:
  -j, --jobs N      Parallel jobs (an integer, default: 4)
  -I, --include DIR A search directory (can repeat)
  -h, --help        Print this help
```

At a level with commands, a `Commands:` part lists each command and its `about` text. The
help never wraps lines.

The usage line has this form. The tests of the module set it exactly; nothing else does.

| Item | Form |
|---|---|
| a flag | `[-v]`, or `[--verbose]` when it has no short form; `[-v]...` with `.repeat()` |
| an option | `[-j N]` or `[--jobs N]`; `-j N` with no brackets when `.required()`; `...` after it with `.repeat()` |
| a positional | `<package>`; `[<package>]` when optional or with a default; `<file>...` with `.repeat()` |
| the commands of a level | `<command>` at the end |

The usage error messages are short and say which word is wrong: `unknown option: --x`,
`unknown command: x`, `too many arguments: x`, `missing value for --jobs`,
`missing argument: <package>`, `missing option: --name`, `--jobs needs an integer: x`,
`--color must be one of always, never, auto: x`, `--verbose takes no value`.
**Builder's call:** the exact words, in this form.

`parse_or_exit` makes sure that the text is written before the process stops (a flush of the
stream, if `exit` does not do it). **Builder's call:** the column width, and the words for the notes
in parentheses, if the form above is kept.

## 6. The first user: `slib-info`

`slib-info` changes to use `<cli/args>`: `--docs` becomes a flag, `--color` an option with
`.choices` and the default `auto`, the path a positional.

- Its `--help` text becomes the generated text. The Python fallback in `sushic --lib-info`
  prints only the report, not the help (`toolchain/README.md`: "The tool answers `--help`
  on its own"), so no gate compares the help.
- `--color WHEN` (a separate word) becomes correct; today only `--color=WHEN` is. This is
  the GNU rule, and `sushic` passes `--color=WHEN` (one word), so nothing breaks.
- The texts of the usage errors change to the form of 5.5. No test reads them today (a grep
  of `tests/` for the current texts at `20b62ba40` finds nothing; the runner gates compare
  report lines only). The exit codes stay: 0 for a report or the help, 2 for a usage
  error or a read error.
- The colour decision (`want_colour`) stays in `slib-info` until `<cli/term>` exists (done: slib-info uses `<cli/term>`).

## 7. Constraints

- Sushi source: `sushi_lang/sushi_stdlib/src_sushi/cli/args.sushi`, registered in
  `semantics/stdlib_registry.py:SOURCE_STDLIB_MODULES` and
  `backend/stdlib_linker.py:_virtual_units`, as every source module.
  Read `docs/agents/stdlib.md` and `docs/agents/language-rules.md` first.
- No new Python generator and no compiler change. If the module needs a compiler change,
  stop and report it.
- Tests first, under `tests/stdlib/cli/args/`. Each GNU rule of section 4 and each check of
  5.3 has a test; each fault of 5.4 has a `test_` that expects RE2026 at run time.
- A page `docs/stdlib/cli/args.md`, and doc blocks on each public item, with examples that
  the docs sweep compiles.
- The work is in its own worktree (`.worktrees/cli-args`, branch `feat/cli-args`). The perk
  work (`feat/perks`, `.worktrees/perks`) is not touched. The only shared files are the two
  registries; a conflict there is a few lines.
- The text is ASD-STE100.

## 8. Left to the builder

The points marked **Builder's call** above, and:
- The private representation of the table and of `Matches` (lists, maps, an index).
- The order of the tasks, and how many commits.
- The names of private functions.
