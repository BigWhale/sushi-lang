# Test Metadata Guide for Sushi Language Tests

## Overview

The Sushi test suite supports two modes of testing:

1. **Compilation-only mode** (default): Tests whether code compiles successfully, fails compilation, or generates
warnings
2. **Enhanced runtime mode** (`--enhanced` flag): Also executes compiled binaries and validates runtime behavior

## Output Assertion Convention (REQUIRED)

**Any success-category test (`test_*.sushi`) that calls `print(` or `println(` MUST include at least one
`EXPECT_STDOUT_CONTAINS` or `EXPECT_STDOUT_EXACT` directive in its first 20 lines.**

Rationale: compilation-only mode cannot detect regressions in computed results. A test that prints `"Sum: 42"` but
only validates that it compiled gives no protection against the compiler emitting wrong arithmetic. Runtime assertions
close this gap.

### When to use each assertion form

- `EXPECT_STDOUT_CONTAINS: <substring>` — preferred for most tests. Choose a **computed result** or a unique token
  that identifies the test actually ran successfully (e.g., `Sum: 30`, `All tests passed`, `Value: 42`).
- `EXPECT_STDOUT_EXACT: "<full output>"` — use only for small, fully-deterministic programs where the complete output
  can be expressed in a single quoted string on one line. This form catches extraneous output as well.
- Multiple `EXPECT_STDOUT_CONTAINS` directives are allowed; all must be present in stdout.

### When NOT to add a stdout assertion

- `test_err_*` files — their compilation fails, so there is no binary to run.
- `test_warn_*` files, when the warning is the subject. A `test_warn_*` binary runs only when the file has a
  runtime directive: `EXPECT_STDOUT_EXACT`, `EXPECT_STDOUT_CONTAINS`, `EXPECT_RUNTIME_EXIT`, `EXPECT_NO_LEAKS`,
  `EXPECT_NO_OPEN_FDS` or `EXPECT_NO_OVERREAD`. Then the runner checks each of them (#1253).
- Tests with no print statements (compilation-only is sufficient).
- Tests that produce nondeterministic output: HashMap/`.keys()`/`.values()`/`.entries()` iteration order, pointer
  addresses, RAII debug addresses, platform-specific float formatting. For those, either choose a stable substring
  or skip with a comment explaining why.
- Tests that crash (SIGSEGV/abort) due to known compiler bugs — add to `RUNTIME_QUARANTINE` in
  `tests/enhanced_test_runner.py` and file a GitHub issue.

### Lowering the coverage ratchet

The pytest unit test `tests/unit/test_stdout_coverage.py` tracks a `BASELINE` constant (the count of in-scope tests
that print but lack an assertion). After backfilling a new directory, run
`uv run --extra dev pytest tests/unit/test_stdout_coverage.py` to confirm it passes, then lower `BASELINE` to the
new gap count and commit.

All happy path tests (`test_*.sushi`, not `test_err_*` or `test_warn_*`) should include metadata to support enhanced
runtime validation.

## Metadata Format

Metadata is specified using special comments at the top of the test file (within the first 20 lines). These directives
configure expected runtime behavior for validation.

The runner reads a fixture as bytes and decodes only its leading comment block, which
must be UTF-8. A later line can hold any byte. A fixture whose directive block holds a
byte that is not UTF-8 FAILS; it never passes with its directives unread.

A line of the leading comment block that starts with an upper-case name of four or more
characters (`^[A-Z][A-Z0-9_]{3,}`, a whole word) IS a directive, and the runner reads it
or FAILS the fixture with a message that names the line. So these fail:

- a name that is in neither directive table (`# EXPECTED_OUTPUT: 42`, `# NOTE: ...`);
- a valued directive with no `:` (`# EXPECT_STDERR_EMPTY`, `# EXPECT_RUNTIME_EXIT 3`);
- a flag directive followed by text that is not `: value` (`# EXPECT_NO_LEAKS true`).

A line that starts with a diagnostic code (`CE`, `CW`, `RE` or `NE` and four digits, as
in `# CE2510: ...`) is prose. Other prose must not start with an upper-case word: write
`# Note: ...`, not `# NOTE: ...`. The known names are the rows of `VALUED_DIRECTIVES`
and `FLAG_DIRECTIVES` in `tests/test_metadata.py`, and nothing else.

Every gate that scans the corpus reads it through `corpus_files` and `corpus_text` in
`tests/test_metadata.py`. `corpus_files` gives files only (a directory named `x.sushi` is
not a source). A file that is not UTF-8 is allowed only when a `test_err_` fixture in the
SAME directory declares CE3017 (the code of an unreadable source) in its directives; for
such a file, `corpus_text` gives the leading comment block alone. Any other file that is
not UTF-8 fails the gate that reads it.

### Basic Metadata Directives

#### EXPECT_RUNTIME_EXIT

Specifies the expected exit code from the compiled binary.

```sushi
# EXPECT_RUNTIME_EXIT: 0
```

- Common values: `0` (success), non-zero for error conditions
- If not specified, the test runner defaults to expecting exit code 0

#### EXPECT_STDOUT_CONTAINS

Validates that stdout contains a specific string. Can be specified multiple times.

```sushi
# EXPECT_STDOUT_CONTAINS: "All tests passed"
# EXPECT_STDOUT_CONTAINS: "Result: 42"
```

- Supports escape sequences: `\n` (newline), `\t` (tab)
- Quotes are optional but recommended for clarity
- Multiple directives check for multiple strings (all must be present)

#### EXPECT_STDOUT_EXACT

Validates that stdout matches exactly (useful for precise output verification).

```sushi
# EXPECT_STDOUT_EXACT: "Hello World\nDone\n"
```

- Supports escape sequences
- Mutually exclusive with `EXPECT_STDOUT_CONTAINS` (use one or the other)

#### EXPECT_STDERR_CONTAINS

Validates that stderr contains specific content.

```sushi
# EXPECT_STDERR_CONTAINS: "Warning: deprecated feature"
```

- Supports escape sequences
- Can be specified multiple times
- The stream depends on the category. For a `test_err_*` / `test_warn_*` test it
  asserts against the COMPILER's stderr only, so you can pin a diagnostic's message
  text; the runtime check does not read it, also when a `test_warn_*` binary runs.
  For every other test it asserts against the program's stderr (#1253).

#### EXPECT_STDERR_LACKS

Validates that stderr does NOT contain a text.

```sushi
# EXPECT_STDERR_LACKS: "this is a bug in the Sushi compiler"
```

- Supports escape sequences
- Can be specified multiple times
- It reads the stream that `EXPECT_STDERR_CONTAINS` reads: the COMPILER's stderr for a
  `test_err_*` / `test_warn_*` test, the program's stderr for every other test. It pins
  what a diagnostic must not print, which no positive check can state when the text that
  must not come follows the text that must.

#### EXPECT_STDERR_EMPTY

Validates that stderr produces no output.

```sushi
# EXPECT_STDERR_EMPTY: true
```

- Common for happy path tests
- Values: `true`, `yes`, `1` (case-insensitive). The value is REQUIRED: the bare
  `# EXPECT_STDERR_EMPTY` fails the fixture.
- It reads the stderr of the binary, on the runtime path.

#### EXPECT_NO_LEAKS

Asserts the compiled binary leaks no heap memory. The runner re-runs the binary under the
malloc-interposer (`tests/leakcheck/leakcheck.c`, preloaded via `DYLD_INSERT_LIBRARIES` on
macOS / `LD_PRELOAD` on Linux); the interposer prints its outstanding byte balance at exit
and any non-zero balance fails the test.

```sushi
# EXPECT_NO_LEAKS: true
```

- Values: `true`, `yes`, `1` (case-insensitive). The **bare** form with no colon --
  `# EXPECT_NO_LEAKS` -- also means true.
- **Enforced by every `--enhanced` run** that executes the test. It is not opt-in at the
  command line; the directive is the opt-in.
- `--leaks-only` selects *only* the tests carrying this directive and runs the identical
  check. It is a faster gate over the same assertion, not a stronger one.
- Only allocations made by the program's own code are counted (backend output plus the
  merged stdlib), so a correct RAII program nets exactly zero -- there is no baseline to
  subtract.
