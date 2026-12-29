# Compiler Reference

[← Back to Documentation](index.md)

Complete reference for the Sushi compiler: CLI options, optimization levels, and error codes.

## Table of Contents

- [Command Line Interface](#command-line-interface)
- [Optimization Levels](#optimization-levels)
- [Debugging Options](#debugging-options)
- [Error Codes](#error-codes)
- [Testing](#testing)

## Command Line Interface

### Basic Usage

```bash
./sushic [options] <source-file> [-o output]
```

### Examples

```bash
# Compile single file (output: hello)
./sushic hello.sushi

# Specify output name
./sushic program.sushi -o myprogram

# Multi-unit project (units are pulled in via `use` imports, not extra CLI args)
./sushic main.sushi -o app

# With optimization
./sushic --opt O3 program.sushi -o optimized

# Link a C library that is outside the default directories (a `link "ssl"` clause)
./sushic tls_client.sushi -L /opt/homebrew/opt/openssl@3/lib -o tls_client
```

### Options

| Option              | Description                                        |
|---------------------|----------------------------------------------------|
| `-h`, `--help`      | Print the usage text and exit                      |
| `--version`         | Print the version banner and exit                  |
| `--explain CODE`    | Explain a diagnostic code and exit (see [Diagnostic Explanations](#diagnostic-explanations)) |
| `-o NAME`           | Specify output executable name                     |
| `--opt LEVEL`       | Set optimization level (none, mem2reg, O1, O2, O3) |
| `--lto`             | Optimize the program as one module, over the boundaries of its units; needs `--opt O1`, `O2` or `O3`, and not with `--lib` (see [Link-Time Optimization](#link-time-optimization-lto)) |
| `--overflow MODE`   | What an integer overflow does at run time: `wrap` (the default) or `trap` (see [Integer Overflow](#integer-overflow)) |
| `--no-verify`       | Do not verify the LLVM IR before and after optimization |
| `-L DIR`            | Add `DIR` to the directories where the linker looks for the library of a `link` clause; repeatable ([FFI](ffi.md#linking-an-external-library)) |
| `--keep-object`     | Keep the `.o` file after the link (add `--no-incremental` for a program of more than one unit) |
| `--build-stdlib`    | Write the stdlib build marker and symbol list again |
| `--lib`             | Compile to a library (`.slib`) instead of an executable |
| `--lib-version X.Y.Z` | Version of the library being built                |
| `--lib-info FILE`   | Print the metadata report of a `.slib` file        |
| `--docs`            | With `--lib-info`: print each symbol's documentation block |
| `--color WHEN`      | `always`, `never` or `auto` (the default)          |
| `--ignore-compiler-version` | Load libraries this compiler does not satisfy ([CE3503](error-catalog.md#ce3503)) |
| `--warn-missing-docs` | Warn about anything with no documentation block ([CW7002](error-catalog.md#cw7002)-[CW7006](error-catalog.md#cw7006)) |
| `--warn-unused`     | Warn about a dead private declaration ([CW1004](error-catalog.md#cw1004)) and an unused import ([CW3006](error-catalog.md#cw3006)) |
| `--dont-panic`      | Allow the `dont_panic` marker in this build, which removes the bounds check of `[]` in the marked function ([CE0152](error-catalog.md#ce0152)) |
| `--traceback`       | Show full Python traceback on errors               |
| `--dump-parse`      | Print the raw Lark parse tree; with no `-o`, write no binary |
| `--dump-ast`        | Print abstract syntax tree; with no `-o`, write no binary |
| `--dump-ll`         | Print LLVM IR to terminal; with no `-o`, write no binary |
| `--dump-shir PATH`  | Write the SHIR of each body to `PATH` (`-` prints it); with no `-o`, write no binary |
| `--dump-slir PATH`  | Write the SLIR of each body to `PATH` (`-` prints it); with no `-o`, write no binary |
| `--write-ll`        | Write LLVM IR to `<output>.ll` file                |
| `--no-incremental`  | Force full rebuild, ignoring cached object files   |
| `--clean-cache`     | Remove `__sushi_cache__/` directory and exit       |
| `--purge-old-cache` | Remove the per-user cache entries that this compiler cannot use; with no source file, exit |
| `--cache-report`    | Print the count of the stdlib modules read from the [AST cache](#stdlib-ast-cache) |
| `--cache-dir PATH`  | Custom cache directory location                    |

### Diagnostic Explanations

```bash
./sushic --explain CE1001
```

`--explain` prints the severity, the category, the message and the description of one
diagnostic code, and compiles nothing:

```
error [CE1001] scope

  use of undeclared identifier '{name}'

  The identifier was used before it was declared or is not in scope.
```

It knows each code of the [error catalog](error-catalog.md): compiler errors (CE), compiler
warnings (CW), runtime errors (RE) and `nori` errors (NE). The case of the letters does not
matter. A name in braces is a placeholder for a value of the program. The text is wrapped to
the width of the terminal, with a maximum of 80 columns.

A code that does not exist is [CE3029](error-catalog.md#ce3029), and the compiler exits 2. A
source file or a build flag on the same command line has no effect, and the compiler warns
([CW0003](error-catalog.md#cw0003)).

### Documentation Completeness

```bash
./sushic --warn-missing-docs main.sushi
```

The compiler always checks what a doc block CLAIMS against the declaration beside it. This
flag adds the other half: it reports what is missing.

```
mymodule.sushi: warning [CW7006]: this unit has no documentation block.
mymodule.sushi:3:8: warning [CW7002]: this struct has no documentation block: 'Ship'.
  | struct Ship:
  `        --+-
mymodule.sushi:9:4: warning [CW7004]: 'hull_of' returns a value, and no '- Returns:' tag says what it is.
  | fn hull_of(Ship ship) i32:
  `    ---+---
```

Every declaration is asked, public and private. `fn main()` and the `unsafe external` seam
are the only exemptions, and a library's units are never linted. The five codes and the
rules behind them are in
[Documentation Blocks](documentation-blocks.md#completeness-warn-missing-docs).

### Unchecked Indexes

```bash
./sushic --dont-panic main.sushi
```

`--dont-panic` lets the build accept functions marked `dont_panic because "<reason>"`. In a
marked body, an index on an array or a string is not bounds-checked. Without the flag, the
marker in a user unit is [CE0152](error-catalog.md#ce0152). The flag is also the consent of
a consumer to the marked functions of a source library. A bundled stdlib unit needs no flag. A build that compiles no marked
function outside the stdlib gets [CW0003](error-catalog.md#cw0003) for the flag. The build
prints no list of what it accepted. See the
[language reference](language-reference.md#unchecked-indexes-dont_panic).

### Unused Declarations and Imports

```bash
./sushic --warn-unused main.sushi
```

The flag adds two warnings. It is off by default.

```
main.sushi:3:1: warning [CW3006]: '<time>' brings nothing this unit names.
main.sushi:7:4: warning [CW1004]: private function 'helper' is never used in this unit.
```

**[CW1004](error-catalog.md#cw1004)** is a private top-level declaration that nothing in its unit reaches. A private
name is visible only in its own unit, so the lint checks each unit alone. The roots are
every `public` declaration, every perk implementation and every conversion, the
`unsafe external` blocks, and `fn main()`. A private extension method (an instance method
or a static method) is checked as a private function is, and the message names it
`<type>.<method>`. A private declaration that
only another dead declaration names is also dead, so the lint reports both. A public
declaration is API, and the lint never reports it.

**[CW3006](error-catalog.md#cw3006)** is a `use` line whose unit names nothing that the import brings. The import
brings the names it declares or re-exports, the member names behind its alias, and the
public extension methods that the imported unit declares on a type that it does not
declare (and the methods of its perk implementations on such a type). It brings no other
method: a stdlib method on a built-in type needs no import, and a public method of the
home unit of a type travels with the type. So an import of a stdlib module that only a
method call reads is reported. A `public use` re-exports to the importers of the
unit, so the lint never reports it. The lint does not report an import of a library.

The lint does not check the units of a library, and it does not check the bundled stdlib
units. The test runner sets the hidden variable `SUSHI_STDLIB_DEAD_GATE=1` to check the
bundled stdlib units too.

### Library Compilation

```bash
# Compile source to a reusable library
./sushic --lib --lib-version 1.0.0 mylib.sushi -o mylib.slib

# Inspect library metadata
./sushic --lib-info mylib.slib

# The same report, with every documentation block in it
./sushic --lib-info mylib.slib --docs
```

A `.slib` ships the **source** of the library: the consumer compiles its units and caches
the objects, so one file works on every platform.

Every library states its own version. `--lib-version` supplies it, unless the `nori.toml`
in the current directory does; neither is **[CE3505](error-catalog.md#ce3505)**, and a `nori.toml` there that cannot be
read (**[CE3518](error-catalog.md#ce3518)**) or is not valid (**[CE3517](error-catalog.md#ce3517)**) stops the build. A build also stamps `requires_compiler` --
`~<major>.<minor>` of the building compiler -- because a source library is compiled by the
consumer's compiler and a later one may reject it. A consumer outside that range is
**[CE3503](error-catalog.md#ce3503)**, and `--ignore-compiler-version` overrides the check for the whole build.

The report starts with the header lines `Library:`, `Version:`, `Compiler:`,
`Requires compiler:` (when the manifest has it) and `Protocol:`. The sections come next,
and the last line is `Source: N bytes`, the size of the source section.

The plain report is the API surface: one line per symbol, plus a parameter's `nom` mode
beside its type, which is the one mode a type cannot spell for itself. A perk prints with
each method's signature, receiver mode included (`fn read(poke self, u8[] buf) i32 |
IoError`), and `Perk Implementations` lists every type that implements it, a generic-target
template (`extend@(T) Box@(T) with Show`) beside the concrete ones. A perk prints its
superperks as the library writes them (`perk Loud: Named:`, `perk Source: io.Reader:`), a
static method with `static`, `Self` as written, and a method with a default body with
`(default)` after its signature. A bundle (`perk Key: Hashable + Eq`) and a header-only
implementation (`extend Towel with Key`) print with no last colon. `Extension Methods` lists
each extension method as it was declared (`extend Vec static at(i32 x, i32 y) Vec`), the
templates beside the concrete ones. An enum declared with `error` prints with that keyword
(`error ParseError:`), a generic one too (`error DecodeError@(T):`). `Conversions` lists
each conversion between two error types that the library declares, one line per pair, in
the form of its declaration without the colon:

```text
Conversions (1):
  extend LowError as LibError
```

`--docs` prints each symbol's documentation block under its signature. It is opt-in
because prose is what makes a report long -- a library of forty documented functions runs
to ten screens with the blocks in and one and a half without. A `.slib` carries the doc
text of every symbol it exports, so this answers what a library holds without its
sources -- see
[Documentation Blocks](documentation-blocks.md#what-travels-in-a-slib).

In a repository checkout, `--lib-info` runs the Sushi-written `toolchain/bin/slib-info`
binary when it exists (build it with `./toolchain/build.py`) and returns its exit code;
without the binary the built-in Python reader prints the same report. `--docs` and
`--color` reach the tool as themselves, and the tool answers `--help` on its own. Set
`SUSHI_TOOLCHAIN=off` to force the Python path, or `SUSHI_TOOLCHAIN_BIN=DIR` to point at
a different tool directory.

### Colour

Everything the compiler prints to a terminal -- a diagnostic, the version banner, the
`--lib-info` report and the `--explain` report -- makes one colour decision. Highest precedence first:

| # | Rung | Answer |
|---|---|---|
| 1 | `--color=always` / `--color=never` | as asked |
| 2 | `NO_COLOR` set to **anything**, the empty string included | off |
| 3 | `CLICOLOR_FORCE` set to anything but `0` | on, terminal or not |
| 4 | `TERM=dumb` | off |
| 5 | the stream is a terminal | on, else off |

Rung 2 is [no-color.org](https://no-color.org)'s rule: the variable's presence is the
signal, never its value. Rung 3 is what lets a script capture a coloured report, and what
lets this project's own gates compare one.

Colour changes no text. Strip the escapes from a coloured report and the plain report
comes back, byte for byte.

Libraries are used via `use <lib/...>` statements in source code:

<!-- docs-sweep: skip (needs a .slib library built from the page's earlier example) -->
```sushi
use <lib/mylib>

fn main() i32:
    # Library functions/types are now available
    return 0
```

See [Libraries](libraries.md) for complete documentation.

### Integer Overflow

`--overflow=trap|wrap` sets what an integer `+`, `-`, `*`, `/`, `%` or unary minus does
at run time when the result is out of the range of its type. The default is `wrap`. The
flag does not depend on `--opt`.

- `wrap` (the default): the bits that are out of the type are lost. The smallest signed
  value divided by `-1` is the smallest value, and its remainder is 0. Each index and each
  slice is checked against its bounds, and each size that the compiler and the stdlib
  calculate saturates or is checked, so a wrapped value cannot corrupt memory.
- `trap`: the program stops with exit code 1. `+`, `-`, `*` and unary minus give
  [RE2032](error-catalog.md#re2032), for example
  `Runtime Error RE2032: integer overflow: '+' on i32`. The smallest signed value over
  `-1` gives [RE2031](error-catalog.md#re2031). This is a check mode, as a Rust debug
  build or UBSan is: it costs speed, because a checked operation stops some optimizations.
  The test corpus of Sushi runs in this mode.

In both modes, an integer division or remainder by zero stops the program with
[RE2030](error-catalog.md#re2030). The mode applies to the operators that you write and
to `.add_up()` on an integer array. The arithmetic that the compiler makes, for example
the count of a range, is not checked. The stdlib modules in Sushi compile with the mode of
the program; the generated stdlib does not change. The mode is part of the cache key, so a
build in the other mode does not use a cached object. An expression that the compiler can
read is checked at compile time in both modes ([CE2077](error-catalog.md#ce2077)). The
checked, saturating and wrapping methods of the integer types (`a.checked_add(b)`,
`a.saturating_mul(b)`, `a.wrapping_sub(b)`) give the same result in both modes
([Overflow](language-reference.md#overflow)).

```bash
./sushic --overflow=trap program.sushi
```

With `--lib-info` the flag has no effect, and the compiler warns
([CW0003](error-catalog.md#cw0003)).

### Incremental Compilation

Multi-unit projects (those with `use` statements to other `.sushi` files) automatically use incremental compilation. Each unit is compiled to its own `.o` file and cached in `__sushi_cache__/`. Only units whose content or dependencies change are recompiled.

```bash
# First build: compiles all units
./sushic main.sushi

# Second build: reuses cached .o files (near-instant codegen)
./sushic main.sushi

# Force full rebuild
./sushic --no-incremental main.sushi

# Clean cache and exit
./sushic --clean-cache

# Remove the per-user cache entries of old compilers and exit
./sushic --purge-old-cache

# Custom cache directory
./sushic --cache-dir /tmp/my_cache main.sushi
```

**How it works:**
- Semantic analysis always runs whole-program (fast, pure Python). A bundled stdlib
  module whose object is in the per-user cache, and a source library unit whose object
  is in the project cache, skip their body passes (see "The stdlib objects" below)
- After analysis, a content-based fingerprint is computed per unit
- A unit's fingerprint covers its own source and declarations, and the **interface** of
  every unit in its dependency closure: each declaration's shape (a struct's field order
  and field types, an enum's variant order and payloads, a signature's parameter modes
  and error channel) and each public constant's **value**, because a dependent bakes all
  of those into its own object. The closure is transitive, so a type reached through a
  `public use` counts, and it includes a source library's injected units
- It also covers the name of the unit's file as a diagnostic prints it, relative to the
  working directory of the build, because an `assert` prints that name at run time. The
  same source built from another directory with one `--cache-dir` is another object. A
  bundled stdlib module has the name `<sys/process>` in its key and in its `assert`
  text, and a source library unit has the name `lib/<name>/<unit>.sushi`, the same from each
  directory
- Each cached object is content-addressed: its filename is
  `{name}.{global_key}.{fingerprint}.o`, where `global_key` digests the compiler
  version, target triple, opt level, overflow mode, **and** a content digest of the compiler's own
  sources, and `fingerprint` digests the unit itself
- A hit therefore means exactly "an object built from this input, by this compiler,
  with these settings" — there is no separate staleness check to get wrong; a
  compiler upgrade, a compiler source edit, or a settings change simply names a
  different file and is a cache miss by construction
- Library imports are cached as `.o` files the same way; the stdlib objects are in the
  per-user cache
- Publishing an object is atomic (write to a temp file, then `os.replace`), so a
  concurrent build sharing the same cache directory never links a truncated object
- All `.o` files are linked together at the end
- The link removes each function and each constant that no code of the program reaches
  (`-Wl,-dead_strip` on macOS, `-Wl,--gc-sections` on Linux). So a module that the
  program imports adds to the binary only the code that the program calls. On Linux the
  compiler puts each function and each constant in a section of its own, because the
  ELF linker removes a section, not a symbol

Because invalidation is structural, `--clean-cache` is never needed for
correctness — it only prunes entries for settings/versions you no longer use.

**Output example:**
```
Code generation:
  main                           [cached]
  helpers/math                   [rebuilt]
  helpers/strings                [cached]

Codegen: 3 units (2 cached, 1 rebuilt) in 0.05s
Linking: 3 units + 1 stdlib in 0.03s
Success! Wrote native binary: main
```

**Notes:**
- A program of one unit skips incremental compilation. A one-file program can still have
  more units: a method of the standard library that is written in Sushi (`s.upper()`,
  `xs.map(f)`) adds its module as a unit, with no `use`. Such a program uses incremental
  compilation
- `--dump-ll` and `--write-ll` force the monolithic (non-incremental) path
- `--keep-object` with a one-file program forces the monolithic path, so the object file is
  written. The modules of the standard library that the program uses do not change this. In
  a program with a second unit of its own or with a source library the flag has no effect:
  the compiler gives the warning
  [CW0003](error-catalog.md#cw0003) and the build goes on. Add `--no-incremental` to get the
  object file
- The cache directory (`__sushi_cache__/`) is already in `.gitignore`

### Where the Caches Are

The compiler keeps two caches:

| Cache | Location | Holds |
|---|---|---|
| Project cache | `__sushi_cache__/` in the working directory, or `--cache-dir PATH` | The object file of each unit of the program, and of each stdlib module that holds a template copy for the program |
| Per-user cache | `~/.sushi/cache/compiler/` | The grammar tables (`grammar/`), the parsed stdlib modules (`ast/`), and the stdlib objects (`stdlib/`) |

The per-user cache is in the same `~/.sushi` tree as the Nori packages. Set
`SUSHI_HOME=DIR` (an absolute path) to move the full tree, for example in a test or in
CI. The compiler uses a directory of the per-user cache only when the directory is yours
and no other user can write it. It makes a missing directory with mode `0700`. No cache
goes into a system-wide directory or into an operating-system cache directory.

### The stdlib objects

The object of a bundled stdlib module (written in Sushi) depends only on the compiler, the
settings and the stdlib, unless the program makes the module hold a template copy (for
example `xs.sort()` makes `collections/sort` hold a copy of `sort`). So the compiler keeps
it in the per-user cache, at
`~/.sushi/cache/compiler/stdlib/<global_key>/<module>.<key>.o`, and each project and each
checkout uses it. Beside the object is `<module>.<key>.json`: the generic function
instances that the body of the module calls.

When both files are there, the next build does not check the bodies of that module again:
it reads only its declarations, and it asks again for each instance in the record. The
code-generation report shows the module as `[cached]`, and a line
`Front end: N stdlib units reused, L library units reused, M checked again` follows it. A
module that gets a template copy during the build is checked again (`M`), and its object
goes to the project cache. A build with `--dump-shir`, `--dump-slir`, `--lib`,
`--no-incremental` or `--dump-ll` checks every module.

A unit of a source library (`lib/<name>/<unit>`) is reused in the same way (`L`), but its
object and its record stay in the project cache, in
`__sushi_cache__/reuse/<global_key>/`. Its key holds the digest of the `.slib`, so a new
version of the library is checked again.

The objects of the reused stdlib modules are in the same directory.

`--clean-cache` removes the project cache only. To clear the per-user cache, delete the
directory:

```bash
rm -rf ~/.sushi/cache/compiler
```

The next compile makes it again.

Each change to the compiler, and each new `--opt` or `--overflow` value, makes a new
`stdlib/<global_key>/` directory, and each change to the grammar makes a new grammar file.
The old entries stay. `--purge-old-cache` deletes them:

- It keeps each `stdlib/<global_key>/` directory whose key this compiler makes for one
  `--opt` value and one `--overflow` value, and deletes the other directories of
  `stdlib/`.
- It keeps the grammar file of the current grammar, and deletes the other `.lark` files of
  `grammar/`.
- It keeps each file of `ast/` that has the key of the current source of its stdlib
  module, and deletes the other files of `ast/`.
- It deletes nothing outside `~/.sushi/cache/compiler/`. It does not read a directory that
  is not yours alone, and it does not delete an entry that is not yours alone.

It prints each path that it deletes, or `No old cache found.`. With no source file, it
exits after the purge. With a source file, it purges and then compiles.

```bash
./sushic --purge-old-cache
```

### Grammar Cache

The parser tables of `grammar.lark` are kept in one file in
`~/.sushi/cache/compiler/grammar/`. The first compile writes the file, and each later
compile loads it instead of building the tables again. Set `SUSHI_GRAMMAR_CACHE_DIR=DIR`
to use a different directory, or `SUSHI_GRAMMAR_CACHE_DIR=off` to build the tables in
each process.

The cache never changes a result. The file name holds a hash of the grammar and of the
Lark and Python versions, so a changed grammar does not read an old file. A broken file
is built again. The compiler reads the file only when it is a regular file of the user
in a directory of the user that no other user can write, because the file is a Python
pickle. When the directory cannot be made or used, the compiler builds the tables in
the process and gives no message.

### Stdlib AST Cache

The compiler keeps the parsed tree (the AST) of each bundled stdlib module that is written
in Sushi in `~/.sushi/cache/compiler/ast/`, one file for each module
(`<module with "/" as "__">.ast`, for example `net__tcp.ast`). The first compile that
loads a module parses it and writes the file. Each later compile reads the file and does
not parse the module again. With `--cache-report`, the build prints the line
`AST cache: A stdlib modules read`, where `A` is the count of the modules that it read from
this cache. The line is not in the default output, because the count changes with the
builds that ran before (and the builds that run at the same time) with the same home.

The cache never changes a result. The first line of the file is a key: a hash of the
compiler sources, the Python version, the module path and the source of the module. A file
with another key, or a file that cannot be read, is a miss: the compiler parses the module
and writes the file again. The `--opt` and `--overflow` values are not in the key, because
the parse does not read them. The trust rule is the rule of the grammar cache: the
compiler reads the file only when it is a regular file of the user in a directory of the
user that no other user can write, because the file is a Python pickle.

## Optimization Levels

Sushi provides a complete LLVM optimization pipeline with multiple levels.

### Overview

| Level         | Description              | Use Case                        | Compile Time |
|---------------|--------------------------|---------------------------------|--------------|
| `none`        | No optimization          | Debugging, development          | Fastest      |
| `mem2reg`     | SROA only (default)      | Quick builds with SSA           | Very fast    |
| `O1`          | Basic optimizations      | Fast compilation + improvements | Fast         |
| `O2`          | Moderate optimizations   | **Recommended** for production  | Moderate     |
| `O3`          | Aggressive optimizations | Maximum performance             | Slower       |

### Default Behavior

If no `--opt` flag is specified, `mem2reg` is used (basic SROA for SSA form).

### mem2reg (Default)

**What it does:**
- SROA (Scalar Replacement of Aggregates) - promotes stack allocations to registers
- Converts code to SSA (Static Single Assignment) form
- Minimal overhead, fast compilation

**Use when:**
- Quick development builds
- Testing and iteration
- SSA form needed for debugging

```bash
./sushic program.sushi
# Equivalent to:
./sushic --opt mem2reg program.sushi
```

### O1 - Basic Optimizations

**What it does:**
- All of mem2reg, plus:
- CFG simplification - removes redundant branches
- Instruction combining - peephole optimizations
- Dead code elimination - removes unused code and variables
- Basic constant folding

**Use when:**
- Development with some performance
- Testing with realistic speed
- Fast CI/CD builds

```bash
./sushic --opt O1 program.sushi
```

**Performance impact:** 10-30% faster than `none`, minimal compile time increase.

### O2 - Moderate Optimizations (Recommended)

**What it does:**
- It runs the LLVM default pipeline `default<O2>`, the pipeline that `clang -O2` uses.
- Inlining: the optimizer puts the body of a small function into its caller, and then
  simplifies the result. A call through a function pointer is inlined when the
  optimizer can find the function. Thus a value walk of an `Iterator@(T)` and a walk
  through `map` and `filter` become one loop with no call.
- Loop optimizations (rotation, invariant code motion, unrolling, vectorization)
- Scalar optimizations (SCCP, GVN, instruction combining, jump threading)
- Memory optimizations (memcpy optimization, dead store elimination)
- Interprocedural optimizations (IPSCCP, dead argument elimination, global optimization)

**An unused allocation.** At `O2` and `O3`, the optimizer can remove an allocation that
the program never reads or writes, and it removes the failure path of that allocation
too. Thus a request that is too large does not stop the program with
[RE2021](error-catalog.md#re2021) when nothing uses the memory. C and Rust have the same
rule. When the program uses the memory, the allocation stays, and a failure stops the
program with RE2021. The optimizer keeps every check that the result of the program
depends on: a bounds check, an overflow check and a failure of an allocation that the
program uses.

**Use when:**
- Production builds
- Benchmarking
- Deployment

```bash
./sushic --opt O2 program.sushi -o production
```

**Performance impact:** 50-200% faster than `none`, moderate compile time.

### O3 - Aggressive Optimizations

**What it does:**
- It runs the LLVM default pipeline `default<O3>`, the pipeline that `clang -O3` uses.
- All of O2, plus a higher inlining threshold, aggressive instruction combining and
  argument promotion.

**Use when:**
- Maximum performance required
- Benchmarking
- Performance-critical production code

```bash
./sushic --opt O3 program.sushi -o maximum_performance
```

**Performance impact:** 100-300% faster than `none`, longest compile time.

### Optimization Example

At `O2` and `O3`, LLVM folds an expression whose operands are known at compile time:

```
let i32 x = 10
let i32 y = (x + 5) * 2    # the optimized IR stores the constant 30
```

Use `--write-ll` or `--dump-ll` (below) to compare the IR of your own program at each level.

### Viewing Optimized Code

```bash
# Save LLVM IR to file
./sushic --opt O3 --write-ll program.sushi
cat program.ll

# Print IR to terminal
./sushic --opt O3 --dump-ll program.sushi
```

### Link-Time Optimization (`--lto`)

```bash
./sushic --opt O2 --lto program.sushi -o app
```

`--lto` asks for a build that links the bitcode of all the units of the program into one
module, and optimizes that module as a whole. Then the optimizer can inline a call to a
function of another unit, or of the standard library. The flag is valid only with
`--opt O1`, `O2` or `O3`: a lower level runs no full optimizer, so the build refuses the
command line with [CE3027](error-catalog.md#ce3027). The default level is `mem2reg`, so
`--lto` always needs `--opt`. A `--lib` build writes source and links nothing, so `--lto`
with `--lib` is [CE3028](error-catalog.md#ce3028). With `--lib-info`, the flag has no
effect ([CW0003](error-catalog.md#cw0003)).

What the LTO build does:

- Each unit of the program is compiled to LLVM bitcode, before optimization. The build
  links the bitcode of all the units, and the bitcode of the standard library modules that
  the program uses, into one module.
- With a written `--lto`, only `main` stays an external symbol. Each other function and
  global of the program becomes internal, so the optimizer can inline it into its callers and
  remove it when no code uses it. Sushi has no reverse FFI, so no C library names a Sushi
  symbol. A function of C (an `unsafe external` block, a `link` library) is not changed.
- The optimizer runs the pipeline of the `--opt` level one time over the whole module. The
  build emits one object, and links it as usual: dead stripping stays on, and the `link`
  clauses and `-L` apply.
- The incremental cache holds the bitcode of each unit (a `.bc` file) in place of its
  object. An edit of one unit makes the bitcode of that unit again; the link and the
  optimization of the whole program run on each build. The cache keys of an LTO build are
  not the keys of a build without `--lto`, so the two builds do not share entries.
- The build report says `Linking (LTO):`.

**The automatic LTO build.** At `--opt O2` and `O3`, a one-file program that uses a module
of the standard library that is written in Sushi gets the LTO build with no flag. The program
can import the module (`use <collections/strings>`), or it can call a method of the module
with no import (`s.upper()`, `xs.map(f)`). The module is then a second unit of the build, but
it is not a unit of your program. The LTO build lets the optimizer inline the functions and
the methods of the standard library, as in a program of one unit. This build keeps the
linkage of each symbol, so the optimizer gets the same module as in a program of one unit.
Before the optimization, the link removes each function and global that the program does not
reach, so an import adds little to the build time.

The rule does not apply to a program with a second unit of its own or with a source library:
ask for `--lto` there. It does not apply at `O1`, where the LTO build gains almost nothing.
`--keep-object`, `--no-incremental`, `--dump-ll` and `--write-ll` take the monolithic path
instead.

### Recommendations

**Development:**
```bash
# Fastest iteration
./sushic --opt none program.sushi

# Or default (mem2reg)
./sushic program.sushi
```

**Testing:**
```bash
# Balance of speed and compile time
./sushic --opt O1 program.sushi
```

**Production:**
```bash
# Recommended for most deployments
./sushic --opt O2 program.sushi -o app

# Maximum performance
./sushic --opt O3 program.sushi -o app
```

**Benchmarking:**
```bash
# Always use O3 for true performance measurement
./sushic --opt O3 benchmark.sushi -o bench
./bench
```

## Debugging Options

### Full Traceback

Show complete Python stack trace on compiler errors:

```bash
./sushic --traceback program.sushi
```

**When to use:**
- Reporting compiler bugs
- Understanding internal errors
- Debugging compiler itself

### The Print Flags and the Binary

`--dump-parse`, `--dump-ast` and `--dump-ll` print to the terminal. `--dump-shir` and
`--dump-slir` write to a path, or to the terminal with `-`. The rule for the five flags is
the same:

- With no `-o`, the compiler checks and compiles the program, and reports each error as a
  build does. It writes no binary and no object file. `--keep-object` and `-L` then have
  no effect ([CW0003](error-catalog.md#cw0003))
- With `-o`, the compiler also writes the binary at that path:
  `./sushic --dump-ast program.sushi -o program`
- `--write-ll` still writes `<output>.ll`

### Dump the Parse Tree

Print the raw Lark parse tree, before the AST is built:

```bash
./sushic --dump-parse program.sushi
```

### Dump AST

Print the abstract syntax tree:

```bash
./sushic --dump-ast program.sushi
```

**Output includes:**
- The AST as the builder makes it, before the semantic analysis
- The written types of declarations. A resolved type is not filled in yet (`resolved_type=None`)

**When to use:**
- Understanding parsing
- Debugging grammar issues
- Compiler development

### Dump SHIR

Write the SHIR (the Sushi High-level IR, `docs/design/ir.md`) of each body to a file:

```bash
./sushic --dump-shir program.shir program.sushi
./sushic --dump-shir - program.sushi    # print the dump on the terminal
```

**Output includes:**
- Each unit of the program, then each body of the unit: a function, a method, the initializer of a constant, a template, and each instance of a template
- The parameters of each body, with the convention of each (`Owned`, `Guaranteed`, `InGuaranteed`, `Inout`), and its other locals
- The block of each body, one statement on each line
- A hole, `<hole: AstClass>`, for each construct that lowering does not handle yet. The name is the AST class of the construct, for example `<hole: Name>` for a name with no declaration
- The answers of the typecheck pass, in place, where its table holds a row: the resolved callee in place of the written one (`Call(Free(@decorate), ...)`, `Intrinsic("println")`), each argument of a call as `(value, Convention)` with its resolved convention, and the type of each local
- The answers of the borrow pass, in place, where its table holds a row: the ownership of each consuming use as a word before the node (`move LocalRef(_0)`, `adopt Lit(2)`, `reject ...`), the conditionally moved locals on a `cond_moved : [_5]` line after the `locals` line, `iterator: lent` or `iterator: owned` and `heap: true` or `heap: false` after the arguments of an iterator call, and `in_place: true` or `in_place: false` after the body of a loop
- The answers of the lift pass, in place, where its table holds a row: `symbol: "<symbol>"` and `env: [(adopt _4, Copy), ...]` after the fields of a lambda
- With no row, the text is the written form: a body that a pass refused or did not reach prints no answer of that pass

**Rules:**
- The text is the same on every run and under every `PYTHONHASHSEED`, so a test can compare it with a golden file (`EXPECT_DUMP_SHIR`, `tests/TEST_METADATA_GUIDE.md`)
- A unit of the bundled stdlib and a unit of a source library are not in the dump
- A template as written (a generic function, a generic extension, a method with a type parameter, a method of a perk implementation on a generic target) is the body of its template check: its header shows `(TemplateCheck("<unit>.<template>"))`, and its type parameters stay as written. An `expand` in it is one `Expand` statement, never unrolled
- An instance is a body of the unit that declares its template, with the name of the instance (`keep__i32`, `Box@(i32).show`, `i32.pick@(string)`). An `expand` in an instance is unrolled: the instance holds one copy of the body for each element of the pack
- The bodies that the source writes come first: the constants, the functions, the extension methods, then the perk methods, each kind in the source order. The instances come after them, in the order of their names
- The dump is written when the semantic analysis ends, before the compile stops (see the next paragraph). A dump that cannot be written is the warning [CW0005](error-catalog.md#cw0005)
- The binary follows the rule of [the print flags](#the-print-flags-and-the-binary)
- With `--lib-info` the flag has no effect ([CW0003](error-catalog.md#cw0003))

**The new pipeline on every compile:** the compiler lowers each body to SHIR on every compile, also with no `--dump-shir`, the typecheck pass walks the SHIR body of each declaration, the lift pass walks each body that the typecheck pass finished with no error, the borrow pass walks each body that the lift pass finished, and the SLIR lowering lowers each body that the borrow pass finished and that is not the initializer of a constant or a `var` (see [Dump SLIR](#dump-slir)). A template check lowers to a check-only function, from which no code is made. The backend emits each function from its SLIR. A construct that a stage does not handle is an internal error ([CE0000](error-catalog.md#ce0000)), and no output is written. The dumps are written when the analysis ends.

A hole of lowering does not stop the compile. Set the variable `SUSHI_SHIR_STRICT=1` to stop the compile at the first hole with the internal error CE0000:

```bash
SUSHI_SHIR_STRICT=1 ./sushic program.sushi
```

The variable does not stop the compile at a name with no declaration: the program always has an error then ([CE1001](error-catalog.md#ce1001), [CE1002](error-catalog.md#ce1002), or [CE0144](error-catalog.md#ce0144) for a type pack name), and that error is the diagnostic. The variable does not stop the compile at a form that the language always refuses either: a named argument outside a struct construction ([CE6104](error-catalog.md#ce6104)), written type arguments after a dot or on a struct construction ([CE6102](error-catalog.md#ce6102)), a slice with a reversed range ([CE2122](error-catalog.md#ce2122)), a call of a name that the namespace does not hold ([CE2008](error-catalog.md#ce2008)), a member of a type that is no variant ([CE2045](error-catalog.md#ce2045)), and a `break` or a `continue` outside a loop ([CE1003](error-catalog.md#ce1003)). The variable does not stop the compile of a unit in which the scope pass reported an error either: a type name written as a value is a hole there, and the error of the scope pass ([CE2105](error-catalog.md#ce2105)) is the diagnostic.

Each of those forms is an error hole: `--dump-shir` prints it with the codes of its error (`<hole: IndexAccess, error: CE2122 | CE2404>`). The error hole of a member of a type that is no variant also prints the member as written (`<hole: MemberAccess, error: CE2045 | CE2105 | CE2007 | CE2008, member: Sign.Nope>`). On every compile, an error hole whose codes no error offered stops the compile with the internal error CE0000 when the program has no error: lowering and the typecheck pass then disagree, and the hole could hide a fault in a correct program. In a constant or a `var` initializer an error hole also accepts [CE0108](error-catalog.md#ce0108), and a slice with a reversed range also accepts [CE2404](error-catalog.md#ce2404), because those errors come first.

The variable is for the work on the new pipeline. The test runner (`tests/run_tests.py`) sets it to `1` for every compile that it starts, and no flag of the runner turns it off. A compile that you start by hand does not get it.

### Dump SLIR

Write the SLIR (the Sushi Low-level IR, `docs/design/ir.md` section 8) of each body to a file:

```bash
./sushic --dump-slir program.slir program.sushi
./sushic --dump-slir - program.sushi    # print the dump on the terminal
```

**Output includes:**
- Each unit of the program, then each function of the unit: a header with each parameter, its type and its convention (`@owned`, `@guaranteed`, `@in_guaranteed`, `@inout`), and the return type; one `let` line for the return slot `_0` and for each other local; then each basic block with its statements and its terminator

**Rules:**
- The text is the same on every run and under every `PYTHONHASHSEED`, so a test can compare it with a golden file (`EXPECT_DUMP_SLIR`, `tests/TEST_METADATA_GUIDE.md`)
- The units and the functions are those of the SHIR dump, in the same order. A template check lowers to a check-only function, which does not print. The initializer of a constant or a `var`, and a body that has an error, do not reach the SLIR lowering and do not print. The global of a constant or a `var` takes the value of the constant evaluator
- The dump is written when the semantic analysis ends, before the backend runs or the compile stops. A dump that cannot be written is the warning [CW0005](error-catalog.md#cw0005)
- The binary follows the rule of [the print flags](#the-print-flags-and-the-binary)
- With `--lib-info` the flag has no effect ([CW0003](error-catalog.md#cw0003))

### Print LLVM IR

Display generated LLVM IR:

```bash
./sushic --dump-ll program.sushi
```

- The compiler prints the IR of the program before optimization. It still verifies and
  optimizes the module, so an IR fault is reported
- The binary follows the rule of [the print flags](#the-print-flags-and-the-binary)

**When to use:**
- Understanding code generation
- Verifying optimizations
- Learning LLVM IR
- Performance debugging

### Save LLVM IR to File

Save IR to `<output>.ll`:

```bash
./sushic --write-ll program.sushi
cat program.ll

# With custom output name
./sushic --write-ll program.sushi -o myapp
cat myapp.ll
```

**When to use:**
- Analyzing optimized code
- Sharing IR for debugging
- Comparing optimization levels

### Combining Debug Options

```bash
# Full debug output
./sushic --traceback --dump-ast --dump-ll program.sushi

# Save IR with optimization
./sushic --opt O3 --write-ll program.sushi
```

## Error Codes

Sushi uses structured error codes for diagnosing issues.

### Error Code Format

- **CE0xxx**: Internal errors, function and variadic errors
- **CE1xxx**: Scope/variable errors
- **CE2xxx**: Type/array/struct errors, Result validation
- **CE24xx**: Borrow and reference errors
- **CE3xxx**: Units, libraries and `.slib` files
- **CE4xxx**: Perks
- **CE5xxx**: FFI and the `ptr` quarantine
- **CE6xxx**: Syntax (the parser's own diagnostics)
- **CE7xxx**: Documentation blocks
- **CWxxxx**: Warnings
- **RExxxx**: Runtime errors

The text, the reason and the escape of each code are in the [Error Catalog](error-catalog.md).

### Diagnostic Locations

A diagnostic names a position as `file:line:col`. The file has the name that an `assert`
prints at run time: `./` and the path relative to the working directory for a file in
that directory, the base name for a file outside it, and `<m>` for the file of a bundled
stdlib module `m`. For example, a note that points at the declaration of `FileError`
prints `<io/error>:35:14`. The line and the column are those of the module source.

### Driver Diagnostics

The driver reads the command line and the source files before the analysis starts.
It checks the output path ([CE3019](error-catalog.md#ce3019), [CE3020](error-catalog.md#ce3020), [CE3500](error-catalog.md#ce3500)) in one place, after the analysis and
before code generation. It gives these diagnostics:

| Code | Text | Cause |
|------|------|-------|
| [CE3017](error-catalog.md#ce3017) | `cannot read '<path>': <reason>` | The main source or an imported unit cannot be read: the path is a directory, the file cannot be opened, or the text is not valid UTF-8 (the reason names the first bad byte and its line) |
| [CE3018](error-catalog.md#ce3018) | `no source file to compile` | The command line names no `.sushi` file, and the run is not `--build-stdlib`, `--clean-cache` or `--purge-old-cache` alone, or `--explain` |
| [CE3019](error-catalog.md#ce3019) | `cannot write '<path>': '<directory>' is not a directory` | The `-o` path is in a directory that does not exist. The compiler does not create it |
| [CE3020](error-catalog.md#ce3020) | `cannot write '<path>': <reason>` | The compiler cannot write a file that the command line asks for: the `-o` path is a directory or is in a directory that you cannot write, or a write of the object file, the `.slib` or the `--cache-dir` cache fails. The reason is the operating system's |
| [CE3029](error-catalog.md#ce3029) | `no diagnostic has the code '<name>'` | `--explain` names a code that the compiler does not have |
| [CE3500](error-catalog.md#ce3500) | `library output path must have .slib extension: '<path>'` | A `--lib` build names an `-o` path with no `.slib` extension |
| [CW0002](error-catalog.md#cw0002) | `cannot write LLVM IR to '<path>': <reason>` | `--write-ll` cannot write the `.ll` file. The build is written; the IR is not |
| [CE0152](error-catalog.md#ce0152) | `<function> is marked dont_panic, and this build does not allow it` | A user unit writes the `dont_panic` marker and the build has no `--dont-panic`, or a library that the build uses has the marker and the build has no `--dont-panic` |
| [CE6111](error-catalog.md#ce6111) | `'dont_panic' cannot stand on <position>: <reason>` | The marker is on a lambda, a perk contract method or an extern |
| [CW0003](error-catalog.md#cw0003) | `'<flag>' has no effect <reason>` | The build does not read the flag: `--docs` without `--lib-info`, `--lib-version` without `--lib`, `--keep-object` with `--lib` or on the incremental build, or `--dont-panic` with `--lib-info` or on a build with no function marked `dont_panic` outside the bundled stdlib, or `--dump-shir` / `--dump-slir` with `--lib-info`, or a source file or a build flag with `--explain` |
| [CW0004](error-catalog.md#cw0004) | `<function> is marked dont_panic, but its body has no index to uncheck` | The marker removes no check. For an author only: a user unit and a bundled stdlib unit |

A warning makes the compiler exit 1; an error makes it exit 2.

### Common Errors

#### [CE1001](error-catalog.md#ce1001): Undeclared Identifier

<!-- docs-sweep: error CE1001 -->
```sushi
fn main() i32:
    # ERROR CE1001: use of undeclared identifier 'x'
    println(x)
    return 0
```

**Fix:** Declare variable with `let` before use.

#### [CE1002](error-catalog.md#ce1002): Rebind to Undeclared Variable

<!-- docs-sweep: error CE1002 -->
```sushi
fn main() i32:
    # ERROR CE1002: assignment to undeclared variable 'count'
    count := 5

    return 0
```

**Fix:** Declare with `let` first (`let i32 count = 0`) before rebinding with `:=`.

#### [CE2406](error-catalog.md#ce2406): Use of Destroyed Variable

<!-- docs-sweep: error CE2406 -->
```sushi
fn main() i32:
    let i32[] arr = from([1, 2, 3])
    arr.destroy()

    # ERROR CE2406: use of destroyed variable 'arr'
    println(arr.len())

    return 0
```

The `borrow` pass reports the use. It reads the flow of the function, and it covers a
value of every type. The use gives one diagnostic. (CE2024, the old array-only code, is
retired.)

**Fix:** Don't use a variable after `.destroy()`, or use `.free()` instead. After
`.free()` the array is empty (its length is 0) and you can use it again.

#### [CE2009](error-catalog.md#ce2009): Wrong Argument Count

A built-in method takes a fixed number of arguments, and a miscount is [CE2009](error-catalog.md#ce2009), as on
every other callee. `.realise()` is one example.

<!-- docs-sweep: error CE2009 -->
```sushi
fn get_value() i32 | StdError:
    return Result.Ok(42)

fn main() i32:
    let Result@(i32, StdError) r = get_value()

    # ERROR CE2009: wrong number of arguments: 'Result@(i32, StdError).realise' expects 1, got 0
    let i32 x = r.realise()

    return 0
```

**Fix:** Provide default value: `r.realise(0)`.

#### [CE2503](error-catalog.md#ce2503): .realise() Type Mismatch

<!-- docs-sweep: error CE2503 -->
```sushi
fn get_value() i32 | StdError:
    return Result.Ok(42)

fn main() i32:
    let Result@(i32, StdError) r = get_value()

    # ERROR CE2503: realise() default type mismatch: expected 'i32', got 'string'
    let i32 x = r.realise("wrong")

    return 0
```

**Fix:** Use correct type: `r.realise(0)`.

#### [CE2505](error-catalog.md#ce2505): Assigning Result Without Handling

Assigning a `Result`-returning call directly to a non-`Result` variable is refused, and
the code names the fix:

<!-- docs-sweep: error CE2505 -->
```sushi
fn get_value() i32 | StdError:
    return Result.Ok(42)

fn main() i32:
    # ERROR CE2505: cannot assign Result@(T, E) to non-Result variable without handling
    let i32 x = get_value()

    return 0
```

**Fix:** Use `.realise()`: `let i32 x = get_value().realise(0)`.

#### [CE2507](error-catalog.md#ce2507): Using ?? on an Operand That Is Not a Result

<!-- docs-sweep: error CE2507 -->
```sushi
fn run() i32 | StdError:
    let i32 x = 5

    # ERROR CE2507: `??` takes a `Result@(T, E)`, got 'i32'
    let i32 y = x??

    return Result.Ok(0)

fn main() i32:
    match run():
        Result.Ok(code) -> return code
        Result.Err(_) -> return 1
```

**Fix:** Use `??` only on a `Result@(T, E)`. A `Maybe@(T)` is refused too, because it holds
no error value: write one with `m.or_err(nom e)??`. A user enum with `Ok`/`Err` variants is
not a `Result`, because `??` reads the type and not the names of its variants.

#### [CE0131](error-catalog.md#ce0131): Using ?? in a Bare Body

A callable has an error channel only when its signature writes `| E`, or returns an
explicit `Result@(T, E)`. A BARE body (a function, an extension or perk method, or a lambda
with no `| E`) returns its value directly. It has no error channel, so `??` cannot
propagate an error out of it. `main` is bare, so a `??` in `main` is [CE0131](error-catalog.md#ce0131) too:

<!-- docs-sweep: error CE0131 -->
```sushi
fn might_fail() i32 | StdError:
    return Result.Ok(4)

extend i32 scaled() i32:
    # ERROR CE0131: '??' operator not allowed in an extension method
    let i32 x = might_fail()??
    return self * x

fn main() i32:
    println(3.scaled())
    return 0
```

**Fix:** Handle the Result in the body with `match` or `.realise(default)`, or give the
callable an error channel with `| E`. Then `??` is legal in the body, the call yields
`Result@(T, E)`, and the body spells its success with `return Result.Ok(...)` (a bare
`return value` in a channel body is [CE2030](error-catalog.md#ce2030)). In `main`, handle the Result and return an
exit code, because `main` cannot have a channel ([CE0106](error-catalog.md#ce0106)):

```sushi
fn might_fail() i32 | StdError:
    return Result.Ok(4)

extend i32 scaled() i32 | StdError:
    let i32 x = might_fail()??
    return Result.Ok(self * x)

fn main() i32:
    println(3.scaled().realise(0))
    return 0
```

#### [CE2091](error-catalog.md#ce2091): Result Constructor in a Bare Body

A bare body (a function, a lambda, or an extension or perk method with no `| E`) returns
the value itself. `return Result.Ok(...)` and `return Result.Err(...)` are refused there:

<!-- docs-sweep: error CE2091 -->
```sushi
fn double(i32 x) i32:
    # ERROR CE2091: function 'double' must use a bare 'return <value>'
    return Result.Ok(x * 2)

fn main() i32:
    return double(0)
```

**Fix:** Write `return x * 2`. If the function can fail, write `| E` in its signature, and
then both constructors are legal.

#### [CE0106](error-catalog.md#ce0106): main() Must Return a Bare Integer

`main` returns the exit code of the program. It returns a bare integer type and has no
error channel. A `| E` on `main`, or a `Result@(T, E)` return, is refused:

<!-- docs-sweep: error CE0106 -->
```sushi
# ERROR CE0106: main() function must return a bare integer type (i8-i64, u8-u64)
fn main() i32 | StdError:
    return Result.Ok(0)
```

**Fix:** Write `fn main() i32:` and `return 0`. Handle each failure in the body with
`match` or `.realise(default)`, and return a code for it.

#### [CE3007](error-catalog.md#ce3007): No main() Function

```sushi
# ERROR CE3007: no main() function: an executable needs an entry point
fn helper(i32 a) i32:
    return a + 1
```

**Fix:** Add `fn main() i32:`, or compile the unit as a library with `--lib`. A library must
not carry a `main()` -- that is the mirror error, [`CE3501`](error-catalog.md#ce3501).

#### [CE3008](error-catalog.md#ce3008): Linking Failed

Reported when the C compiler used as the linker exits non-zero -- most often an
`unsafe external` declaration naming a symbol that no linked library provides. The linker's
own output is attached to the diagnostic as notes.

**Fix:** Read the attached notes. An undefined symbol means the link name is wrong or the
library it lives in was not linked.

### Constant Expression Errors

#### [CE0108](error-catalog.md#ce0108): Expression Not Compile-Time Constant

```sushi
fn get_value() i32:
    return 42

# ERROR CE0108: a function call is not a compile-time constant
const i32 X = get_value()
```

**Fix:** Only use compile-time evaluable expressions (literals, arithmetic, bitwise, etc.).

#### [CE0109](error-catalog.md#ce0109): Circular Constant Dependency

```sushi
# ERROR CE0109: circular constant dependency detected: B -> A -> B
const i32 A = B + 1
const i32 B = A + 1
```

**Fix:** Remove circular dependencies between constants.

#### [CE0110](error-catalog.md#ce0110): Unsupported Operation in Constant

```sushi
# ERROR CE0110: unsupported operation 'bitwise & on non-integer type' in constant expression
const f64 INVALID = 3.14 & 2.0  # Bitwise AND on float
```

**Fix:** Use only supported operations for the type (bitwise only on integers).

#### [CE0111](error-catalog.md#ce0111): Invalid Type Cast in Constant

```sushi
# ERROR CE0111: invalid type cast in constant expression from string to i32
const i32 INVALID = "hello" as i32
```

**Fix:** Only cast between compatible numeric types.

#### [CE0112](error-catalog.md#ce0112): Division by Zero

The compiler reads the divisor and it is zero. One compile-time arithmetic answers a
constant and a body alike, so both spellings below are refused. A divisor the compiler
cannot read is ordinary code and is left alone.

```sushi
# ERROR CE0112: division by zero
const i32 INVALID = 100 / 0
```

```sushi
# ERROR CE0112: division by zero
let i32 x = 100 / 0
```

**Fix:** Ensure divisor is non-zero.

### Warnings

#### [CW2001](error-catalog.md#cw2001): Unused Result Value

```sushi
fn get_value() i32 | StdError:
    return Result.Ok(42)

fn main() i32:
    # WARNING CW2001: unused 'Result@(i32, StdError)' value
    get_value()

    return 0
```

**Fix:** Handle result or explicitly discard:
```sushi
let Result@(i32, StdError) r = get_value()  # Store for later
let i32 x = get_value().realise(0)  # Use immediately
```

### Runtime Errors

#### [RE2020](error-catalog.md#re2020): Array Bounds Check Failed

```sushi
fn main() i32:
    let i32[3] arr = [1, 2, 3]
    let i32 i = 10

    # Runtime error: direct indexing out of bounds
    let i32 x = arr[i]

    return 0
```

Direct indexing (`arr[i]`) is checked at runtime and aborts on an out-of-bounds
access. (Use `arr.get(i)`, which returns `Maybe@(i32)`, for safe access instead.)

**Runtime output:**
```
Runtime Error RE2020: array index 10 out of bounds for array of size 3
```

#### [RE2021](error-catalog.md#re2021): Memory Allocation Failed

```
Runtime Error RE2021: memory allocation failed
```

`malloc` or `realloc` answered NULL: the system cannot give the memory. A length limit is
never this error. At `O2` and `O3`, an allocation that the program never uses can be
removed, and then this error does not occur for it (see O2 above).

## Testing

### Test Runner

```bash
# Run all tests: every fixture, every directive
python tests/run_tests.py

# Run only the fixtures that never execute a binary (a fast gate on the diagnostics)
python tests/run_tests.py --compile-only

# Filter tests by the path under tests/
python tests/run_tests.py --filter hashmap
python tests/run_tests.py --filter test_result
```

Each flag SELECTS; none of them makes the checking weaker. A run that selects no fixture
fails, because a run that covered nothing must not report a pass.

### Test Types

**Positive tests** (`test_*.sushi`):
- Must compile successfully (exit code 0)
- The runner runs the executable when the fixture needs it, and checks every `EXPECT_*`
  directive

**Warning tests** (`test_warn_*.sushi`):
- Must compile with warnings (exit code 1)

**Error tests** (`test_err_*.sushi`):
- Must fail compilation (exit code 2)
- Used to verify error detection

### Writing Tests

A fixture lives in a feature directory, `tests/<area>/<feature>/`. Its directives are in
the leading comment block. A positive test that prints must state its output with an
`EXPECT_STDOUT_*` directive:

```sushi
# tests/basic/my_feature/test_my_feature.sushi
# EXPECT_RUNTIME_EXIT: 0
# EXPECT_STDOUT_EXACT: "Test passed: 42\n"
fn main() i32:
    let i32 x = 42
    println("Test passed: {x}")
    return 0
```

```bash
# Run your test
python tests/run_tests.py --filter basic/my_feature/
```

### Test Naming Conventions

- `test_<feature>.sushi` - Positive test
- `test_warn_<feature>.sushi` - Expected warning
- `test_err_<feature>.sushi` - Expected error

A file name must be unique across `tests/`, because the runner reports a fixture by its
name.

---

**See also:**
- [Getting Started](getting-started.md) - Installation and first program
- [Language Reference](language-reference.md) - Complete syntax
- [Compiler Internals](internals/architecture.md) - How the compiler works
