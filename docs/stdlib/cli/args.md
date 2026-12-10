# Args

A command-line parser with commands, subcommands, flags, options and positionals.

## Import

```sushi
use <cli/args>
```

## Overview

`cli/args` is a **Sushi-source** standard-library module: it ships as bundled `.sushi`
source, and the compiler merges it as a compilation unit when you import it.

A program declares its command line once, as a table (a `Command`). `parse` reads the words,
checks them against the table, and gives a `Matches` that the program reads by name, or an
`ArgsError`. The help text and the usage errors come from the same table, so they always
agree with what the parser accepts. `parse_or_exit` prints and stops the program for you.

## The rules of a command line

The program name is `args[0]`. The parser reads the other words from left to right. These
are the GNU rules.

- A command line has the root level, then zero or more command levels. A word that names a
  command of the current level starts the next level. An option belongs to the level that
  declares it: `nori --verbose install foo` is correct, and `nori install --verbose foo`
  is a usage error unless `install` declares `--verbose`.
- `--name` is a flag. `--name value` and `--name=value` give a value to an option. `-n`,
  `-abc` (the same as `-a -b -c`), `-n value` and `-nvalue` are the short forms. In a group,
  the first option that takes a value takes the rest of the word.
- An option that needs a value takes the next word, also when it starts with `-`
  (`--offset -5`).
- `--` ends the options. Each word after it is a positional, never a command. A single `-`
  is a positional.
- A word that starts with `-` and names no option of the level is a usage error.
- Options and positionals can mix. An option with a value that is given twice, without
  `repeat`, keeps the last value.
- `-h` and `--help` exist at each level. A help word wins over a wrong word that comes
  before it, and the words before it set the level: `nori install --bogus --help` gives the
  help of `install`.

## The table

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

fn main() i32:
    let Command t = table()
    println(t.parse(from(["nori", "install", "x"])).is_ok())
    return 0
```

This prints `true`.

A multi-line chain after `return` needs parentheses. `Command.new(name, about)` makes a level;
`flag(long, help)`, `option(long, metavar, help)` and `positional(name, help)` declare the
items; `command(cmd)` adds a command. A modifier changes the item that was declared last.

| Modifier | On | Effect |
|---|---|---|
| `.short(c)` | flag, option | The short form `-c`. `c` is an ASCII letter or digit |
| `.repeat()` | flag | The flag can occur more than once; `count` gives how many |
| `.repeat()` | option | The option can occur more than once; `values` gives each value, in order |
| `.repeat()` | positional | The positional takes all the positionals that are left. It must be the last |
| `.required()` | option | A usage error when the option is not given |
| `.optional()` | positional | The positional can be absent |
| `.default(v)` | option, positional | The value when the word is not given. A positional with a default is optional |
| `.choices(list)` | option, positional | The value must be one of the words in `list` |
| `.integer()` | option, positional | The value must be a decimal `i64`. The default must be one too |

A positional is required, unless it has `optional` or a default. A level can have both
positionals and commands: the positionals come first, and the first word after them that is
not an option is the command. At a level with commands, a command must be given, and a
positional of the level must be required: `.optional()`, a default or `.repeat()` on a
positional of a level with commands is a fault.

## Parse and read

`parse(args)` gives `Matches | ArgsError` and never prints. `parse_or_exit(args)` gives
`Matches`. For help it writes the help to stdout and stops with 0. For a usage error it writes
the error to stderr and stops with 2. The text is written before the program stops.

| Read | Gives |
|---|---|
| `flag(name) bool` | true when the flag was given |
| `count(name) i64` | how many times the flag was given |
| `value(name) Maybe@(string)` | the value of an option or positional; the default when it was not given |
| `values(name) List@(string)` | each value of a repeated option or positional, in order |
| `int(name) Maybe@(i64)` | as `value`, for an item with `.integer()` |
| `subcommand() Maybe@(Subcommand)` | the command that was given: its `name` and its own `matches` |

Each read is for the level of its `Matches`. A command has its own `Matches`, inside the
`Subcommand`.

## Faults in the program

A fault in the table, or a read that does not agree with the table, is a fault in the
program, not an error of the user. It stops the program with RE2026 and a message that names
the level and the item. These are faults:

- Two items with one long name at one level, or one short letter; the name `help` or the
  short `h`.
- A modifier with nothing to change, or on a kind that it does not apply to.
- A default that is not in the choices, or that is not an integer when `.integer()` is set.
- A positional after a repeated positional; a required positional after an optional one.
- An optional, defaulted or repeated positional at a level with commands.
- A read of a name that the level does not declare, or of the wrong kind.
- Two commands with one name at one level.

## What the user sees

A usage error goes to stderr, with exit code 2:

```text
nori install: unknown option: --verbos
usage: nori install [-j N] [-I DIR]... <package>
Try 'nori install --help' for more information.
```

At a level with commands, an unknown or missing command lists the commands:

```text
nori: unknown command: bogus
commands: install, registry
usage: nori [-v]... [--color WHEN] <command>
Try 'nori --help' for more information.
```

The help goes to stdout, with exit code 0. The left column is as wide as the longest label
and two spaces. The help never wraps.

```text
Install a package