- If the interposer cannot be built, fails to load, or the run times out, the assertion is
  **skipped and reported** (with the test name and the reason in the summary), never
  silently passed. **A skip FAILS the run**: a run that asserted nothing must not report a
  pass. `--allow-leak-skips` is the one escape, for a platform that cannot check at all.
- A `test_warn_*` test may carry it: a warning test that declares a runtime directive
  runs its binary, and that is the only way to leak-check a warned-but-legal construct
  such as shadowing an owning binding.

#### EXPECT_NO_OPEN_FDS

Asserts the compiled binary holds no open **descriptor** at exit -- a file or a socket it
opened and never closed.

```sushi
# EXPECT_NO_OPEN_FDS: true
```

**This is not what `EXPECT_NO_LEAKS` checks.** The malloc interposer counts BYTES, so a
program that opens a file and never closes it reports a perfectly clean byte balance. A
handle test gets no coverage from the leak directive at all; this is the half that sees
it, and the two are declared independently.

- Values: `true`, `yes`, `1` (case-insensitive). The **bare** form with no colon --
  `# EXPECT_NO_OPEN_FDS` -- also means true.
- Same enforcement as `EXPECT_NO_LEAKS`: every `--enhanced` run that executes the test.
- **One re-run answers both.** The check rides the same interposer, which counts the
  per-process fd directory (`/dev/fd` on macOS, `/proc/self/fd` on Linux) in its
  constructor and again at exit and reports the delta. Descriptors 0, 1 and 2 are
  excluded, and so is the handle the count itself holds. Deliberately no shim of its own:
  two shims would be two build steps racing to link onto one path, which is already why
  `pytest` and `run_tests.py --enhanced` must not run at the same time.
- If the interposer is too old to report the field, or the fd directory cannot be read,
  the assertion is **skipped and reported**, never silently passed -- the rule the byte
  half follows.
- Reported BEFORE the byte balance when both are declared: a leaked descriptor is the
  defect the byte gate cannot see, so it must not be shadowed by it.
- `--leaks-only` does not select on this directive; it selects on `EXPECT_NO_LEAKS`.
  Declare both on a test that should be covered by that faster gate too.

#### EXPECT_NO_OVERREAD

