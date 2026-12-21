# Compiler CLI: what an agent must know

This file holds the facts about `sushic` and its flags that the user reference does not
put in the front, plus the inspection traps. The full flag list, the library flags, the
`--warn-missing-docs` and `--warn-unused` rules and the optimization levels are in
`docs/compiler-reference.md`; `sushi_lang/compiler/cli.py` is the code. Read this file
when you add or change a flag, change the driver, compare IR, or build a library by hand.

## The wrapper and the options

- `./sushic <file.sushi>` is the main entry point. `-o <path>` chooses the output; a
  missing directory is an error.
- The wrapper changes into the checkout and passes the caller's directory in `SUSHI_CWD`.
  `cli.py:main()` changes back into it ONCE, so every relative path (`-o`, `--cache-dir`,
  `SUSHI_LIB_PATH`, a `.slib` beside the program, `--clean-cache`) is the user's.
- The pipeline takes a frozen `BuildOptions` (`compiler/options.py`), never the argparse
  namespace.
- A flag that has no effect gets a warning.
- There is no `--debug` flag, and `python -m compiler` does not exist.
- `--traceback` appends the Python traceback AFTER the diagnostic. The default output never
  shows one.

## Inspection

- `--dump-parse`, `--dump-ast`, `--write-ll` (a file), `--dump-ll` (stdout).
- `--dump-parse`, `--dump-ast`, `--dump-shir`, `--dump-slir` and `--dump-ll` with no `-o`
  write no binary and no object file; the program is still checked and compiled, so each error is reported. With `-o`
  they also write the binary. The ONE predicate is `prints_only` (`compiler/options.py`):
  `BuildOptions.links` and the CW0003 rows of `--keep-object` and `-L` read it. Such a run
  takes the monolithic path, so it writes no unit object to the cache. The runner gives
  `-o` for each fixture, so an `EXPECT_DUMP_SHIR` / `EXPECT_DUMP_SLIR` fixture still links.
- Emitted IR is hash-nondeterministic: pin `PYTHONHASHSEED` before you diff it.
- `--explain CODE` prints the registry entry of a code (`compiler/explain.py`): the `text`
  and the `doc` string, so a `doc` string is text that a user reads.

## Libraries

- `--lib` builds a `.slib`. `--lib-version X.Y.Z` is required unless a `nori.toml` states
  one; else it is an error.
- A `.slib` holds the source of the library and a manifest; the consumer compiles the
  source. There is one library kind.
- `--lib-info FILE` prints the signatures; `--docs` adds every doc block.
- `--ignore-compiler-version` overrides the compiler-version check.

## Lints

- `--warn-missing-docs`: the doc-completeness lints, off by default. `fn main()` and the
  `unsafe external` seam are the only exemptions.
- `--warn-unused`: the dead-code lints, off by default. One warning for a private
  top-level declaration that nothing in its unit reaches, a private extension method
  included. The roots are every `public` declaration, every perk implementation and
  conversion, the `unsafe external` blocks and `main`. One warning for a `use` whose unit
  names nothing that it brings; a `public use` is never reported. A call of an R6
  extension of the imported unit uses the import; a method of a built-in type never uses
  a stdlib import (R2).
- Both lint flags ride on one `Lints` record.

## The overflow mode

- `--overflow {trap,wrap}`; `wrap` is the default (ADR 0004). It does not depend on `--opt`.
  The one home of the default is `OverflowMode.DEFAULT`, an alias of one member; every
  other place reads it (gate `tests/unit/test_overflow_default_is_one.py`). The test
  corpus runs in `trap` mode (`docs/agents/testing.md`).
- `BuildOptions.overflow` is an `OverflowMode` (`semantics/overflow_mode.py`). The
  pipeline gives it to the `SemanticAnalyzer`, and `codegen_for` copies
  `analyzer.overflow` to `LLVMCodegen.overflow`. So SLIR lowering and the backend read one
  value.
- SLIR lowering leaves out the RE2031 check of `/` and `%` in `wrap` mode. The backend
  reads the `user` mark of a SLIR `Binary` or `Unary`: in `trap` mode a marked `+ - *` or
  negation goes through a `with.overflow` intrinsic and stops with RE2032; in `wrap` mode
  a marked signed `/` or `%` gives the wrapped answer for a divisor of -1.
- The compiler's own arithmetic has no mark and is never checked.
- The mode is in `CacheManager.global_key`. A stdlib Sushi module compiles with the mode
  of the program.
