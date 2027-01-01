# Testing: the runner, its gates, the docs sweep and the borrow sweep

This file holds the details of the test runner: the flags, the gates that run as runner
steps, the fixture rules and the docs sweep. The core rules (one runner, a flag selects,
pytest never runs the compiler, test types, test-first) are in `CLAUDE.md`. Read this file
when you run a part of the suite, add or change a fixture directive, change the runner, or
edit the docs. The full text of each `# EXPECT_*` directive is in
`tests/TEST_METADATA_GUIDE.md`; this file does not copy it.

## The runner

- `enhanced_test_runner.py` runs every fixture and honours every `# EXPECT_*` directive.
  `run_tests.py` is the front end: it builds the stdlib, the helpers and the leak
  interposer, gives the runner its own temporary cache directory, arms the spelling gate
  and hands over.
- `select_fixtures` (`tests/test_metadata.py`, beside `collect_fixtures`) is the one
  selector.
- `python tests/run_tests.py` runs the whole corpus, every directive, `EXPECT_NO_LEAKS`
  included. The malloc interposer is in `tests/leakcheck`. A missing interposer is a loud
  skip, never a silent pass. The interposer counts BYTES and sees no file descriptor that
  the program opened and did not close; `EXPECT_NO_OPEN_FDS` checks those.
- `EXPECT_NO_OVERREAD` runs the same interposer run in its guard mode
  (`SUSHI_LEAKCHECK_GUARD=1`): each block of the program ends at a `PROT_NONE` page, so a
  read or a write past the end stops the program, and the runner reports a failure that
  names the guard mode. The mode costs one `mmap` for each allocation, so a fixture opts in.
  Export `SUSHI_LEAKCHECK_GUARD=1` to run every leak run of a selection in the mode.
- `--compile-only` runs the fixtures that never execute a binary (every `test_err_`, most
  `test_warn_`; about 40% of the corpus), asserted IN FULL. It is the gate that matches a
  diagnostics change. The rule is `should_run_runtime_test`, not a second list.
