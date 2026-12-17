# Math Module

[← Back to Standard Library](../../standard-library.md)

Mathematical functions for numeric types.

## Import

```sushi
use <math>
```

The module is Sushi source (`sushi_lang/sushi_stdlib/src_sushi/math.sushi`). The `f64`
functions and the constants need `use <math>`. The methods on the number types (`abs`,
`min`, `max`, `divmod`, and the checked, saturating and wrapping methods) need no import,
because a method of a built-in type needs none.

`abs`, `min`, `max`, `clamp`, `swap_bytes`, `rotate_left`, `rotate_right`, `div_floor`,
`rem_floor`, `checked_add`,
`checked_sub`, `checked_mul`, `checked_neg`, the saturating methods and the wrapping
methods are **built-in methods** of the compiler. Each call is one LLVM instruction or intrinsic at the call (`abs` of an
integer is a negation and a select), and a program that calls only these methods loads no
stdlib module. The statics `T.min_value()` and `T.max_value()` of the integer types
([Integer Limits](#integer-limits-min_value-and-max_value)) are built-in too.

The integer helpers (`gcd`, `lcm`, `checked_lcm`, `pow` and its checked, saturating and
wrapping forms) are in the module `<math/int>`
(`sushi_lang/sushi_stdlib/src_sushi/math/int.sushi`). They are methods of the integer
types too, so they need no import. A program loads `<math/int>` only when it calls one of
them.

## Overview

The math module provides mathematical operations for numeric types. All functions are
referred to by one name, with no type-suffixed variants such as `abs_i32` or `sqrt_f64`.
Two groups exist:

- `abs`, `min`, `max` and `divmod` are **methods** of the number types: `x.abs()`,
  `a.min(b)`, `a.max(b)`, `a.divmod(b)`. There are no free functions `abs`, `min` and `max`.
  `abs`, `min` and `max` are built-in methods; `divmod` is in `<math>`.
- The checked, saturating and wrapping methods are **methods** of the integer types:
  `a.checked_add(b)`, `a.saturating_mul(b)`, `a.wrapping_sub(b)` and the others.
- The free functions (`sqrt`, `pow`, the trigonometric, hyperbolic, logarithmic, and
  exponential functions, and `hypot`) operate on `f64` and return `f64`.

`sqrt`, `pow`, `floor`, `ceil`, `round`, `trunc`, `sin`, `cos`, the logarithms and the
exponentials compile to LLVM intrinsics. `tan`, `asin`, `acos`, `atan`, `atan2`, `sinh`,
`cosh`, `tanh` and `hypot` call the C library function of the same name.

## Constants

- `PI` — 3.141592653589793 (`f64`)
- `E` — 2.718281828459045 (`f64`)
- `TAU` — 6.283185307179586 (`f64`)

The three are names `use <math>` brings, like the functions: a unit that did not import
the module has no `PI` ([CE1001](../../error-catalog.md#ce1001)), `use <math> as m` puts them behind the dot (`m.PI`), and
a unit's own `const f64 E`, a local `PI` or a `var TAU` wins over the module's. A `const`
initializer folds them like any other constant.

## Methods: abs, min, max, clamp

These four are methods of the number types. They need no `use <math>`. The argument of
`min` and `max` has the type of the receiver, and a literal argument takes that type.

```sushi
fn main() i32:
    let i32 n = -42
    let f64 f = -3.14
    let i32 ten = 10
    let f64 low = 1.5
    println("{n.abs()}")        # 42
    println("{f.abs()}")        # 3.14
    println("{ten.min(20)}")    # 10
    println("{low.max(2.5)}")   # 2.5
    return 0
```

- `x.abs() -> T` — absolute value. `T` is a signed integer (`i8`, `i16`, `i32`, `i64`) or
  a float (`f32`, `f64`). An unsigned type has no `abs` ([CE2008](../../error-catalog.md#ce2008)).
- `a.min(T b) -> T` — the smaller of two values. `T` is any of the eight integer types,
  `f32` or `f64`. A mismatched typed argument is
  [CE2006](../../error-catalog.md#ce2006). A literal that does not fit `T` is
  [CE2073](../../error-catalog.md#ce2073).
- `a.max(T b) -> T` — the larger of two values. Same rules as `min`.
- `a.clamp(T lo, T hi) -> T` — the value, kept between `lo` and `hi`. `T` is any of the
  eight integer types, `f32` or `f64`. The bounds are put in order first, so
  `x.clamp(10, 0)` is `x.clamp(0, 10)`. It never fails.

`abs` of the smallest signed value (for example `i32` -2147483648) does not fit `T`. It
follows `--overflow`, the same as the unary minus: in the default mode `wrap` the value
stays the same, and with `--overflow=trap` it stops the program with the runtime error
[RE2032](../../error-catalog.md#re2032).

A float `min` or `max` ignores a NaN on one side: the other value comes back, as C `fmin`
and `fmax` do.

A float `clamp` gives NaN when the value is NaN, and also when a bound is NaN. A NaN value
stays NaN, as in Rust (`f64::clamp`) and Java (`Math.clamp`). Rust and Java stop the
program for a NaN bound; Sushi gives NaN and does not stop the program, as Go `min` and
`max` give NaN for a NaN argument. A value of `-0.0` between the bounds stays `-0.0`.

```sushi
fn main() i32:
    let f64 x = 7.5
    let f32 y = -2.0
    println("{x.clamp(0.0, 1.0)}")      # 1
    println("{x.clamp(10.0, 0.0)}")     # 7.5
    println("{y.clamp(0.0, 1.0)}")      # 0
    return 0
```

`abs` is a built-in method. On an integer, the compiler emits the negation `0 - x` of the
unary minus and a `select` on `x < 0` at the call. On a float, it emits one `llvm.fabs`, so
`-0.0` gives `0` and a NaN stays NaN.

`min` and `max` are built-in methods. The compiler emits each call as one LLVM intrinsic at
the call: `llvm.smin` and `llvm.smax` on a signed integer, `llvm.umin` and `llvm.umax` on an
unsigned integer, `llvm.minnum` and `llvm.maxnum` on a float. The sign of a float zero
follows `llvm.minnum`: `(-0.0).min(0.0)` can give either zero.

`clamp` is a built-in method. On an integer, it compiles to four `min` and `max`
intrinsics with no branch: `x.max(lo.min(hi)).min(lo.max(hi))`. On a float, it compiles to
`llvm.minnum` and `llvm.maxnum` for the order of the bounds, two ordered compares and
selects, and one unordered compare of the bounds for the NaN case. No branch.

## Integer Limits: min_value and max_value

### `T.min_value() -> T`, `T.max_value() -> T`

The smallest and the largest value of an integer type `T` (`i8` to `i64`, `u8` to `u64`).
They are static methods of the type: write the type name before the dot. They need no
import, and each call is one constant at the call, with no function call. A float type has
none ([CE2102](../../error-catalog.md#ce2102)). A call is a compile-time constant, so a
`const` initializer and the size of a fixed array can use it. An operation on it that
leaves the type is a compile-time overflow ([CE2077](../../error-catalog.md#ce2077)).

```sushi
fn main() i32:
    println("{i8.min_value()} {i8.max_value()}")       # -128 127
    println("{u16.max_value()}")                        # 65535
    let i64 n = i64.max_value()
    println("{n == 9223372036854775807}")               # true
    return 0
```

## Integer Division: divmod

### `a.divmod(T b) -> (T, T)`

The quotient and the remainder in one call: `(a / b, a % b)`, exactly as the two operators
give them, so the quotient truncates toward zero and the remainder has the sign of `a`.
`divmod` is a method of each **integer** type (`i8` to `i64`, `u8` to `u64`); a float has
no `divmod` ([CE2008](../../error-catalog.md#ce2008)). The divisor `b` has the type of `a`
([CE2006](../../error-catalog.md#ce2006)), and a literal divisor takes that type.

The answer is a bare tuple, with no error channel. A divisor of 0 stops the program with
the runtime error [RE2030](../../error-catalog.md#re2030), the same as `/`. A signed
`MIN.divmod(-1)` follows the overflow mode, the same as `/` and `%`: the default mode
`wrap` gives `(MIN, 0)`, and `--overflow=trap` stops the program with
[RE2031](../../error-catalog.md#re2031), because the quotient does not fit `T`.

```sushi
fn main() i32:
    let i32 a = 17
    let (i32 q, i32 r) = a.divmod(5)
    println("{q} {r}")                                   # 3 2
    let i32 n = -17
    let (nq, nr) = n.divmod(5)
    println("{nq} {nr}")                                 # -3 -2
    let u8 b = 200
    println("{b.divmod(7)}")                             # (28, 4)
    return 0
```

## Floor Division: div_floor and rem_floor

### `a.div_floor(T b) -> T`, `a.rem_floor(T b) -> T`

`div_floor` gives the quotient rounded toward negative infinity. `rem_floor` gives the
remainder that goes with it, and it has the sign of `b` (or it is 0). For each `a` and each
`b` that is not 0, `a == b * a.div_floor(b) + a.rem_floor(b)`. On an unsigned type they are
equal to `a / b` and `a % b`. On a signed type they are different from `/` and `%` only when
the remainder is not 0 and the signs of `a` and `b` are different: `-7 / 2` is -3, and
`(-7).div_floor(2)` is -4.

The two methods are built-in methods of each **integer** type (`i8` to `i64`, `u8` to
`u64`); a float has none ([CE2008](../../error-catalog.md#ce2008)). The divisor `b` has the
type of `a` ([CE2006](../../error-catalog.md#ce2006)). They need no import, and each call
is instructions at the call, with no function call.

A divisor of 0 follows the rule of `/`: a divisor that the compiler can read is the compile
error [CE0112](../../error-catalog.md#ce0112), and any other divisor of 0 stops the program
with [RE2030](../../error-catalog.md#re2030), in each overflow mode. A signed
`MIN.div_floor(-1)` and `MIN.rem_floor(-1)` follow the overflow mode, the same as `/` and
`%`: the default mode `wrap` gives `MIN` and 0, and `--overflow=trap` stops the program with
[RE2031](../../error-catalog.md#re2031). To get `Maybe.None()` for these two cases and not a
stop, use `checked_div_floor` and `checked_rem_floor`
([checked methods](#integer-overflow-checked-saturating-and-wrapping-methods)).

```sushi
fn main() i32:
    let i64 secs = -1
    println("{secs.div_floor(86400)} {secs.rem_floor(86400)}")    # -1 86399
    println("{7.div_floor(-2)} {7.rem_floor(-2)}")                # -4 -1
    println("{(-7).div_floor(2)} {(-7).rem_floor(2)}")            # -4 1
    let u8 b = 200
    println("{b.div_floor(7)} {b.rem_floor(7)}")                  # 28 4
    return 0
```

## Integer Overflow: checked, saturating and wrapping methods

The operators `+`, `-`, `*`, `/`, `%` and unary minus follow the overflow mode of the build
([Overflow](../../language-reference.md#overflow)). These methods do not. Each method gives
the same result in each mode, and no method stops the program. Use them when one operation
must have a known behaviour: a checked method when the program must know about an overflow,
a saturating method when the result must stay at the limit, and a wrapping method for a
hash, a checksum or a random-number generator.

Each method is a method of each integer type `T` (`i8` to `i64`, `u8` to `u64`). A float has
none ([CE2008](../../error-catalog.md#ce2008)). The argument `b` has the type of the
receiver, and a literal argument takes that type.

| Family | Methods | Result |
|---|---|---|
| checked | `checked_add`, `checked_sub`, `checked_mul`, `checked_div`, `checked_rem`, `checked_div_floor`, `checked_rem_floor`, `checked_neg` | `Maybe@(T)` |
| saturating | `saturating_add`, `saturating_sub`, `saturating_mul`; on a signed `T` also `saturating_neg`, `saturating_abs` | `T` |
| wrapping | `wrapping_add`, `wrapping_sub`, `wrapping_mul`, `wrapping_neg` | `T` |

- `a.checked_add(T b) -> Maybe@(T)`, `a.checked_sub(T b)`, `a.checked_mul(T b)`: the
  result in `Maybe.Some`, or `Maybe.None()` when the result is out of the range of `T`.
- `a.checked_div(T b) -> Maybe@(T)`, `a.checked_rem(T b)`: the result of `/` or `%` in
  `Maybe.Some`. A `b` of 0 gives `Maybe.None()`. On a signed type, the smallest value with
  a `b` of -1 gives `Maybe.None()` too, for `checked_div` and for `checked_rem`.
- `a.checked_div_floor(T b) -> Maybe@(T)`, `a.checked_rem_floor(T b)`: the result of
  `div_floor` or `rem_floor` in `Maybe.Some`, with the same `Maybe.None()` cases as
  `checked_div` and `checked_rem`.
- `a.checked_neg() -> Maybe@(T)`: the negated value. On a signed type, the smallest value
  gives `Maybe.None()`. On an unsigned type, 0 gives `Maybe.Some(0)`, and each other value
  gives `Maybe.None()`.
- `a.saturating_add(T b) -> T`, `a.saturating_sub(T b)`, `a.saturating_mul(T b)`: the
  result, clamped to the range of `T`. A result below the smallest value gives the smallest
  value (0 on an unsigned type), and a result above the largest value gives the largest
  value.
- `a.saturating_neg() -> T`, `a.saturating_abs() -> T`: the negated value and the value
  without its sign, on a signed `T` only. The smallest value gives the largest value
  (`i8` -128 gives 127), as in Rust. An unsigned type has neither
  ([CE2008](../../error-catalog.md#ce2008)): Rust has no `saturating_neg` and no
  `saturating_abs` on an unsigned type, and `0 - a` on an unsigned type saturates to 0 for
  each value, which `saturating_sub` gives.
- `a.wrapping_add(T b) -> T`, `a.wrapping_sub(T b)`, `a.wrapping_mul(T b)`,
  `a.wrapping_neg()`: the result with the bits that leave `T` lost, the same as the
  operator with `--overflow=wrap`. On a signed type, `wrapping_neg` of the smallest value
  gives the smallest value. On an unsigned type, `wrapping_neg` gives `0 - a` modulo the
  size of `T`.

```sushi
fn main() i32:
    let i8 big = 127
    let i8 small = -128
    let u8 zero = 0
    println("{big.checked_add(1).is_none()}")          # true
    println("{big.checked_add(-27).realise(0)}")       # 100
    println("{small.checked_div(-1).is_none()}")       # true
    println("{small.checked_div_floor(3).realise(0)}")  # -43
    println("{big.saturating_add(1)}")                 # 127
    println("{small.saturating_mul(-1)}")              # 127
    println("{zero.saturating_sub(1)}")                # 0
    println("{small.saturating_neg()}")                # 127
    println("{small.saturating_abs()}")                # 127
    println("{big.wrapping_add(1)}")                   # -128
    println("{small.wrapping_neg()}")                  # -128
    println("{zero.wrapping_sub(1)}")                  # 255
    return 0
```

`wrapping_add`, `wrapping_sub`, `wrapping_mul` and `wrapping_neg` are built-in methods.
The compiler emits each call as one LLVM `add`, `sub` or `mul` with no `nsw` or `nuw` flag
(`wrapping_neg` is `sub 0, a`), at the call, so no call goes to a function in another unit.
The saturating methods are built-in methods too. `saturating_add` and
`saturating_sub` compile to the LLVM intrinsics `llvm.sadd.sat` and `llvm.ssub.sat`
(`llvm.uadd.sat` and `llvm.usub.sat` on an unsigned type). `saturating_mul` compiles to
`llvm.smul.fix.sat` (`llvm.umul.fix.sat` on an unsigned type) with the scale `0`, so it
does not divide. `saturating_neg` compiles to `llvm.ssub.sat` of `0` and the value, and
`saturating_abs` to the same intrinsic and a `select` on `a < 0`. Each is one intrinsic at
the call.

`checked_add`, `checked_sub`, `checked_mul` and `checked_neg` are built-in methods too.
`checked_add`, `checked_sub` and `checked_mul` compile to the LLVM intrinsics
`llvm.sadd.with.overflow`, `llvm.ssub.with.overflow` and `llvm.smul.with.overflow`
(`llvm.uadd.with.overflow` and the others on an unsigned type), at the call. The overflow
bit of the intrinsic selects `Maybe.None()` or `Maybe.Some`, so `checked_mul` does not
divide. On a signed type, `checked_neg` is `llvm.ssub.with.overflow` of `0` and the value.
On an unsigned type, it compares the value with `0`. `checked_div`, `checked_rem`,
`checked_div_floor` and `checked_rem_floor` are Sushi source in `<math>`.

## Integer Helpers

The module `<math/int>` gives these methods on the eight integer types. They need no
import. `T` is the type of the receiver, and `U` is its unsigned twin (`u32` for `i32`, and
`T` itself for an unsigned `T`). A `gcd` or an `lcm` is a result in `U`, because the
magnitude of the smallest signed value (for example 2147483648 for `i32`) does not fit `T`.

| Method | Returns | Rule |
|---|---|---|
| `a.gcd(T b)` | `U` | The greatest common divisor of the magnitudes. `x.gcd(0)` is the magnitude of `x`; `0.gcd(0)` is 0. It never fails |
| `a.lcm(T b)` | `U` | The least common multiple of the magnitudes; 0 when one operand is 0. When it does not fit `U`, it follows the overflow mode, as `*` does |
| `a.checked_lcm(T b)` | `Maybe@(U)` | The least common multiple, or `Maybe.None()` when it does not fit `U`. It never fails |
| `a.pow(u32 e)` | `T` | The value to the power `e`; `x.pow(0)` is 1. When it does not fit `T`, it follows the overflow mode, as `*` does |
| `a.checked_pow(u32 e)` | `Maybe@(T)` | The power, or `Maybe.None()` when it does not fit `T`. It never fails |
| `a.saturating_pow(u32 e)` | `T` | The power, or the limit of `T` nearer to it: the smallest `T` for a negative value and an odd `e`, else the largest. It never fails |
| `a.wrapping_pow(u32 e)` | `T` | The power modulo 2 to the power of the width of `T`; the result of `pow` in the wrap mode. It never fails |
| `a.clamp(T lo, T hi)` | `T` | The value, kept between `lo` and `hi`. The bounds are put in order first, so `x.clamp(10, 0)` is `x.clamp(0, 10)`. It never fails. A built-in method, also on `f32` and `f64` ([clamp](#methods-abs-min-max-clamp)) |
| `a.swap_bytes()` | `T` | The bytes in the reverse order. A one-byte value does not change. It never fails. A built-in method |
| `a.rotate_left(u32 n)` | `T` | The bits moved `n` places to the left; the bits that leave at the top come in at the bottom. The count is taken modulo the width of `T`. It never fails. A built-in method |
| `a.rotate_right(u32 n)` | `T` | The bits moved `n` places to the right; the bits that leave at the bottom come in at the top. The count is taken modulo the width of `T`. It never fails. A built-in method |

```sushi
fn main() i32:
    let i32 n = 42
    let u16 word = 0x1234
    let i32 lowest = -2147483648
    let u8 byte = 17
    println("{lowest.gcd(0)}")           # 2147483648 (a u32)
    println("{n.lcm(-4)}")               # 84
    println("{byte.checked_lcm(19).is_none()}")  # true: 323 does not fit a u8
    let i32 ten = 10
    println("{ten.pow(9)}")                         # 1000000000
    println("{ten.checked_pow(10).is_none()}")      # true
    println("{ten.saturating_pow(10)}")             # 2147483647
    println("{ten.wrapping_pow(10)}")               # 1410065408
    println("{n.clamp(0, 10)}")          # 10
    println("{n.clamp(100, 50)}")        # 50
    println("{word.swap_bytes()}")       # 13330 (0x3412)
    println("{word.rotate_left(4)}")     # 9025 (0x2341)
    println("{word.rotate_right(20)}")   # 16675 (0x4123): 20 modulo 16 is 4
    return 0
```

`clamp`, `swap_bytes`, `rotate_left` and `rotate_right` are built-in methods: they are in
this table for their rules, and a call of them loads no module.
`swap_bytes` compiles to the LLVM intrinsic `llvm.bswap`. `rotate_left` and `rotate_right`
compile to the funnel shifts `llvm.fshl` and `llvm.fshr`, with the value as both operands.
A funnel shift takes its count modulo the width, so a count of the width or more never
stops the program, in each overflow mode: `x.rotate_left(32)` on a `u32` is `x`. A rotate
of a signed value moves its bits as the rotate of its unsigned twin does. The `pow` methods multiply by
squaring, so a large exponent takes at most 32 steps. They do not square the base after the
last bit of the exponent, so `2.pow(30)` on an `i32` does not stop the program in the trap
mode. The exponent is a `u32`, so a negative exponent is a compile error (CE2073 for a
literal).

## Floating-Point Functions

The remaining functions take `f64` arguments and return `f64`. (Pass an `f32` and you will
get a type-mismatch error; cast to `f64` first with `as f64`.)

### Square Root and Power

```sushi
use <math>

fn main() i32:
    let f64 root = sqrt(16.0)        # 4.0
    let f64 result = pow(2.0, 3.0)   # 8.0

    return 0
```

**Functions:**
- `sqrt(f64 value) -> f64` — square root. Negative inputs produce NaN.
- `pow(f64 base, f64 exponent) -> f64` — `base` raised to `exponent`.

### Rounding: floor, ceil, round, trunc

```sushi
use <math>

fn main() i32:
    let f64 a = floor(3.7)    # 3.0  (round down)
    let f64 b = ceil(3.2)     # 4.0  (round up)
    let f64 c = round(3.5)    # 4.0  (nearest, ties away from zero)
    let f64 d = trunc(3.9)    # 3.0  (toward zero)

    return 0
```

**Functions:**
- `floor(f64 value) -> f64` — largest integer not greater than `value`.
- `ceil(f64 value) -> f64` — smallest integer not less than `value`.
- `round(f64 value) -> f64` — nearest integer; half-way cases round away from zero.
- `trunc(f64 value) -> f64` — drop the fractional part (round toward zero).

### Trigonometric Functions

All trigonometric functions operate on radians.

```sushi
use <math>

fn main() i32:
    let f64 angle = PI / 4.0

    let f64 s = sin(angle)   # ~0.707
    let f64 c = cos(angle)   # ~0.707
    let f64 t = tan(angle)   # ~1.0

    return 0
```

**Functions:**
- `sin(f64 x) -> f64` — sine of x (radians)
- `cos(f64 x) -> f64` — cosine of x (radians)
- `tan(f64 x) -> f64` — tangent of x (radians)

### Inverse Trigonometric: asin, acos, atan, atan2

```sushi
use <math>

fn main() i32:
    let f64 a = asin(1.0)         # PI/2
    let f64 b = acos(0.0)         # PI/2
    let f64 c = atan(1.0)         # PI/4
    let f64 d = atan2(1.0, 1.0)   # PI/4 (y/x with quadrant)

    return 0
```

**Functions:**
- `asin(f64 x) -> f64` — arc sine, returns radians in [-PI/2, PI/2]
- `acos(f64 x) -> f64` — arc cosine, returns radians in [0, PI]
- `atan(f64 x) -> f64` — arc tangent, returns radians in [-PI/2, PI/2]
- `atan2(f64 y, f64 x) -> f64` — arc tangent of y/x, using signs to determine quadrant

### Hyperbolic Functions

```sushi
use <math>

fn main() i32:
    let f64 x = 1.0

    let f64 s = sinh(x)   # ~1.175
    let f64 c = cosh(x)   # ~1.543
    let f64 t = tanh(x)   # ~0.762

    return 0
```

**Functions:**
- `sinh(f64 x) -> f64` — hyperbolic sine
- `cosh(f64 x) -> f64` — hyperbolic cosine
- `tanh(f64 x) -> f64` — hyperbolic tangent

### Logarithmic Functions

```sushi
use <math>

fn main() i32:
    let f64 ln_e = log(E)           # 1.0 (natural log)
    let f64 log2_8 = log2(8.0)      # 3.0
    let f64 log_100 = log10(100.0)  # 2.0

    return 0
```

**Functions:**
- `log(f64 x) -> f64` — natural logarithm (base e)
- `log2(f64 x) -> f64` — base-2 logarithm
- `log10(f64 x) -> f64` — base-10 logarithm

Logarithm of non-positive values produces NaN or -Infinity.

### Exponential Functions

```sushi
use <math>

fn main() i32:
    let f64 e_squared = exp(2.0)   # ~7.389 (e^2)
    let f64 two_cubed = exp2(3.0)  # 8.0 (2^3)

    return 0
```

**Functions:**
- `exp(f64 x) -> f64` — e raised to power x
- `exp2(f64 x) -> f64` — 2 raised to power x

### hypot

```sushi
use <math>

fn main() i32:
    let f64 h = hypot(3.0, 4.0)   # 5.0 (classic 3-4-5 triangle)
    let f64 dist = hypot(6.0, 8.0)  # 10.0

    return 0
```

**Function:**
- `hypot(f64 x, f64 y) -> f64` — equivalent to `sqrt(x*x + y*y)`, computed without overflow.

## IEEE 754 Behavior

Floating-point operations follow the IEEE 754 standard:

- **NaN propagation:** operations with NaN inputs produce NaN
- **Infinity:** a division by a computed zero produces infinity (`let f64 z = 0.0` then
  `1.0 / z`), and `sqrt(-1.0)` produces NaN. A divisor that the compiler can read and
  that holds zero, such as `1.0 / 0.0`, is [CE0112](../../error-catalog.md#ce0112)
- **Rounding:** round to nearest, ties to even (except `round()`, which rounds away from zero)

## Example: Computing Distance

```sushi
use <math>

fn distance(f64 x1, f64 y1, f64 x2, f64 y2) f64:
    let f64 dx = x2 - x1
    let f64 dy = y2 - y1
    return hypot(dx, dy)

fn main() i32:
    let f64 d = distance(0.0, 0.0, 3.0, 4.0)
    println("Distance: {d}")   # Distance: 5

    return 0
```

!!! note
    Whole-valued floats print without a trailing `.0` — `5.0` displays as `5`.

## See Also

- [Standard Library Reference](../../standard-library.md) - Complete stdlib reference
- [Language Reference](../../language-reference.md) - Numeric types and operators
