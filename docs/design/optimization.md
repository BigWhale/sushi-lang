# Optimization: the costs of `default<O2>`, the overflow checks and the division guards

[← Back to Documentation](../index.md) | [Backend](../internals/backend.md#optimization)

This page records three costs that the benchmarks show. Each cost comes from a decision of
the backend, and each section gives the reason to keep the decision. If a benchmark becomes
slower, look here before you bisect.

- The loop vectorizer of `default<O2>` makes a loop with a stride that is not known at
  compile time slower (section 2).
- The check mode `--overflow=trap` stops two LLVM transformations (section 3). This is a
  cost of the opt-in check mode. The default mode is `wrap`
  ([ADR 0004](../adr/0004-overflow-wrap-default.md)).
- The guard of a signed division or remainder is on the dependency chain of a loop in
  `wrap` mode (section 4).

The pipeline itself is in [Backend: Optimization](../internals/backend.md#optimization):
`--opt O2` runs the LLVM default module pipeline `default<O2>`
(`backend/llvm_optimization.py`, `_DefaultPipeline`).

## 1. How the numbers were measured

All the numbers on this page come from one measurement:

| Item | Value |
|---|---|
| Revision | `5b15402f3` (the benchmark programs with the larger sizes of #1452) |
| Machine | Apple M5 Pro, macOS (Darwin 25.6.0), arm64 |
| LLVM | 20.1.8 (the LLVM of llvmlite) |
| Tool | `hyperfine -N --warmup 3 --runs 30` (20 runs for `25_iterator_walks`) |
| Value | the median wall-clock time of the whole process |

The builds:

| Name | Flags |
|---|---|
| `wrap` | `--opt O2 --overflow=wrap`. This is the same build as `--opt O2`, because `wrap` is the default |
| `trap` | `--opt O2 --overflow=trap` |
| `no-vec` | `--opt O2`, with the loop vectorizer off (a prototype, see section 5) |
| `no-guard` | `--opt O2`, with a plain `srem` and no guard for -1 (a prototype, see section 5) |

The code shapes come from `PYTHONHASHSEED=0 ./sushic <file> --opt O2 --write-ll` and from
`otool -tvV` on the binary, at the same revision.

Issue #1453 gives earlier numbers. They belong to revision `8b213d4d0`, with the smaller
programs of that revision, and the issue does not name the machine. Do not compare them with
the numbers on this page.

## 2. The loop vectorizer on a strided loop

`default<O2>` turns on the loop vectorizer. The inner loop of `benchmark/sushi/03_sieve`
is `comp[j] := true` and then `j := j + i`. The stride `i` is not known at compile time.

The vectorizer does these things:

- It writes two elements in each iteration of the vector loop (two `store i8 1` in
  `vector.body`).
- It calculates the trip count of the inner loop. LICM moves a part of this calculation
  into the outer loop. In the machine code, the outer loop has 14 more instructions
  (`sxtw`, `add`, `cmp`, `csel`, `sub`, `cset`, `cinc` and others) before the test of
  `comp[i]`. The outer loop runs 5,000,000 times in each of the 12 rounds.
- The two 64-bit `udiv` of the trip count stay in the preheader of the inner loop. The
  preheader runs one time for each prime `i` with `i <= n / i`, which is 331 times in each
  round. Thus the `udiv` instructions are not the cost. The 14 instructions in the outer
  loop are the cost.

| Program | `wrap` (vectorizer on) | `no-vec` |
|---|---|---|
| `03_sieve` | 122.0 ms | 103.0 ms |
| `05_matmul` | 28.3 ms | 52.7 ms |
| `25_iterator_walks`, whole process | 32.4 ms | 32.8 ms |
| `25_iterator_walks`, `walk_direct` only | 3.7 ms | 5.3 ms |

The `walk_direct` row is the median of 9 runs of `./25_iterator_walks time`, which prints
the time of each walk. The whole process of `25_iterator_walks` spends most of its time to
fill the list, so the whole-process time does not show the walk.

**Decision: the vectorizer stays on.** It makes `05_matmul` 1.86 times faster and the
direct walk of `25_iterator_walks` 1.43 times faster. It makes `03_sieve` 1.18 times
slower. A program with a strided loop that is as short as this one pays the cost.

## 3. The check mode `--overflow=trap`

In `trap` mode, a checked `+`, `-` or `*` is a call of `llvm.sadd`, `llvm.ssub` or
`llvm.smul.with.overflow`, and a branch to RE2032. LLVM cannot speculate an operation that
can stop the program. Thus two transformations do not occur.

**A branch does not become a `select`.** In `04_collatz`, the loop body is
`if (x % 2 == 0): x := x / 2` and `else: x := 3 * x + 1`.

- `wrap`: LLVM calculates the two values and selects one (`select` in the IR, `csinc` in
  the machine code). The inner loop has 7 instructions and one branch.
- `trap`: the `3 * x` is a checked multiply, so LLVM cannot calculate it on the even path.
  The `if` stays a branch (`tbnz`). The inner loop has 13 instructions, with one more
  branch for each of the two checks (`b.ne` after `smulh`, `b.vs` after `adds`).

**A recursive call does not become a loop.** In `02_fib_recursive`, the body is
`return fib(n - 1) + fib(n - 2)`. In `wrap` mode, LLVM changes the second call into a loop
with an accumulator for the sum: the machine code of `fib` has one `bl` to `fib`. In
`trap` mode, the checked `+` stops this change: the machine code of `fib` has two `bl` to
`fib`.

| Program | `wrap` (the default) | `trap` (the check mode) |
|---|---|---|
| `04_collatz` | 125.0 ms | 179.0 ms |
| `02_fib_recursive` | 101.6 ms | 154.7 ms |

**Decision.** This is the cost of the check mode, not of the default. The user selects
`trap` to find an overflow, as with a Rust debug build or UBSan. The reasons for `wrap` as
the default are in [ADR 0004](../adr/0004-overflow-wrap-default.md).

## 4. The division guards

A signed `/` or `%` has two guards in both modes:

- A divisor of 0 stops the program (RE2030) in both modes.
- The smallest value divided by -1 has no answer in the machine instruction. In `wrap`
  mode, `/` gives the smallest value and `%` gives 0. In `trap` mode, the program stops
  (RE2031).

The two modes give different code for the -1 guard. In `16_gcd`, the loop is
`let i32 t = x % y`, `x := y`, `y := t`, while `y != 0`. The loop condition shows that `y`
is not 0, so LLVM removes the zero guard. The -1 guard stays.

- `wrap` (`_emit_wrapping_division` in `backend/expressions/operators.py`): the IR has
  `icmp eq i32 %y, -1`, a `select` of the divisor, the `srem`, and a `select` of the
  result. In the machine code, these are `cmn`, `csinc`, `sdiv`, `msub` and `csel`. All of
  them are on the dependency chain from one `y` to the next `y`.
- `trap`: the IR has a `switch` on `y` (0 ends the loop, -1 goes to a test of `x` and
  RE2031). The guard is a branch. The CPU predicts the branch, so the guard is not on the
  dependency chain.

| Program | `wrap` | `trap` | `no-guard` |
|---|---|---|---|
| `16_gcd` | 125.1 ms | 117.5 ms | 107.3 ms |

The `no-guard` build is not a correct build: `MIN % -1` is undefined in it. It only shows
the cost of the guard. The `wrap` build is about 17 percent slower than the `no-guard`
build.

**Decision: the guards stay in both modes.** A division by zero must stop the program, and
`MIN / -1` must have a defined answer. Do not remove the guard to make a benchmark faster.
A change to the shape of the `wrap` guard (for example, a branch in place of the two
`select` instructions) needs a measurement of `16_gcd` in both modes.

## 5. How to measure again

Build each program in each mode and compare them with `hyperfine`:

```bash
cd benchmark/sushi
PYTHONHASHSEED=0 ../../sushic 04_collatz.sushi --opt O2 -o /tmp/collatz_wrap
PYTHONHASHSEED=0 ../../sushic 04_collatz.sushi --opt O2 --overflow=trap -o /tmp/collatz_trap
hyperfine -N --warmup 3 --runs 30 /tmp/collatz_wrap /tmp/collatz_trap
```

`benchmark/compare.py --python-runs 0` builds all the programs at `O2`, at `O2` with
`--overflow=trap` and with the default flags, and gives the same comparison for each
program.

The `no-vec` and `no-guard` builds are prototypes. They do not change the repository. A
`sitecustomize.py` in a directory of its own changes the compiler in the process, and
`PYTHONPATH` loads it. The cache key does not see this change, so build with
`--no-incremental` and a cache directory of its own (`--cache-dir`).

The `no-vec` prototype turns off the loop vectorizer:

```python
import llvmlite.binding as _b
_Orig = _b.PipelineTuningOptions
def _pto(*a, **k):
    p = _Orig(*a, **k)
    p.loop_vectorization = False
    return p
_b.PipelineTuningOptions = _pto
```

The `no-guard` prototype emits a plain `sdiv` or `srem` in `wrap` mode:

```python
import sushi_lang.backend.expressions.operators as _o
def _plain(codegen, op, left, right):
    b = codegen.builder
    return b.sdiv(left, right) if op == _o.DIV_OP else b.srem(left, right)
_o._emit_wrapping_division = _plain
```

```bash
PYTHONPATH=/path/to/novec PYTHONHASHSEED=0 ./sushic benchmark/sushi/03_sieve.sushi \
    --opt O2 --no-incremental --cache-dir /tmp/novec-cache -o /tmp/sieve_novec
```