Asserts that the compiled binary reads and writes only inside its heap blocks (#1399).

```sushi
# EXPECT_NO_OVERREAD: true
```

A normal heap block has mapped memory after its end. A read one byte past the end gives a
wrong byte, and the program continues. Thus `EXPECT_NO_LEAKS` cannot see an over-read.

- Values: `true`, `yes`, `1` (case-insensitive). The **bare** form with no colon --
  `# EXPECT_NO_OVERREAD` -- also means true.
- The directive uses the same re-run under the interposer as `EXPECT_NO_LEAKS` and
  `EXPECT_NO_OPEN_FDS`. The runner sets `SUSHI_LEAKCHECK_GUARD=1` for that run, and the
  interposer is then in its guard mode: each block that the program allocates comes from
  `mmap`, ends exactly at the end of its last readable page (no rounding of the size), and
  the next page is `PROT_NONE`. A read or a write one byte past the end of the block gives
  SIGSEGV (SIGBUS on macOS).
- A run that the guard mode stops with SIGSEGV or SIGBUS FAILS, with the text
  `Overread check: killed by <signal> in the guard mode of the interposer
  (SUSHI_LEAKCHECK_GUARD=1): the program read or wrote outside a heap block`.
- The run is also the leak run: it checks the byte balance, the double frees and (with
  `EXPECT_NO_OPEN_FDS`) the descriptors, as the other two directives do.
- An interposer that does not report `guard=1` is a stale build: the assertion is
  **skipped and reported**, never silently passed.
- The mode costs one `mmap` and one `munmap` for each allocation, so it is opt-in for each
  fixture. A developer can export `SUSHI_LEAKCHECK_GUARD=1` to run every leak run of a
  selection in the mode.
- A guard block is only as aligned as its size: a block of 13 bytes starts at an odd
  address.
- Linux limits the mappings of a process (`vm.max_map_count`, about 32k live guard
  blocks). Past that limit a block comes from the allocator: it is counted, but it has no
  guard page. `SUSHI_LEAKCHECK_GUARD_LIMIT=<n>` sets a lower limit, for a test.

### Compilation Diagnostics Directives

#### EXPECT_ERROR_CODE

Asserts that the compiler emits a specific diagnostic code (e.g. `CE2007`) for an
`test_err_*` / `test_warn_*` test. Enforced on the compilation path, alongside the
exit-code check (2 for errors, 1 for warnings) -- so the test proves not just *that*
compilation failed but *which* diagnostic fired.

```sushi
# EXPECT_ERROR_CODE: CE2007
```

- Accepts a single code, a comma/space separated list, or the directive repeated
  for multi-error compiles. Every listed code must appear in stderr.

  ```sushi
  # EXPECT_ERROR_CODE: CE2044, CE2049
  ```

- Matches the bare code token (`CE2007`), which is ANSI-independent; the runner
  forces `NO_COLOR` so the token is never split by color escapes.
- Prefer this over `EXPECT_STDERR_CONTAINS` for error/warning tests: the code is
  stable, whereas message text is brittle.
- It is a SUBSTRING check: a fixture that expects `CE2009` also passes when the
  compiler prints `CE2001` beside it. Use `EXPECT_ERROR_CODES_EXACT` to pin the codes and their counts.

#### EXPECT_ERROR_CODES_EXACT

Asserts the WHOLE multiset of diagnostic codes the compiler printed, warnings included,
for a `test_err_*` / `test_warn_*` test. A code that is missing fails the test, a code
that is printed and not listed fails it, and so does a code that is printed more times
or fewer times than it is listed.

```sushi
# EXPECT_ERROR_CODES_EXACT: CE2009
# EXPECT_ERROR_CODES_EXACT: CW1001, CE1001, CE2002
```

- A comma/space separated list; the directive may be repeated, and the lists add up
- It compares MULTISETS (#1060): `CE0112` means exactly one CE0112, and
  `CE0112, CE0112` means two. A warning is counted the same way. A code that the
  compiler prints twice for one fault is a duplicate diagnostic: do not list it twice
  to make the fixture pass
- A code is read from the head of each diagnostic (`error [CE1001]`,
  `warning [CW1001]`); a code inside a message or a note does not count
- The failure names each code whose count is different, with both counts
  (`CE0112: expected 1, printed 2`)

#### EXPECT_IR_HOLDS / EXPECT_IR_LACKS

Asserts a text in the emitted LLVM IR of ONE function. Use it for a rule that the output
of the program cannot show, for example a bounds check that `dont_panic` removes.

```sushi
# COMPILER_FLAGS: --dont-panic
# EXPECT_IR_LACKS: read_dynamic _bounds_fail
# EXPECT_IR_HOLDS: read_dynamic_checked _bounds_fail
```

- The value is `<function> <text>`. The text is a substring of the body of the function
- The function is its source name. The runner finds the symbol that is the name, or the
  name after its unit (`prog$read_dynamic`). No symbol, or two symbols, fail the fixture
- The runner adds `--write-ll --no-incremental` to the compilation and reads the `.ll`
  file. That file holds the module after the driver links and OPTIMIZES it, at the
  `--opt` level of the build (the default level, `mem2reg`, runs SROA). A fixture that
  needs the IR before optimization adds `# COMPILER_FLAGS: --opt none`. A program of more
  than one unit gets the one-module build too
- Put a marked function and an unmarked twin in one fixture, and assert both. The twin
  proves that the text is there when the rule does not apply
- The directive may be repeated. A fixture that does not compile has no IR, and fails

#### EXPECT_IR_FUNCTION / EXPECT_IR_NO_FUNCTION

Asserts that the emitted LLVM IR defines a function, or defines no function, whose symbol
matches a pattern. Use it for a rule about which copies the compiler makes, for example
that an extension copy is not made when no call reaches it.

```sushi
# EXPECT_IR_FUNCTION: Box__i32_tag
# EXPECT_IR_NO_FUNCTION: Box__string_tag
# EXPECT_IR_NO_FUNCTION: *_enumerate
# EXPECT_IR_NO_FUNCTION: *left$Pack__string_tag
```

- The value is one glob pattern (`*` and `?`), matched with case. A value with a space
  is refused
- A pattern with no `$` is matched to the STEM of each symbol. The stem is the text after
  the last `$`, so after the unit: `prog$Box__i32_tag` has the stem `Box__i32_tag`, and
  `collections$iter$List__i32_enumerate` has the stem `List__i32_enumerate`
- A pattern with a `$` is matched to the full symbol, so it can name the unit too. A `/`
  in a unit name is a `$` in the symbol (`units/left` gives `units$left$...`). Use this
  form when two units each have a copy with one stem
- The stem of an extension copy is `<receiver>_<method>`, as `extension_symbol` spells it
  (`sushi_lang/semantics/generics/name_mangling.py`): `Box@(string)` becomes
  `Box__string`, `i32[]` becomes `arr__i32`. A method-level type argument adds
  `__<argument>`. A free function and a generic function copy have the stem of their
  name (`ident__i32`)
- `EXPECT_IR_FUNCTION` asks for at least one match, `EXPECT_IR_NO_FUNCTION` for none.
  An absence is true also for a spelling that is wrong. So put a twin
  `EXPECT_IR_FUNCTION` beside an absence where you can, with the same spelling for an
  instance that the program makes
- The runner adds `--write-ll --no-incremental`, as for `EXPECT_IR_HOLDS`. The directive
  may be repeated

#### EXPECT_IR_GLOBAL / EXPECT_IR_NO_GLOBAL

Asserts that the emitted LLVM IR defines a global, or defines no global, whose symbol
matches a pattern. Use it for a rule about which globals the compiler makes, for example
that a `const` gets no global of its own.

```sushi
# COMPILER_FLAGS: --opt none
# EXPECT_IR_NO_GLOBAL: helpers$TABLE
# EXPECT_IR_GLOBAL: .const.*
```

- The pattern is read as for `EXPECT_IR_FUNCTION`: one glob, the STEM of a symbol when it
  has no `$`, the full symbol when it has one
- A global is a line `@<symbol> = ...` of the IR. A declaration (`external global`, with no
  initializer) defines nothing, so the declaration of a `var` of another unit does not
  match. A function is no global
- `EXPECT_IR_GLOBAL` asks for at least one match, `EXPECT_IR_NO_GLOBAL` for none. Put a
  twin `EXPECT_IR_GLOBAL` beside an absence where you can
- The IR is the module after the optimizer, and Global DCE removes a global that nothing
  reads at `O1` and above. So a fixture about a global usually adds
  `# COMPILER_FLAGS: --opt none`
- The runner adds `--write-ll --no-incremental`, as for `EXPECT_IR_HOLDS`. The directive
  may be repeated

#### EXPECT_BINARY_SYMBOL / EXPECT_BINARY_NO_SYMBOL

Asserts that the linked binary defines a symbol, or defines no symbol, that matches a
pattern. Use it for a rule about the link, for example that the link removes a method
that no call reaches.

```sushi
# EXPECT_BINARY_SYMBOL: i32_gcd
# EXPECT_BINARY_NO_SYMBOL: i32_lcm
```

- The pattern is read as for `EXPECT_IR_FUNCTION`: one glob, the STEM of a symbol when it
  has no `$`, the full symbol when it has one
- The runner reads the defined symbols of the binary with `nm -U` (macOS) or
  `nm --defined-only` (Linux), after a successful build and before the run. On macOS it
  removes the one leading `_` of each symbol
- `EXPECT_BINARY_SYMBOL` asks for at least one match, `EXPECT_BINARY_NO_SYMBOL` for none.
  Put a twin `EXPECT_BINARY_SYMBOL` beside an absence where you can
- The directive may be repeated

#### EXPECT_DUMP_SHIR / EXPECT_DUMP_SLIR

Compares a dump of the program with a golden file beside the fixture:
`EXPECT_DUMP_SHIR` reads the `--dump-shir` dump, and `EXPECT_DUMP_SLIR` reads the
`--dump-slir` dump (`docs/design/ir.md`, 11.3).

```sushi
# EXPECT_DUMP_SHIR: main.shir
# EXPECT_DUMP_SLIR: main.slir
```

- The value is the name of a file in the directory of the fixture. It ends in `.shir` or
  `.slir`, and it has no directory part. Each directive may stand once
- The comparison is exact, byte for byte. A difference fails the fixture and shows a diff
- The runner compares each dump that the compile wrote also when the exit code or another
  check is wrong. The fixture fails for that check, and a dump that differs is reported
  beside it
- The runner adds the dump flag to the compile, with a path in the run's own directory
  (`--dump-shir <path>`), and the compiler writes the dump to that path. The compile goes
  on as usual, so every other directive of the fixture still holds
- The runner owns the two flags: `COMPILER_FLAGS` refuses `--dump-shir` and `--dump-slir`
- A missing golden file fails the fixture. Run it with `--bless` to write the file, and
  read the new file in the diff as you read code
- The dump must not change with `PYTHONHASHSEED`. After the main run, the runner step
  `golden_seed_gate` starts a second fork-server with another pinned seed, compiles each
  golden fixture of the selection again under it, and compares each dump again. The step
  judges the dumps alone: the other checks of a fixture are the main run's. The step
  prints both seeds (`Golden seed gate (main seed 0, gate seed 1): ...`); a selection with
  no golden fixture prints its skip

### Advanced Metadata Directives

#### TIMEOUT_SECONDS

Override the default test timeout (default: 10 seconds). It is the limit of the run of the
binary, not of the compilation.

```sushi
# TIMEOUT_SECONDS: 10
```

#### COMPILE_TIMEOUT_SECONDS

Override the limit of each compilation of the fixture (default: 30 seconds). Use it only for
a fixture that tests the time of a large compilation.

```sushi
# COMPILE_TIMEOUT_SECONDS: 60
```

#### No TEST_TYPE directive

The file name prefix sets the category of a test (`test_err_`, `test_warn_`, and the
others). There is no `TEST_TYPE` directive: the runner did not read it, so it was
removed (#1043). A `TEST_TYPE` line is an unknown directive and fails its fixture.

#### CMD_ARGS

Provide command-line arguments to the compiled binary.

```sushi
# CMD_ARGS: --verbose input.txt
```

- The runner splits the value on white space. Each part is one argument
- In an argument, `\xNN` (two hexadecimal digits) is the byte NN, and `\\` is one
  backslash. The runner gives the binary the exact bytes, also a byte that is not UTF-8.
  Every other backslash stays as written
- A `\x` that two hexadecimal digits do not follow (`\x4`, `\xg0`) fails the fixture. Write
  `\\x` for the text `\x`. `\x00` also fails the fixture, because argv and the environment
  cannot hold a NUL byte
- The runner splits the value before it reads an escape, so `\x20` is a space inside one
  argument

```sushi
# CMD_ARGS: a\x20b c\xffd
```

The binary gets two arguments: `a b`, and the three bytes `63 ff 64`.

#### STDIN_INPUT

Provide standard input to the compiled binary.

```sushi
# STDIN_INPUT: "line1\nline2\nline3\n"
```

- Supports escape sequences
- Useful for testing interactive programs

#### TEST_ENV

Set environment variables for the compiled binary.

```sushi
# TEST_ENV: HOME=/home/trillian
# TEST_ENV: USER=trillian
```

- One `KEY=VALUE` per directive; repeat the directive to set several variables
- In the value, `\xNN` is the byte NN and `\\` is one backslash, as in `CMD_ARGS`
  (`# TEST_ENV: NAME=x\xfey` gives the bytes `78 fe 79`). A bad `\x` and `\x00` fail the
  fixture, as in `CMD_ARGS`
- Merged over the runner's own environment (the test's values win)
- The runner sets `SUSHI_HASH_SEED=0`, so a hash and the order of a `HashMap` are the same on
  each run. `TEST_ENV_UNSET: SUSHI_HASH_SEED` gives the binary a random seed (#1574)
- Also applied to the `EXPECT_NO_LEAKS` re-run, so both runs see the same environment
- Use it instead of baking the developer's host environment into an expected-stdout
  snapshot: a test that prints `getenv("HOME")` is otherwise unreproducible

#### TEST_ENV_UNSET

Remove a variable from the environment of the compiled binary.

```sushi
# TEST_ENV: CLICOLOR_FORCE=1
# TEST_ENV_UNSET: NO_COLOR
# TEST_ENV_UNSET: TERM
```

- One variable name per directive; repeat the directive to remove several variables. A
  value that is not one name (`A B`, `A=1`) fails the fixture
- The binary gets the environment of the shell that starts the runner. `TEST_ENV` can
  only add or change a variable, so a variable that the developer exports (for example
  `NO_COLOR`) can change the result of a fixture. Remove each variable that the program
  reads and that the fixture does not set
- The runner removes the variables, then applies `TEST_ENV`. A name in both directives
  fails the fixture
- Also applied to the `EXPECT_NO_LEAKS` re-run

#### TEST_CWD

Run the compiled binary in a specific working directory.

```sushi
# TEST_CWD: /
```

- With no `TEST_CWD`, the binary runs in an empty scratch directory of its own, inside the
  run's temporary directory. A relative path that the program writes goes there, and the
  runner deletes it after the fixture
- A relative `TEST_CWD` is read from the project root: `# TEST_CWD: .` is for a program
  that reads files of the checkout
- Makes `getcwd()`-style output host-independent
- Also applied to the `EXPECT_NO_LEAKS` re-run

#### ONLY_ON

Run the fixture on one platform only: `linux` or `macos`.

```sushi
# ONLY_ON: linux
```

- Use it only for a behaviour that one platform cannot have. For example, macOS (APFS)
  refuses a file name that is not UTF-8, so a fixture about such a directory entry can
  run on Linux only
- On another platform the runner does not compile or run the fixture. It reports the
  fixture as NOT APPLICABLE: not a pass and not a fail. The summary line
  `Not applicable: N` and the JSON fields `not_applicable` and `not_applicable_tests`
  give the count and the names
- On its own platform the directive changes no check of the fixture
- A run whose selected fixtures are ALL not applicable fails, as a run that selects no
  fixture fails
- A fixture that is not applicable runs no leak check, so it adds nothing to the count of
  the leak checks and nothing to the skipped leak checks. The golden seed gate steps over it
- A different value (for example `windows`) fails the fixture

#### COMPILER_FLAGS

Append flags to the `./sushic` command line, so a fixture can exercise a diagnostic that
lives behind a compiler flag.

```sushi
# COMPILER_FLAGS: --warn-missing-docs
```

- Several flags on one line, or repeat the directive
- Applied by both runners, the compilation-only one and the enhanced one
- A flag the RUNNER owns is refused with a printed warning: `-o`, `--lib`, `--lib-info`,
  `--clean-cache`, `--build-stdlib` and `--cache-dir` decide the output path, the build
  kind and the cache, so a fixture that changed one would break the run rather than test
  anything. The one exception is `--lib` in a fixture that has `OUTPUT_PATH`: that fixture
  names its own output, so the build kind is its own too
- Pair the fixture with a second one that carries the same source and NO directive. The
  quiet twin is what proves the flag is a gate; without it a lint that became always-on
  would pass both ways

#### The overflow mode of the corpus, and NO_OVERFLOW_FLAG

The compiler default is `--overflow=wrap`. The corpus runs in `trap` mode: the runner
adds `--overflow=trap` to each build of a fixture (the build of the fixture, the second
build of a rebuild fixture, and each library build of the `BUILD_LIB` family), unless the
flags of that build spell `--overflow` (`COMPILER_FLAGS`, `REBUILD_FLAGS`, `LIB_FLAGS`).
So a fixture that expects RE2032 needs no flag, and a fixture that expects a wrap spells
`# COMPILER_FLAGS: --overflow=wrap`.

`NO_OVERFLOW_FLAG` is the one way to build with no `--overflow` flag, so that the fixture
sees the compiler default:

```sushi
# NO_OVERFLOW_FLAG
```

- It applies to each build of the fixture.
- A fixture that has `NO_OVERFLOW_FLAG` and also spells `--overflow` in a flag directive
  fails: the two directives say different things.
- Use it only to prove the default (`tests/arithmetic/overflow_mode/test_run_default_mode_wraps.sushi`).

#### The level of a run, and NO_OPT_FLAG

A fixture builds at the compiler default level (`mem2reg`), unless `COMPILER_FLAGS` spells
`--opt`. The runner option `--opt LEVEL` (`python tests/run_tests.py --opt O2`) adds
`--opt=LEVEL` to each build of a fixture (the build of the fixture, the second build of a
rebuild fixture, and each library build of the `BUILD_LIB` family), unless the flags of that
build spell `--opt` (`COMPILER_FLAGS`, `REBUILD_FLAGS`, `LIB_FLAGS`). A fixture's own
`--opt` always wins.

At a level other than the compiler default, a fixture with `EXPECT_IR_HOLDS`,
`EXPECT_IR_LACKS`, `EXPECT_IR_FUNCTION`, `EXPECT_IR_GLOBAL` or `EXPECT_BINARY_SYMBOL` is
NOT APPLICABLE: the runner
does not compile it, and the summary gives the reason. These directives read the IR of a
named function or global at the level of the fixture, and the optimizer can remove it. A
fixture that spells `--opt` in `COMPILER_FLAGS`, or has `NO_OPT_FLAG`, still runs.
`EXPECT_IR_NO_FUNCTION`, `EXPECT_IR_NO_GLOBAL` and `EXPECT_BINARY_NO_SYMBOL` always run.

`NO_OPT_FLAG` is the one way to build with no `--opt` flag in such a run, so that the
fixture stays at the compiler default:

```sushi
# NO_OPT_FLAG
```

- It applies to each build of the fixture.
- A fixture that has `NO_OPT_FLAG` and also spells `--opt` in a flag directive fails: the
  two directives say different things.
- Use it for a fixture whose result is correct at the compiler default only. Example: a
  request of about 2^62 bytes that the program never uses must stop with RE2021, but at
  `O2` and `O3` the optimizer removes the allocation and its failure path
  (`tests/array/i64_length/test_list_reserve_past_memory_fails.sushi`).

### Directory Fixtures: the Rebuild and the Working Directory

A fixture that needs more than one file, a second compilation or its own working
directory lives in a directory of its own, for example `tests/cache/<name>/`. The
fixture is the one `test_*.sushi` file there; the other `.sushi` files are the units it
imports. The runner never compiles in the tree: it copies the fixture's directory to a
temporary directory and compiles, runs and rebuilds the copy. `--cache-dir` stays the
runner's flag, and the runner gives each such fixture a cache of its own.

#### The rebuild form (`v2/`)

When the fixture's directory holds a `v2/` directory, the fixture is a rebuild fixture:

1. The runner compiles the copy. The compilation must succeed (exit 0 or 1), and every
   unit must report `[rebuilt]`, because the cache is new.
2. It copies each file of `v2/` over its namesake in the copy.
3. It compiles again, with the same cache. This second compilation, and its binary, are
   what the ordinary directives (`EXPECT_STDOUT_EXACT`, `EXPECT_ERROR_CODE`, the exit code
   of the file name, ...) describe.

`v2/` is data, never a fixture: the collector steps over it, and it may not hold the
fixture file itself, because the one set of directives describes both steps.

```sushi
# EXPECT_STDOUT_EXACT_BEFORE_REBUILD: "3 4\n"
# EXPECT_STDOUT_EXACT: "3 4\n"
# EXPECT_REBUILT: geo, test_cache_struct_shape
# EXPECT_CACHED: other
```

- `EXPECT_STDOUT_EXACT_BEFORE_REBUILD` -- the exact stdout of the FIRST binary, which
  must also exit 0. It proves that the change `v2/` makes is visible.
- `EXPECT_REBUILT` / `EXPECT_CACHED` -- the units the SECOND compilation reports as
  `[rebuilt]` and `[cached]` in its code-generation report. A unit name is the one the
  compiler prints: the file stem for a unit of the program (`geo`), the module name for a
  stdlib module (`fixture/limits`), and `lib/<lib>/<unit>` for a unit of a source
  library. A comma/space separated list; the directive may be repeated. When either is
  present, every unit the compiler reports must be named in one of the two, so an
  unexpected rebuild fails the fixture too.
- `REBUILD_FLAGS` -- extra `sushic` flags for the SECOND compilation alone (for example
  `--overflow=wrap`). It proves that a flag in the cache key rebuilds the units. A flag
  the runner owns is refused, as in `COMPILER_FLAGS`, and `--lib` is refused too.
- A rebuild directive in a fixture whose directory holds no `v2/` fails the fixture.

#### RUN_IN_FIXTURE_DIR

```sushi
# RUN_IN_FIXTURE_DIR
```

- The runner starts `sushic` from the copy of the fixture's directory, with the bare
  file name as the source path, the way a user does. The `sushic` wrapper passes that
  directory to the compiler in `SUSHI_CWD`.
- The runner passes no `--cache-dir`, unless the fixture has `FIXTURE_CACHE_DIR`: the
  compiler picks its own cache, as it does for a user, and that cache is in the copy.
- The binary also runs in the copy, unless `TEST_CWD` names another directory.
- `-o` stays the runner's, and it is an absolute path outside the copy, unless the fixture
  has `OUTPUT_PATH`.

#### FIXTURE_CACHE_DIR

```sushi
# RUN_IN_FIXTURE_DIR
# FIXTURE_CACHE_DIR: relcache
```

- The runner passes `--cache-dir relcache` exactly as written. It is a RELATIVE path, and
  the compiler resolves it against the directory the compiler starts in: the copy.
- It needs `RUN_IN_FIXTURE_DIR`. In any other fixture the compiler starts in the
  checkout, and a relative cache would go into the runner's own tree.
- An absolute path, or a path with a `..` part, fails the fixture.

#### EXPECT_PATH_EXISTS / EXPECT_PATH_ABSENT

```sushi
# EXPECT_PATH_EXISTS: relcache/libsrc/geolib
# EXPECT_PATH_ABSENT: __sushi_cache__
```

- Paths relative to the fixture's copy. A comma/space separated list; the directive may
  be repeated. Either directive gives the fixture a copy of its own.
- The runner reads them ONCE, after the fixture's LAST compiler invocation (the
  `THEN_CLEAN_CACHE` one when the fixture has it) and before the binary runs.
- The compilation must first pass its other compilation checks.
- An absolute path, or a path with a `..` part, fails the fixture.

#### OUTPUT_PATH

```sushi
# OUTPUT_PATH: nodir/out
# EXPECT_ERROR_CODES_EXACT: CE3019
# EXPECT_STDERR_CONTAINS: "is not a directory"
```

- The runner passes `-o <the fixture's copy>/nodir/out`. With `RUN_IN_FIXTURE_DIR`, it
  passes the relative spelling `-o nodir/out`, and the compiler resolves it against the
  copy. The directive gives the fixture a copy of its own.
- The runner never creates the parent of the path. A parent that the fixture's directory
  does not hold is missing; a parent that is a file of the fixture's directory (`afile/out`
  beside a file `afile`) is a file. That parent is the subject of the test.
- `--lib` in `COMPILER_FLAGS` is accepted in such a fixture (`OUTPUT_PATH: nodir/x.slib`
  with `COMPILER_FLAGS: --lib --lib-version 1.0.0`). A library has no binary to run, so a
  library fixture that would run one (a success fixture, or a `test_warn_` fixture with a
  runtime directive) fails before it compiles.
- A fixture that expects success writes its output at the path: its directory must hold
  the parent (for example a directory `out/` for `OUTPUT_PATH: out/x`). The runtime
  directives describe the binary at that path, and `EXPECT_PATH_EXISTS: out/x` can read
  it. A missing parent then fails the fixture with the compiler's CE3019.
- An empty path, an absolute path, or a path with a `..` part fails the fixture.

#### THEN_CLEAN_CACHE

```sushi
# RUN_IN_FIXTURE_DIR
# EXPECT_PATH_EXISTS_BEFORE_CLEAN: __sushi_cache__/units
# THEN_CLEAN_CACHE: bare
# EXPECT_PATH_ABSENT: __sushi_cache__
```

- After the compilation passes its checks, the runner starts `sushic` one more time, in the
  same directory, with the same environment and the same `--cache-dir` (the
  `FIXTURE_CACHE_DIR` one, or none):
  - `bare`: `sushic --clean-cache`. It must exit 0.
  - `source`: `sushic --clean-cache <source> -o <binary> <COMPILER_FLAGS>`, which cleans
    and then builds again. It must exit as the compilation must. Its binary is the one the
    runtime directives describe, and its code-generation report is the one
    `EXPECT_REBUILT` / `EXPECT_CACHED` read. So these two need no `v2/` here. For `bare`,
    they read the report of the compilation.
- `EXPECT_PATH_EXISTS_BEFORE_CLEAN` -- paths of the copy that must exist after the
  compilation and BEFORE the clean. It proves that the clean removed something that was
  there. It needs `THEN_CLEAN_CACHE`.
- The runner fails the fixture if the checkout's own `__sushi_cache__/` was there before
  the clean and is gone after it.
- It needs `RUN_IN_FIXTURE_DIR`. A value other than `bare` or `source` fails the fixture.

#### FIXTURE_SUSHI_HOME

```sushi
# FIXTURE_SUSHI_HOME: home
# EXPECT_PATH_EXISTS: home/cache/compiler/stdlib
```

- The runner sets `SUSHI_HOME` to this directory of the fixture's copy for each compile of
  the fixture (the libraries of the BUILD_LIB family, the clean and the second build
  included). The per-user cache of the compiler (`$SUSHI_HOME/cache/compiler/`) is then the
  fixture's own, and no other fixture can fill it.
- With no such directive, each compile of the run has the run's own home, in the run's
  temporary directory. A run never writes the home directory of the user.
- Use it in each fixture that reads what the per-user cache does: the objects of the
  bundled stdlib units are there, not in the project cache.
- The fixture may commit a home (a stale cache, for example). The runner removes the group
  and other write bits of each entry of the copy of the home, because the compiler does not
  trust a cache that another user can write, and a checkout with umask 002 sets these bits.
- An empty path, an absolute path, or a path with a `..` part fails the fixture.

#### SECOND_BUILD_IN

```sushi
# FIXTURE_SUSHI_HOME: home
# SECOND_BUILD_IN: elsewhere/deeper
# EXPECT_CACHED: test_two_dirs, sys/process
```

- After the compilation passes its checks, the runner compiles the fixture again, from
  this directory of the copy (the runner makes it). The source and the `-o` path are
  absolute; the cache and the environment are those of the first compilation. Only the
  working directory changes.
- The second compilation must exit as the first must. Its binary is the one the runtime
  directives describe, and its code-generation report is the one `EXPECT_REBUILT` /
  `EXPECT_CACHED` read. So these two need no `v2/` here.
- It does not go with `v2/`, `THEN_CLEAN_CACHE` or `FIXTURE_CACHE_DIR`. An empty path, an
  absolute path, or a path with a `..` part fails the fixture.

#### EXPECT_COMPILER_STDOUT_CONTAINS

```sushi
# EXPECT_COMPILER_STDOUT_CONTAINS: "Front end: 0 stdlib units reused, 1 library units reused"
```

- A text that the stdout of the fixture's LAST compilation must hold: the compilation
  whose report `EXPECT_REBUILT` / `EXPECT_CACHED` read (the second one of a `v2/` fixture,
  of `SECOND_BUILD_IN` and of `THEN_CLEAN_CACHE: source`). The directive may be repeated.
- Use it for a line of the build report that the unit report does not show, for example
  the `Front end:` line. A unit that is reused and a unit whose body passes ran both
  report `[cached]` when their objects are in the project cache; only that line tells
  them apart.

#### BUILD_LIB

```sushi
# BUILD_LIB: geolib.sushi
```

- Before each compilation, the runner builds the named file of the fixture's directory
  as a `.slib` (`--lib --lib-version 0.0.0`), and puts the
  directory that holds it first on `SUSHI_LIB_PATH`. The fixture imports it as
  `use <lib/geolib>`.
- The runner builds every `BUILD_LIB` and
  `BUILD_LIB_WARNS` in the order the fixture writes them, whatever the directive, and
  then every `BUILD_LIB_AT` in written order. A library build has the same directory on its `SUSHI_LIB_PATH`, so
  a library may `use <lib/...>` a library built before it. Write a dependency above the
  library that uses it.
- `# BUILD_LIB: apub.sushi -> a.slib` builds the source as `a.slib`, so the library name
  (`a`) is not the unit name (`apub`). The target is a file name with no directory.
- `# BUILD_LIB: b.sushi @ 0.2.0` stamps the version `0.2.0` in place of `0.0.0`. A
  fixture can build one source twice at two versions; the second build replaces the
  first `.slib`. The two forms combine: `b.sushi -> c.slib @ 0.2.0`.
- The two directives take both forms. A form names one source.
- In a rebuild fixture the library is built again after `v2/` is copied in.
- A library that does not build fails the fixture. A build must exit 0: a build with a
  warning (exit 1) fails the fixture too. Use `BUILD_LIB_WARNS` for a library that must
  build with a warning.
- The build has a cache of its own, outside the copy. The version is `0.0.0`, unless a
  `nori.toml` beside the library source states one.

#### LIB_FLAGS

```sushi
# BUILD_LIB: dp_src_lib.sushi
# LIB_FLAGS: --dont-panic
```

- The runner adds these flags to EVERY library build of the fixture: `BUILD_LIB`,
  `BUILD_LIB_WARNS` and `BUILD_LIB_AT`. It does
  not add them to the compilation of the fixture itself; that is `COMPILER_FLAGS`.
- Several flags on one line, or repeat the directive.
- A flag the runner owns is refused with a printed warning, as in `COMPILER_FLAGS`.
  `--lib` is refused here always, because the runner spells it for each library build.
  `--lib-version` is refused here too, for the same reason: use the `@ version` form of
  the directive.

#### LIB_MANIFEST_SET

```sushi
# BUILD_LIB: geolib.sushi
# LIB_MANIFEST_SET: geolib platform=linux_riscv64
```

- After the libraries of the fixture build, the runner sets one top-level string field of
  the manifest of `<library>.slib` in the `SUSHI_LIB_PATH` directory. Use it to state a
  manifest that the runner cannot build: a foreign `platform`, another `library_name`, or
  an unknown `kind`.
- The form is `<library> <key>=<value>`. `<library>` is the file name without `.slib`
  (the `-> name.slib` name, if the build gives one). The value is the text after `=`.
- The runner writes the edit with the splice writer of the library-reader gate
  (`_edited_slib`, `tests/run_tests.py`); the header and the other sections do not change.
- In a rebuild fixture the edit is made again after each build of the libraries.
- The fixture fails when no build wrote the file, when the manifest has no string field
  of that name, or when the value is not in the form.

#### BUILD_LIB_WARNS

```sushi
# BUILD_LIB_WARNS: geolib.sushi -> CW1001
# BUILD_LIB_WARNS: other.sushi -> CW1002, CW1001
```

- As `BUILD_LIB`, but the build must exit 1, and the SET of warning codes in its stderr
  must be equal to the named set (#1122). A missing code or a code that is not named
  fails the fixture, and so does a build that exits 0. Use it for a library that is
  correct and builds with a warning.
- The library goes to the same directory as a `BUILD_LIB` library.
  It builds in written order with the other two directives.
- The value is one source, `->`, and one or more `CW` codes,
  comma or space separated. There is no `-> name.slib` form and no `@ version` form.
  Any other value fails the fixture.

#### BUILD_LIB_AT

```sushi
# BUILD_LIB_AT: vendor/boxes.sushi -> .sushi_bento/boxes/lib/boxes.slib
```

- Before each compilation, the runner builds the named file of the copy as a SOURCE
  `.slib` at the target path. Both paths are relative to the copy. The runner adds
  NOTHING to `SUSHI_LIB_PATH`, so the compiler must find the library itself: next to the
  program, or in the project's `.sushi_bento/` (with a `nori.toml` in the fixture).
- Use it with `RUN_IN_FIXTURE_DIR`, so that the compiler starts in the copy.
- The directive may be repeated. The build, the version and the rebuild are as for
  `BUILD_LIB`. A value with no `->`, an absolute path, or a path with a `..` part fails
  the fixture.

#### STDLIB_MODULE

```sushi
# STDLIB_MODULE: fixture/limits=limits.sushi
```

- Registers the named file of the fixture's directory as a Sushi-source stdlib module,
  in the one compiler process, the way the bundled modules under `src_sushi/` are
  registered. The fixture imports it as `use <fixture/limits>`. This is how a fixture
  tests what a change to a bundled module does, without a change to the stdlib.
- The compiler then runs without the `sushic` wrapper, so the runner does what the
  wrapper does: it starts the compiler in the checkout and names the fixture's directory
  in `SUSHI_CWD`.

### Shared Declarations

#### PRELUDE

Compiles the fixture together with a file of declarations that many fixtures share.

```sushi
# PRELUDE: borrow/matrix/prelude.sushi
```

- The value is the path of one `.sushi` file, relative to `tests/`. The name of the file
  must not start with `test_`, so the collector never takes a prelude as a fixture.
- The runner compiles ONE program: the text of the fixture, then the text of the prelude.
  The program has the file name of the fixture. A line of a diagnostic is the line of the
  fixture, and a line after the end of the fixture is in the prelude.
- A prelude file ends with a newline.
- The prelude comes last, so it cannot hold a `use`: a `use` must stand before each
  declaration. When a declaration of the prelude needs an import, the fixture has it.
- The directive can repeat. The runner joins the preludes in written order. The same file
  may stand once.
- A declaration that the fixture and the prelude both have is an error of the compiler.
  Do not put in a prelude what can change a fixture that does not use it: a unit `var`, a
  `const`, an extension method or a perk implementation.
- The runner writes the program alone into a directory of the run. A fixture that also
  uses a file beside it needs `RUN_IN_FIXTURE_DIR`.
- A path that is not a prelude path, or a file that does not exist, fails the fixture.
- To get the program for `./sushic`, print it with `tests/show_fixture.py`:

```bash
python tests/show_fixture.py tests/borrow/matrix/timing/test_mx_c8scope.sushi > /tmp/c8scope.sushi
./sushic /tmp/c8scope.sushi -o /tmp/c8scope
```

## Test File Naming Conventions

Test files must follow naming conventions to indicate expected compilation behavior:

- `test_<name>.sushi` - Must compile successfully (exit 0)
- `test_warn_<name>.sushi` - Should compile with warnings (exit 1); the binary runs only
  when the file has a runtime directive (`EXPECT_STDOUT_EXACT`, `EXPECT_STDOUT_CONTAINS`,
  `EXPECT_RUNTIME_EXIT`, `EXPECT_NO_LEAKS`, `EXPECT_NO_OPEN_FDS`, `EXPECT_NO_OVERREAD`)
- `test_err_<name>.sushi` - Should fail compilation (exit 2)
- `test_run_<name>.sushi` - Always executed in enhanced mode

A test file name must also be UNIQUE across the whole of `tests/`, whatever directory it
sits in. The runners report each test by its file name and key their quarantine sets on
it, so a name that picks out two files drops one of them from the count and makes a
failure unattributable. `tests/unit/runner/test_fixture_identity_is_its_path.py` refuses a
duplicate. Give the name enough of its subject to stand alone:
`test_run_socket_close_then_scope_exit.sushi`, not `test_run_close_then_scope_exit.sushi`
next to another of that name.

## Complete Example: Constant Expression Test

```sushi
# Test constant expression evaluation
# EXPECT_RUNTIME_EXIT: 0
# EXPECT_STDOUT_CONTAINS: "All constant tests passed"

const i32 WIDTH = 100
const i32 HEIGHT = 50
const i32 AREA = WIDTH * HEIGHT

fn main() i32:
    # Runtime validation: verify constant was evaluated correctly
    if (AREA != 5000):
        return Result.Err()

    println("All constant tests passed")
    return Result.Ok(0)
```

Key points:
1. Metadata directives at the top (lines 2-3)
2. Expected exit code 0 (success)
3. Expected stdout message to confirm test passed
4. Runtime validation logic using conditional returns
5. Success message printed before returning

## Auto-Detection

The test framework automatically detects runtime requirements based on:

1. **Filename patterns**: `test_run_*` always runs in enhanced mode
2. **Content patterns**: Files with conditional returns or validation logic
3. **Explicit metadata**: Any `EXPECT_*` directive triggers runtime validation

## Best Practices

### 1. Always Include Runtime Validation for Happy Path Tests

```sushi
# GOOD: Has metadata and validation logic
# EXPECT_RUNTIME_EXIT: 0
# EXPECT_STDOUT_CONTAINS: "Test passed"

fn main() i32:
    if (some_condition):
        return Result.Err()
    println("Test passed")
    return Result.Ok(0)
```

```sushi
# BAD: No metadata, test only validates compilation
fn main() i32:
    let i32 x = 42
    return Result.Ok(0)
```

### 2. Use Specific Exit Codes

Return `Result.Err()` for validation failures and `Result.Ok(0)` for success.

```sushi
fn main() i32:
    if (constant_value != expected_value):
        return Result.Err()  # Non-zero exit indicates failure
    return Result.Ok(0)
```

### 3. Provide Clear Success Messages

Always print a success message that the metadata can validate.

```sushi
# EXPECT_STDOUT_CONTAINS: "All <feature> tests passed"

fn main() i32:
    # ... validation logic ...
    println("All <feature> tests passed")
    return Result.Ok(0)
```

### 4. Group Related Tests

Organize tests in logical directories:

```
tests/
  constants/          # Constant expression tests
  generics/           # Generic type tests
  error_handling/     # Result@(T) and Maybe@(T) tests
  stdlib/             # Standard library tests
```

### 5. Add Trailing Newlines

Always add a trailing newline to `.sushi` files to avoid compilation warnings.

## Running Tests

### Compilation-only mode

```bash
python tests/run_tests.py
```

### Enhanced runtime mode

```bash
python tests/run_tests.py --enhanced
```

### Leak-annotated subset only

```bash
python tests/run_tests.py --leaks-only
```

Runs just the tests declaring `EXPECT_NO_LEAKS`, with the same enforcement `--enhanced` applies. Implies
`--enhanced`; used in CI as a fast gate ahead of the full suites.

### Filter specific tests

```bash
python tests/run_tests.py --enhanced --filter constants/
```

### Run the fixtures of a list

```bash
python tests/run_tests.py --list my-fixtures.txt
```

- The file holds one repository-relative path for each line
  (`tests/array/foreach/test_foreach_fixed_array.sushi`). A blank line and a line that starts with
  `#` are not paths
- `--list` is a selector, like `--filter`: it goes through `select_fixtures` and checks
  each listed fixture in full. It composes with the other selectors
- A listed path that names no fixture fails the run before the build, and no fixture runs.
  A list that selects nothing fails the run too
- A list names fixtures only. So the stdlib doc-block gate, the library-reader gate, the
  library-report gate and the dead-code gate print their skip

### Write the golden files

```bash
python tests/run_tests.py --bless --filter ir/
```

- `--bless` selects the fixtures that carry `EXPECT_DUMP_SHIR` or `EXPECT_DUMP_SLIR`, and
  it composes with the other selectors. It checks each fixture in full, and writes each
  dump to its golden file in place of the comparison
- `--bless` writes each dump that the compile wrote, also when another check of the fixture
  fails (a wrong exit code, a missing diagnostic). The fixture still fails for that check,
  so read each blessed file in the diff and check that the dump is the one you want
- It prints each file it wrote (`Blessed: tests/ir/.../main.shir`) and the count of the
  files that did not change. A run with no other fault exits 0
- A run without `--bless` never writes a golden file
- `--bless` selects no stdlib module, so the four runner steps of the stdlib, the library
  reader and the toolchain programs print their skip

## Metadata Validation Workflow

When a test runs in enhanced mode:

1. **Compilation phase**: Compiler attempts to compile the test
2. **Exit code check**: Validates compilation exit code matches category
3. **Binary execution**: Runs the compiled binary (if compilation succeeded)
4. **Runtime validation**:
   - Exit code matches `EXPECT_RUNTIME_EXIT`
   - Stdout contains `EXPECT_STDOUT_CONTAINS` strings
   - Stdout matches `EXPECT_STDOUT_EXACT` (if specified)
   - Stderr contains `EXPECT_STDERR_CONTAINS` strings (not for a `test_warn_*` test,
     whose `EXPECT_STDERR_CONTAINS` is checked against the compiler's stderr)
   - Stderr is empty if `EXPECT_STDERR_EMPTY: true`
5. **Leak, descriptor and overread checks** (if `EXPECT_NO_LEAKS`, `EXPECT_NO_OPEN_FDS`
   or `EXPECT_NO_OVERREAD` is declared): ONE re-run under the interposer, which reports both
   the outstanding byte balance and the open-descriptor delta. `EXPECT_NO_OVERREAD` runs it
   in the guard mode, where an access past a heap block stops the program with a signal.
   Fails on such a signal first, then on a leaked descriptor, then on any outstanding
   allocation
6. **Result reporting**: Pass/fail with detailed error messages

## Common Pitfalls

### Missing Metadata

```sushi
# WRONG: Happy path test without metadata
fn main() i32:
    let i32 x = compute_something()
    return Result.Ok(0)
```

Enhanced mode cannot validate this test. Add metadata:

```sushi
# CORRECT: Metadata enables runtime validation
# EXPECT_RUNTIME_EXIT: 0

fn main() i32:
    let i32 x = compute_something()
    if (x != 42):
        return Result.Err()
    return Result.Ok(0)
```

### Incorrect Expected Values

```sushi
# BUG: Test expects wrong value
const i32 RESULT = (100 + 50) * 2 / 3  # Evaluates to 100
fn main() i32:
    if (RESULT != 199):  # WRONG: Should be 100
        return Result.Err()
    return Result.Ok(0)
```

Always manually verify expected values match actual constant evaluation.

### Missing Validation Logic

```sushi
# INCOMPLETE: Metadata present but no validation
# EXPECT_RUNTIME_EXIT: 0
# EXPECT_STDOUT_CONTAINS: "Test passed"

fn main() i32:
    # Missing: validation of actual behavior
    return Result.Ok(0)  # Always succeeds
```

Add explicit validation checks for the feature being tested.

## Future Enhancements

When adding new language features:

1. Create tests in appropriate directory
2. Follow naming conventions (`test_<feature>.sushi`)
3. Add metadata for happy path tests
4. Include runtime validation logic
5. Test both compilation and enhanced modes
6. Document any new metadata requirements

## Conclusion

Metadata-driven testing ensures comprehensive validation of both compilation and runtime behavior. Always add proper
metadata to happy path tests to enable enhanced runtime validation and catch runtime bugs early in development.