- `--leaks-only` runs the leak-annotated subset. It is a selector, not a stronger check.
- A leak assertion that was SKIPPED fails the run (#605): a run that asserted nothing is
  not a pass. `--allow-leak-skips` is the one escape, for a platform with no interposer.
- A run that selects NO fixture fails (#765), in every spelling.
- `ONLY_ON: linux` (or `macos`) runs a fixture on that platform only. On another platform
  the fixture is NOT APPLICABLE: the runner does not compile it, and the summary gives the
  count apart from the passes and the failures, with one line for each reason. A run whose selected fixtures are ALL not
  applicable fails, as a run that selects no fixture fails. On its own platform the
  directive changes no check.
- `--enhanced` is accepted and does nothing. Every run is that run. It stays for the CI
  lines and for a typed habit.
- `--filter <pattern>` selects by a substring of the path under `tests/`.
- Each run sets `SUSHI_HOME` to a directory in its temporary directory, so the per-user
  cache of the compiler (the stdlib objects, the grammar tables) is the run's own. A run
  never writes the home directory of the user.
- The pytest layer (`tests/unit/conftest.py`) and `tests/docs_sweep.py` also set
  `SUSHI_HOME` to a temporary directory of their own.
- `-j N` sets the parallel job count. The default is 4, which suits a GitHub standard
  runner (4 vCPU on Linux, 3 on macOS). `SUSHI_TEST_JOBS` overrides it on a development
  machine with more cores (`export SUSHI_TEST_JOBS=8`). An explicit `-j` beats the
  variable. Scaling is sublinear, because every test runs `clang`.
- The compiler runs as a child of a fork-server by default (`tests/fork_server.py`).
  `--fresh-processes` starts a fresh `sushic` for each compile.
- `--opt LEVEL` (`none`, `mem2reg`, `O1`, `O2`, `O3`) builds each fixture at that
  optimization level. The runner adds `--opt=LEVEL` to each build of a fixture (its build,
  the second build of a rebuild fixture, each library build) whose flags do not spell
  `--opt`. A fixture that spells `--opt` keeps its level, and `NO_OPT_FLAG` keeps the
  compiler default. At a level other than the compiler default (`mem2reg`), a fixture with
  `EXPECT_IR_HOLDS`, `EXPECT_IR_LACKS`, `EXPECT_IR_FUNCTION`, `EXPECT_IR_GLOBAL` or
  `EXPECT_BINARY_SYMBOL` is NOT APPLICABLE, unless it spells `--opt` in `COMPILER_FLAGS` or has `NO_OPT_FLAG`: the
  optimizer can remove the function or the global that the directive names.
  `EXPECT_IR_NO_FUNCTION`, `EXPECT_IR_NO_GLOBAL` and `EXPECT_BINARY_NO_SYMBOL` still
  run. The nightly
  workflow `.github/workflows/nightly-o2.yml` runs `python tests/run_tests.py --opt O2` on
  Linux.

## Runner steps (gates)

Each step has a runner test under `tests/unit/runner/`.

- **The stdlib doc-block gate** (`stdlib_doc_gate`, #953). A full run and `--compile-only`
  compile ONE program that imports every `SOURCE_STDLIB_MODULES` module with
  `--warn-missing-docs` and `SUSHI_STDLIB_DOC_GATE=1`, and fail on any docs-pass
  diagnostic under `src_sushi/`. The variable makes the `docs` pass check the BUNDLED stdlib
  units too (it skips every provenance unit otherwise). A user's source library stays
  skipped. When the variable is unset, nothing changes. A stdlib module is never built
  alone (the home modules of the predefined enums cannot be), so the gate reads the real
  path. A selection that holds no stdlib module prints its skip.
- **The stdlib Python-line gate** (`stdlib_python_line_gate`, #1318). Every run counts the
  lines of every `*.py` file under `sushi_lang/sushi_stdlib/src/` (not `__pycache__`), as
  `find ... -name '*.py' | xargs cat | wc -l` does, and compares the count with the one
  number in `tests/stdlib_python_lines.baseline`. It compiles nothing, and no flag narrows it.
  A count above the baseline fails: write the new stdlib function in Sushi. If the Python
  lines are necessary (for example, a fix in the inline runtime), set the baseline to the
  new count in the same PR and give the reason in the PR text. A count below the baseline
  also fails: lower the baseline to the new count in the same PR, so that the gain stays.
- **The library-reader gate** (`lib_reader_gate`): damaged copies of one source library
  (truncated, bad magic, oversize length, a manifest with a missing field, an
  unknown kind) go through both `--lib-info`
  halves and a consumer. Every case must print its code.
- **The library-report gate** (`lib_info_report_gate`): a multi-payload variant and a
  two-constraint generic in a source library and in a source library whose manifest states
  no kind, through both halves and a consumer.
- `--filter stdlib/slib/lib_reader/` selects the two library gates.
- **The dead-code gate** (`stdlib_dead_code_gate`): the all-modules program and each
  `toolchain/src/` program compile under `--warn-unused` with `SUSHI_STDLIB_DEAD_GATE=1`.
  Any dead-code warning under `src_sushi/` or `toolchain/src/` fails.
- **`SUSHI_SPELLING_GATE`**: the front end arms it, and it is off for a user. It refuses a
  diagnostic that prints a RETIRED spelling. The rule and its patterns are in
  `docs/agents/language-rules.md` (Generic syntax).

## Fixtures

- Test types, by name: `test_<name>.sushi` must compile (exit 0); `test_warn_` exits 1;
  `test_err_` exits 2. New tests go under `tests/<area>/<feature>/`.
- The directives live in the leading comment block. Output and diagnostics:
  `EXPECT_RUNTIME_EXIT`, `EXPECT_STDOUT_EXACT`, `EXPECT_STDOUT_CONTAINS`,
  `EXPECT_STDERR_CONTAINS`, `EXPECT_STDERR_EMPTY`, `EXPECT_NO_LEAKS`, `EXPECT_NO_OPEN_FDS`,
  `EXPECT_NO_OVERREAD`,
  `EXPECT_ERROR_CODE`, `EXPECT_ERROR_CODES_EXACT` (the exact code MULTISET, warnings
  included: `CE0112, CE0112` is two, so a fixture can assert that a fault is reported
  once), `EXPECT_IR_HOLDS` / `EXPECT_IR_LACKS` (a text in the IR of one function),
  `EXPECT_IR_FUNCTION` / `EXPECT_IR_NO_FUNCTION` (a glob over the symbols the IR defines;
  with no `$` it reads the stem after the unit: `Box__string_tag`), `EXPECT_IR_GLOBAL` /
  `EXPECT_IR_NO_GLOBAL` (the same glob over the globals the IR defines; a declaration with
  no initializer is no definition), `EXPECT_BINARY_SYMBOL` / `EXPECT_BINARY_NO_SYMBOL`
  (the same glob over the symbols that the linked binary defines, read with `nm`),
  `COMPILER_FLAGS` (extra
  `sushic` flags; a flag the runner owns is refused). The IR directives describe the IR at
  the level of the fixture (`mem2reg` unless `COMPILER_FLAGS` sets `--opt`). At `O2` and
  `O3` the inliner can remove the function that a directive names.
- Directives for the driver and the cache. The runner owns `-o`, `--cache-dir`,
  `--clean-cache` and `--lib-info`, so these directives state what a fixture cannot pass:
  the REBUILD form (a `v2/` directory beside the fixture is copied over it for a second
  build with the same cache; `EXPECT_REBUILT` / `EXPECT_CACHED` /
  `EXPECT_STDOUT_EXACT_BEFORE_REBUILD`; `REBUILD_FLAGS` adds flags to the second build
  alone); `COMPILE_TIMEOUT_SECONDS` (the limit of each compilation, default 30; `TIMEOUT_SECONDS`
  is the limit of the run alone); `RUN_IN_FIXTURE_DIR` (start `sushic` in a copy of
  the fixture's directory); `BUILD_LIB: x.sushi` (a `.slib` on `SUSHI_LIB_PATH`),
  with a `-> name.slib` and an `@ version` form, built in written order and required
  to exit 0; `BUILD_LIB_WARNS: x.sushi -> CW1002` (a library that must build with
  exactly that set of warnings); `BUILD_LIB_AT: x.sushi -> path` (a `.slib` inside the
  copy); `LIB_MANIFEST_SET: <library> <key>=<value>` (set one top-level string field of a
  built library's manifest, for example a foreign `platform`); `STDLIB_MODULE: name=path`; `FIXTURE_CACHE_DIR: rel`; `FIXTURE_SUSHI_HOME: rel`
  (a per-user home of the fixture's own, for every compile of it); `SECOND_BUILD_IN: rel`
  (a second compile from another directory of the copy); `EXPECT_PATH_EXISTS` /
  `EXPECT_PATH_ABSENT` / `EXPECT_PATH_EXISTS_BEFORE_CLEAN`; `THEN_CLEAN_CACHE: bare|source`;
  `EXPECT_COMPILER_STDOUT_CONTAINS` (a text of the stdout of the last compilation, for
  example the `Front end:` line);
  `OUTPUT_PATH: rel` (the `-o` path inside the copy; the one way a fixture spells `--lib`).
- `PRELUDE: <path under tests/>` compiles the text of the fixture followed by the text of a
  file of shared declarations, as one program with the name of the fixture. The directive
  can repeat. `python tests/show_fixture.py <fixture>` prints that program, to give it to
  `./sushic`. The join is in one place, `fixture_program` (`tests/test_metadata.py`).
- The overflow mode of the corpus is `trap`: the runner adds `--overflow=trap` to each
  build of a fixture (its build, the second build of a rebuild fixture, each library build)
  whose flags do not spell `--overflow`. The compiler default is `wrap` (ADR 0004).
  `NO_OVERFLOW_FLAG` builds with no `--overflow` flag, to prove the default; beside a
  spelled `--overflow` it fails the fixture. The one helper is `with_corpus_overflow`
  (`tests/test_metadata.py`). This is how the runner checks, so no runner option turns it
  off. The rule and the directive are in `tests/TEST_METADATA_GUIDE.md`.
- `NO_OPT_FLAG` builds each build of a fixture with no `--opt` flag when the run has
  `--opt LEVEL`, so the fixture stays at the compiler default; beside a spelled `--opt` it
  fails the fixture. Use it for a fixture whose result is correct at one level only, for
  example an allocation of about 2^62 bytes that the program never uses and that must stop
  with RE2021: at `O2` and `O3` the optimizer removes it. `with_runner_flags`
  (`tests/test_metadata.py`) is the one helper that adds the flags that the runner forces,
  the overflow mode and the level.
- A success test that prints MUST carry an `EXPECT_STDOUT_*` (ratchet:
  `tests/unit/test_stdout_coverage.py`).
- A fixture's IDENTITY is its path under `tests/`, not its file name. `collect_fixtures` is
  the one collector and `fixture_binary_name` names the output binary, both in
  `tests/test_metadata.py` (#604). A file name must still be UNIQUE across `tests/`,
  because the runners report and quarantine by name (gate:
  `tests/unit/runner/test_fixture_identity_is_its_path.py`).
- The binary gets the environment of the runner, then each `TEST_ENV` variable.
  `TEST_ENV_UNSET: <NAME>` (one name for each line) removes a variable first, so a
  variable that the developer exports cannot change the result (#1507). Both runs, the
  run of the binary and the leak re-run, get the environment from one helper,
  `fixture_env` (`tests/enhanced_test_runner.py`). It sets `SUSHI_HASH_SEED=0`, so a hash
  and the order of a `HashMap` are the same on each run (#1574).
- The runner reads a fixture as BYTES. A directive block it cannot decode FAILS the
  fixture. To give the binary a byte that is not UTF-8, write `\xNN` in a `CMD_ARGS`
  argument or a `TEST_ENV` value (`\\` is one backslash); the directive block stays
  UTF-8. Every corpus gate reads through one reader (`corpus_files` / `corpus_text`,
  `tests/test_metadata.py`). A file that is not UTF-8 is allowed only beside a `test_err_`
  fixture that declares the source-read error.

## pytest

- `python -m pytest -q` runs the Python unit layer (`testpaths = tests/unit`), WITHOUT the
  runner tests (`pytest.ini`: `addopts = -m "not runner"`). `python -m pytest -q -m runner`
  runs them.
- `tests/unit/compiler_stage_gate.py` (registered in `tests/unit/conftest.py`) fails any
  pytest test outside `tests/unit/runner/` that parses Sushi, runs the analyzer, generates
  code or starts `sushic`.
- pytest keeps what only Python can check: scans of the compiler's Python source (the
  one-seam gates), vulture, and checks of the registries and tables.

## The docs sweep

`python tests/docs_sweep.py` has THREE collectors and one outcome vocabulary. Run it BY
HAND after you edit docs; it is deliberately not a CI job. `--only {all,docs,examples,files}`
picks one. Outcomes: pass (exit 0 or 1), expected-error, skip, fail (drift).

- **`docs`** compiles every self-contained ```` ```sushi ```` block under `docs/`. The
  markers are HTML comments on the line ABOVE the fence
  (`<!-- docs-sweep: error CExxxx -->`, `<!-- docs-sweep: skip (reason) -->`). A fence it
  cannot close (`~~~`, 4+ backticks) is stepped over whole.
- **`examples`** parses every `.sushi` file under the scan roots and compiles each
  `- Example:` fence from OUTSIDE its unit. The markers ride on the fence's own info string
  (` ```sushi `, `no_run`, `skip (reason)`, `error CExxxx`). A private declaration or a unit
  that declares `main` is a printed SKIP. Output is never asserted.
- **`files`** compiles every `.sushi` FILE under `docs/` (#547) and never runs one. A file
  with no `fn main(` at line start is a LIBRARY and is built with `--lib`, so "no main" is a
  category and not drift. Every library of a directory is built BEFORE that directory's
  programs, into a temp dir that the programs get on `SUSHI_LIB_PATH`; this checks the
  tutorial's `use <lib/...>` page end to end. The corpus needs NO marker today. The escape
  hatch is `# docs-sweep: skip (reason)` / `# docs-sweep: error CExxxx` in the file's
  LEADING comment block.
- Output and cache both go to a temp dir (`--cache-dir`), so the tree stays clean.

## The borrow sweep

`uv run python tests/borrow_sweep.py` writes and runs a fixed product of borrow programs
(#1707): storage of the owner, producer of the view, binding form, iterator, element type,
change, position. It tests what no author wrote down. It is not a fixture run and not a pytest
test: it compiles through `./sushic` and writes its programs to a temporary directory. It builds
the leak interposer in `tests/leakcheck/bin/`, which git ignores. A workflow
(`weekly-borrow-sweep.yml`) runs it each week and on a manual start; a pull request does not.

- **When to start it by hand**: after a change to `sushi_lang/semantics/slir/borrowck/`, to the
  loans of the `borrow` pass or to the lowering of a view or of a walk. `--only AXIS=VALUE`
  (more than one is legal) keeps a part, `--cell <name>` prints one cell with its twin and the
  two outputs, `--list` prints the names, `--sushic <path>` selects another compiler, and
  `--full` adds the cells that the product leaves to another cell.
- **The oracle.** Each program has a twin in which each view is a clone. An accepted program
  must end clean in the guard mode with the output of its twin. Findings: `unsound`, `missed
  refusal` (no error for a change of storage that the view reads later), `internal error` and
  `false refusal`: an error on a cell that must be legal (`must_be_legal` in
  `tests/borrow_sweep/cells.py`), an error with a code that is not one of the change
  (`REFUSAL_CODES` in `tests/borrow_sweep/verdict.py`), or an error that is not on a line of the
  change. A `generator fault` is a program that is not valid Sushi, a twin that does not show a
  write that the view shows, or an exception in the sweep: correct the generator. Each one gives
  exit 1.
- **A finding becomes an issue and then a small fixture under `tests/borrow/`.** The sweep finds
  fixtures; it does not replace them.
- **`KNOWN_CELLS`** (`tests/borrow_sweep/verdict.py`) names the cells of an open issue, which
  are not red. An entry names one verdict with its whole detail (the codes, and the name of a
  broken verifier rule), so another fault in the same cells stays red. Remove the entry when the
  fix is merged; a whole run names each entry that no cell shows.
- **`--summary <file>`** writes the summary again after each 50 cells. A run that was stopped
  leaves a summary that says `NOT COMPLETE`.
