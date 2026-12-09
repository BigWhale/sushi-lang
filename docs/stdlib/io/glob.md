# Glob

[← Back to Standard Library](../../standard-library.md)

Glob patterns over paths. POSIX separators only.

## Import

```sushi
use <io/glob>
```

## Overview

`io/glob` is a **Sushi-source** standard-library module: it ships as bundled `.sushi` source and is merged as a compilation unit when you import it. `matches` works on two strings. It makes no OS call and reads no file system.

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

`matches` is **bare**: it has no error channel. Do not write `??` or `.realise(...)` on a call.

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
