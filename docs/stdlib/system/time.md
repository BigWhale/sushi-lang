# Time Module

[← Back to Standard Library](../../standard-library.md)

A sleep that uses POSIX `nanosleep()`, three clock reads, the `Duration` type and the
`Instant` type.

## Import

```sushi
use <time>
```

## Overview

The time module provides one sleep and three clock reads. The sleep uses POSIX
`nanosleep()`; the clocks use POSIX `clock_gettime()`.

**Available functions:**
- `sleep()` - Sleep for a `Duration`
- `now()` - Read the unix clock, in seconds
- `monotonic_ns()` - Read the monotonic clock, in nanoseconds
- `now_ns()` - Read the unix clock, in nanoseconds

**Available types:**
- `Duration` - A signed span of time, in nanoseconds
- `Instant` - A point on the monotonic clock

`sleep()` has the `StdError` error channel. It returns `Result@(Duration, StdError)`:
`Duration.zero()` when the sleep is complete, or the remaining time when a signal stops
the sleep. A negative duration returns `Result.Err(StdError.Error)`. The clock functions
are bare and return `i64`. A clock cannot fail for a valid clock id; if `clock_gettime()`
fails, the program stops with [RE2026](../../error-catalog.md#re2026).

The examples use `match` or `.realise(...)` in `main`. `main` is bare, so `??` in `main` is
[CE0131](../../error-catalog.md#ce0131).

## Functions

### `sleep(Duration d) -> Result@(Duration, StdError)`

Sleep for a duration.

```sushi
use <time>

fn main() i32:
    println("Waiting 500ms...")
    match sleep(Duration.from_millis(500)):
        Result.Ok(left) -> println("Done! Remaining: {left}")
        Result.Err(_) -> println("Sleep failed")

    return 0
```

This prints `Waiting 500ms...` and then `Done! Remaining: 0s`.

**Parameters:**
- `d` - The duration of the sleep. Make it with `Duration.from_secs`, `from_millis`,
  `from_micros` or `from_nanos`.

**Returns:** `Result@(Duration, StdError)`
- `Duration.zero()` when the sleep is complete
- The remaining time when a signal stops the sleep
- `Result.Err(StdError.Error)` when `d` is negative

### `now() -> i64`

Read the wall clock as unix time: whole seconds since 1970-01-01 00:00:00 UTC.

```sushi
use <time>

fn main() i32:
    let i64 t = now()
    println("unix time: {t}")
    return 0
```

**Notes:**
- The wall clock can jump (NTP adjustment, manual change). Do not measure durations with it; use `monotonic_ns()`.
- The value is UTC. For the calendar date and the time of day, use `DateTime` of
  [`<time/date>`](date.md).
- `now_ns()` gives the same clock in nanoseconds.

### `monotonic_ns() -> i64`

Read the monotonic clock, in nanoseconds. The clock never goes backward and is independent of the wall clock. Only the difference between two reads has meaning; the zero point is unspecified (boot time on most systems).

```sushi
use <time>

fn main() i32:
    let i64 start = monotonic_ns()
    sleep(Duration.from_millis(50)).realise(Duration.zero())
    let i64 elapsed_ms = (monotonic_ns() - start) / 1_000_000
    println("slept for about {elapsed_ms} ms")
    return 0
```

**Notes:**
- An i64 nanosecond count covers about 292 years; overflow is not a practical concern.
- The resolution is platform dependent; expect at least microsecond granularity.

### `now_ns() -> i64`

Read the wall clock as unix time in nanoseconds: the nanoseconds since 1970-01-01 00:00:00
UTC.

```sushi
use <time>

fn main() i32:
    println("{now_ns() / 1_000_000_000 >= now() - 1}")
    return 0
```

This prints `true`.

**Notes:**
- The wall clock can change, as for `now()`. To measure a duration, use `Instant`.

## Duration

`Duration` is a signed span of time. It holds one `i64`, the nanoseconds, so the range is
about 292 years in each direction. A negative duration is a span back in time.

The struct is opaque: a program cannot construct it with its field, and cannot read or
write the field. Use the statics and the methods.

### Rules

- **Construction is through statics only.** `Duration.zero()`, `Duration.from_secs(i64)`,
  `Duration.from_millis(i64)`, `Duration.from_micros(i64)` and `Duration.from_nanos(i64)`.
- **The arithmetic saturates.** `from_secs`, `from_millis`, `from_micros`, `plus`, `minus`,
  `times` and `abs` give the smallest or the largest value when the result is out of the range
  of `i64` nanoseconds. They never wrap, and they never stop the program, in each
  `--overflow` mode.
- **The accessors truncate toward zero.** `Duration.from_millis(-1500).as_secs()` is `-1`,
  and its `subsec_nanos()` is `-500000000`: the rest has the sign of the duration.
- **`Display` gives seconds.** The text is the whole seconds, then a `.` and the fraction
  when the fraction is not zero, then `s`. The fraction has no trailing zeros: `1.5s`,
  `0s`, `-0.25s`, `3600s`, `0.000000001s`.
- **`Default` gives zero.** With `use <default>`, `Duration.default()` is the duration of
  zero, the same as `Duration.zero()`.
- **`==` and `<` compare the nanoseconds.** `Duration.from_millis(1000) == Duration.from_secs(1)`
  is `true`.

```sushi
use <time>

fn main() i32:
    let Duration d = Duration.from_secs(2).plus(Duration.from_millis(1))
    println("{d}")
    println(d.as_millis())
    println(Duration.from_millis(250).times(4) == Duration.from_secs(1))
    return 0
```

This prints `2.001s`, `2001` and `true`.

### Statics

| Static | Result |
|---|---|
| `Duration.zero()` | A duration of zero |
| `Duration.from_secs(i64 secs)` | `secs` seconds, saturated |
| `Duration.from_millis(i64 millis)` | `millis` milliseconds, saturated |
| `Duration.from_micros(i64 micros)` | `micros` microseconds, saturated |
| `Duration.from_nanos(i64 nanos)` | `nanos` nanoseconds |

### Methods

| Method | Result |
|---|---|
| `as_secs() -> i64` | The whole seconds, truncated toward zero |
| `as_millis() -> i64` | The whole milliseconds, truncated toward zero |
| `as_micros() -> i64` | The whole microseconds, truncated toward zero |
| `as_nanos() -> i64` | The nanoseconds |
| `subsec_nanos() -> i32` | The nanoseconds that are not a whole second, with the sign of the duration |
| `as_secs_f64() -> f64` | The seconds, with the fraction |
| `is_negative() -> bool` | `true` when the duration is less than zero |
| `is_zero() -> bool` | `true` when the duration is zero |
| `abs() -> Duration` | The size of the duration, with no sign; the most negative duration gives the most positive one |
| `plus(Duration other) -> Duration` | The sum, saturated |
| `minus(Duration other) -> Duration` | The difference, saturated |
| `times(i64 factor) -> Duration` | The product, saturated |

## Instant

`Instant` is a point on the monotonic clock (`CLOCK_MONOTONIC`). The clock never goes
back. Only the difference between two instants has a meaning. The struct is opaque.
`==` and `<` compare two instants.

| Member | Result |
|---|---|
| `Instant.now()` | The instant of now |
| `elapsed() -> Duration` | The time from the instant to now; it is not negative |
| `since(Instant earlier) -> Duration` | The time from `earlier` to the instant; it is negative when `earlier` comes after the instant |
| `plus(Duration d) -> Instant` | The instant moved by `d`, saturated |

```sushi
use <time>

fn main() i32:
    let Instant start = Instant.now()
    sleep(Duration.from_millis(50)).realise(Duration.zero())
    let Duration taken = start.elapsed()
    println("slept for about {taken.as_millis()} ms")
    return 0
```

## Platform Notes

### Precision

The actual sleep precision is limited by the OS scheduler:
- **macOS:** Typically ~1ms minimum precision
- **Linux:** Typically ~1ms minimum precision (depends on kernel configuration)
- Requesting shorter sleep times may result in longer actual sleep

### Signal Interruption

A signal (for example, SIGINT from Ctrl+C) can stop a sleep. When a signal stops it:
- The function returns early.
- The value is `Result.Ok` with the remaining time, a `Duration` that is more than zero.
  The stop is not an error, so `??` does not see it. Compare the value with
  `Duration.zero()`.

```sushi
use <time>

fn main() i32:
    match sleep(Duration.from_secs(1)):
        Result.Ok(remaining) ->
            if (remaining == Duration.zero()):
                println("Completed full sleep")
            else:
                println("Interrupted with {remaining} remaining")
        Result.Err(_) ->
            println("Sleep failed")
    return 0
```

## Implementation

The module is Sushi source, `sushi_stdlib/src_sushi/time.sushi`. It calls the C library
through an `unsafe external` block:
- `sleep()` refuses a negative duration. It divides the duration into seconds and
  nanoseconds, and calls `nanosleep()`. It makes the remaining time from the `rem`
  timespec of `nanosleep()`.
- The clocks call `clock_gettime()`: `now()` and `now_ns()` read `CLOCK_REALTIME`, and
  `monotonic_ns()` and `Instant.now()` read `CLOCK_MONOTONIC`. The clock ids, the size of
  `struct timespec` and `EINTR` come from `<sys/platform>`.
- A sleep that a signal stops is not started again. The function gives the remaining time.

## Best Practices

- Make the duration with the static of the unit you think in: `Duration.from_millis(16)`,
  `Duration.from_secs(2)`.
- Always handle the `Result` of `sleep()` with `??`, `match` or `.realise(...)`.
- Be aware of scheduler limitations for sub-millisecond sleep.
- Avoid busy-waiting loops; use `sleep()` instead.

## Common Use Cases

These fragments are the body of a function with the `StdError` channel, so `??` can
propagate a failed sleep. `process_item`, `try_operation` and `render_frame` stand for
your own functions.

**Rate limiting:**
```sushi
foreach(i in 0..100):
    process_item(i)
    sleep(Duration.from_millis(10))??  # 10ms delay between items
```

**Retry with backoff:**
```sushi
fn retry_operation() i32 | StdError:
    foreach(attempt in 0..5):
        match try_operation():
            Result.Ok(value) ->
                return Result.Ok(value)
            Result.Err(_) ->
                println("Attempt {attempt} failed, retrying...")
                sleep(Duration.from_secs(1))??  # 1 second backoff
    return Result.Err(StdError.Error)
```

**Animation timing:**
```sushi
foreach(frame in 0..60):
    render_frame(frame)
    sleep(Duration.from_millis(16))??  # ~60 FPS
```

## See Also

- [Date Module](date.md) - `DateTime`, an instant in UTC with its calendar date
- [Random Module](random.md) - For random delays
- [Environment Module](env.md) - For environment-based configuration
- [I/O Console](../io/console.md) - For progress indicators