- With `--lib-info` the flag warns CW0003.

## Link-time optimization

- `--lto` is `BuildOptions.lto`. `cli.py:_validate_args` refuses it with an `--opt` below
  `O1` (CE3027; `LTO_OPT_LEVELS` in `options.py`) and with `--lib` (CE3028), before the
  source is read; with `--lib-info` it warns CW0003. The default level is `mem2reg`, so a
  fixture with `--lto` spells `--opt` too.
- The incremental path (`pipeline.py:_compile_incremental`) stores the bitcode of each
  unit before optimization (`LLVMDriver.unit_bitcode`; `.bc`, `CacheManager.artifact_suffix`,
  `lto` is in `CacheManager.global_key`), and `LLVMDriver.link_lto` links the bitcode
  into one module. The monolithic path
  (`compile_multi_unit`) already has one module. For a written `--lto`, both call
  `backend/lto.py:internalize` before the optimizer: every definition but `main` becomes
  internal. The link goes through `LinkPlan`, as each link does.
- The LTO build is automatic at `O2` and `O3` (`AUTO_LTO_OPT_LEVELS`) when the program has
  one unit of its own and each other unit is a bundled stdlib module, with a `use` line or
  without one (`Unit.is_bundled_stdlib`): `compile_multi_file` sets `lto` and `auto_lto` in
  the `BuildOptions` and makes the `CacheManager` again. The predicate is
  `pipeline.py:one_own_unit`. The `--keep-object` rule reads it too, and wins:
  such a build is monolithic and writes the `.o`. An automatic LTO link keeps the linkage
  (`link_lto(keep_linkage=True)`): an internal function with one caller is inlined early, and
  then LLVM does not move a pure call out of a loop, as it does in a build of one module.
  It calls `backend/lto.py:drop_unreached` before the optimizer: this removes each definition
  that `main` does not reach and keeps the linkage of the others. Without it, the optimizer
  works on each function of each imported stdlib module, on each build.
- A fixture that reads the IR (`EXPECT_IR_*`) sees the module of the whole program after
  inlining: a function of the program is often gone.

## Other flags

`--opt {none,mem2reg,O1,O2,O3}`, `--no-verify`, `--keep-object`, `--no-incremental`,
`--clean-cache`, `--purge-old-cache`, `--cache-report`, `--cache-dir PATH`, `--build-stdlib`. The cache key makes `--clean-cache`
unnecessary for correctness (see the Backend line in `CLAUDE.md`, Architecture).

## The per-user cache root

- The one helper is `internals/user_cache.py`. `sushi_home()` gives `~/.sushi`
  (`$SUSHI_HOME` when it is an absolute path), and `packager/constants.py` reads it too.
  `compiler_cache_dir(name)` gives `~/.sushi/cache/compiler/<name>`, made with mode
  `0700`, or None when the directory is not the user's alone (`trusted_dir`). A new
  per-user cache of the compiler gets its directory from this helper and from nothing
  else.
- The grammar tables are in `grammar/` (`internals/parser.py:grammar_cache_dir`).
- The stdlib objects are in `stdlib/<global_key>/` (`CacheManager.user_stdlib_path`):
  the object and the record of each reused bundled stdlib unit (`semantics/unit_reuse.py`).
  The user units stay in `__sushi_cache__/`.
  `SUSHI_GRAMMAR_CACHE_DIR` still overrides that one directory, and `off` turns it off.
- `SUSHI_HOME` moves the tree for a test or CI. The fork server compares it, with `HOME`,
  before it reuses a warm child (`tests/fork_server.py:IMPORT_TIME_ENV`).
- `--clean-cache` removes the project cache only. To clear the per-user cache, delete
  `~/.sushi/cache/compiler/`.
- `--purge-old-cache` (`compiler/cache.py:purge_old_user_cache`) deletes each
  `stdlib/<key>/` directory whose key is not `CacheManager.global_key` for one `--opt` x
  `--overflow` value, and each `grammar/*.lark` file that is not
  `internals/parser.py:grammar_cache_file_name()`. It reads `compiler_cache_root()` only
  (never `SUSHI_GRAMMAR_CACHE_DIR`), and it skips a directory or an entry that is not the
  user's alone (`owned_by_me`). Alone, it is an action and exits; with a source, the build
  follows. Fixture: `tests/cache/purge_old_cache/`.