usage: nori install [-j N] [-I DIR]... <package>

Arguments:
  <package>          The package name

Options:
  -j, --jobs N       Parallel jobs (an integer, default: 4)
  -I, --include DIR  A search directory (can repeat)
  -h, --help         Print this help
```

The usage line has this form for each item:

| Item | Form |
|---|---|
| a flag | `[-v]`, or `[--verbose]` with no short form; `[-v]...` with `repeat` |
| an option | `[-j N]` or `[--jobs N]`; `-j N` with no brackets when `required`; `...` after it with `repeat` |
| a positional | `<package>`; `[<package>]` when optional or with a default; `<file>...` with `repeat` |
| the commands of a level | `<command>` at the end |

The messages are `unknown option: --x`, `unknown command: x`, `too many arguments: x`,
`missing value for --jobs`, `missing argument: <package>`, `missing option: --name`,
`--jobs needs an integer: x`, `--color must be one of always, never, auto: x` and
`--verbose takes no value`. Each starts with the path of the level and a colon.

## A complete example

```sushi
use <cli/args>

fn table() Command:
    return (Command.new("nori", "The Sushi package manager")
        .flag("verbose", "Print more").short('v').repeat()
        .command(Command.new("install", "Install a package")
            .option("jobs", "N", "Parallel jobs").short('j').integer().default("4")
            .positional("package", "The package name"))
        .command(Command.new("registry", "Work with a registry")))

fn main(string[] args) i32:
    let Matches m = table().parse_or_exit(args)
    let i64 loud = m.count("verbose")
    match m.subcommand():
        Maybe.Some(sub) ->
            if (sub.name == "install"):
                println("install {sub.matches.value("package").realise("")} with {sub.matches.int("jobs").realise(1)} jobs, loud {loud}")
            else:
                println("registry")
        Maybe.None() -> println("no command")
    return 0
```

Run as `nori -v install -j 2 sushi`, it prints `install sushi with 2 jobs, loud 1`.

## Types

### `Command`

The table of one level. It is opaque. `Command.new(name, about)` makes it; the methods above
change it and give it back, so they chain.

### `Matches`

What `parse` read at one level. It is opaque. Read it with `flag`, `count`, `value`,
`values`, `int` and `subcommand`.

### `Subcommand`

A struct with the fields `name` (the word of the command) and `matches` (its `Matches`).

### `ArgsError`

An `error` type with two variants. `Help(string)` holds the whole help text of the level.
`Usage(string, string)` holds the message line, and the usage line with the Try line.
`text()` gives the text that a program prints: the help as it is, or the message, the usage
line and the Try line.

Back to the [Command line](index.md).
