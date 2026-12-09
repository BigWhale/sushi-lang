---
status: accepted
---

# Integer overflow wraps by default, and the test corpus runs in trap mode

ADR 0002 made `trap` the default overflow mode. We make `wrap` the default. A build with
no `--overflow` flag now loses the bits that leave the type. `--overflow=trap` stays, as a
check mode, as a Rust debug build or UBSan is. This decision supersedes ADR 0002 for the
default alone; the rest of ADR 0002 stays.

Sushi does not put a run-time error on the default path. A trap must be the choice of the
user, as `v[i]` is against `v.get(i)`. A user has no `+` that cannot trap, so a trapping
`+` is not a choice. The user who wants a check for one operation writes
`a.checked_add(b)`, which answers `Maybe@(T)` in both modes. Java, Go and a Rust release
build wrap. Sushi checks the bounds of each index and each slice, so a wrapped value
cannot corrupt memory.

The cost of `trap` as the default, measured with `--opt O2` (Apple M5 Pro, LLVM 20.1.8):
`04_collatz` 45.8 ms in `trap` and 31.7 ms in `wrap`; `02_fib_recursive` 42.2 ms and
27.6 ms. A checked operation stops LLVM from changing a branch to a `select`, and it stops
tail-call elimination with an accumulator.

These rules do not change. A division or remainder by zero traps in both modes. `MIN / -1`
gives `MIN` in `wrap` mode. CE2077 (an overflow in a constant) is a compile-time error in
both modes.

## Consequences

- The default has one home, `OverflowMode.DEFAULT`, an alias of one member. A CI gate
  refuses a default mode written in any other place.
- The test corpus runs in `trap` mode: the runner adds `--overflow=trap` to each build
  whose flags do not spell `--overflow`. The fixture directive `NO_OVERFLOW_FLAG` builds
  with no flag, so one fixture proves that the default is `wrap`.
- The stdlib Sushi modules compile with the mode of the program, so a size that they
  calculate must not depend on the mode. The compiler and the stdlib generators calculate
  each allocation size, capacity and length sum with a saturated operation or from values
  that cannot overflow; the generated arithmetic of the compiler is never checked and was
  never in the mode. The audit of #1450 found one size in a Sushi module that could wrap
  (the buffer of `to_fixed`), and it is now calculated in `i64`.
