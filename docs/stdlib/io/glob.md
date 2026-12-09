# Glob

[← Back to Standard Library](../../standard-library.md)

Glob patterns over paths. POSIX separators only.

## Import

```sushi
use <io/glob>
```

## Overview

`io/glob` is a **Sushi-source** standard-library module: it ships as bundled `.sushi` source and is merged as a compilation unit when you import it. `matches` works on two strings. It makes no OS call and reads no file system. `glob` walks the file system.

## Grammar

The pattern and the path are split at `/` into components.

| Form | Meaning |
|---|---|
| `*` | zero or more characters in one component |
| `?` | one character (a `char`, not a byte) in one component |
| any other character | itself |
| a component that is exactly `**` | zero or more whole components |

There are no character classes and no escapes.

A `*`, a `?` or a `**` does not match a name that starts with `.`. Only a component that starts with a literal `.` does, as in the shell. So `**/*.sushi` does not go into `.git`.

The time is O(n * m) at most, never exponential. A `*` or a `**` keeps only its last position for a backtrack, at the character level and at the component level.

## Functions

`matches` and `glob` are **bare**: they have no error channel. Do not write `??` or `.realise(...)` on a call.

### `matches(string pattern, string path) bool`

Tests a path against a glob pattern. The whole path must match. A `*` or a `?` does not cross a `/`.

```sushi
use <io/glob>

fn main() i32:
    println("{matches("*.sushi", "a.sushi")}")          # true
    println("{matches("*.sushi", "dir/a.sushi")}")      # false
    println("{matches("**/*.sushi", "x/y/a.sushi")}")   # true
    println("{matches("a/**/b", "a/b")}")               # true
    println("{matches("*", ".hidden")}")                # false
    println("{matches(".*", ".hidden")}")               # true
    return 0
```

### `glob(string pattern) string[]`

Lists the paths that match a glob pattern. The function walks the file system and uses the grammar above. It matches files and directories.

- The answers keep the spelling of the pattern. A relative pattern gives relative paths with no `./` prefix.
- The answer is sorted and has no duplicate.
- A `**` does not go through a symbolic link to a directory, so a link loop does not make the walk run without end. A literal component does go through a link.
- A `**` as the last component matches the files under each walked directory too, so `glob("t/**")` and `matches("t/**", path)` agree. It also gives the directory before it: `glob("t/**")` answers `t` too, as `matches("t/**", "t")` is true.
- A trailing `/` in the pattern is dropped: `glob("t/")` gives `t`.
- The empty path is never an answer.
- A directory that cannot be read is skipped. The grammar has no bad pattern, so the function has no error channel.

```sushi
use <io/glob>

fn main() i32:
    let string[] found = glob("no_such_dir/**/*.sushi")
    println("{found.len()}")    # 0
    return 0
```
