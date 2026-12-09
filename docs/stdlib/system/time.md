# Time Module

[← Back to Standard Library](../../standard-library.md)

Sleep functions that use POSIX `nanosleep()`, three clock reads, the `Duration` type and the
`Instant` type.

## Import

```sushi
use <time>
```

## Overview

The time module provides sleep functions with various granularities and two clock reads. The sleep functions use POSIX `nanosleep()` internally; the clocks use POSIX `clock_gettime()`.

**Available functions:**
- `sleep()` - Sleep for N seconds
- `msleep()` - Sleep for N milliseconds
- `usleep()` - Sleep for N microseconds
- `nanosleep()` - Sleep with nanosecond precision
- `now()` - Read the unix clock, in seconds
- `monotonic_ns()` - Read the monotonic clock, in nanoseconds
- `now_ns()` - Read the unix clock, in nanoseconds

**Available types:**
- `Duration` - A signed span of time, in nanoseconds
- `Instant` - A point on the monotonic clock

The sleep functions have the `StdError` error channel. They return `Result@(i32, StdError)` with 0 on success, or remaining microseconds if interrupted by a signal. A duration that is not valid (a negative value, or nanoseconds of 1,000,000,000 or more) returns `Result.Err(StdError.Error)`. The clock functions are bare and return `i64`. A clock cannot fail for a valid clock id; if `clock_gettime()` fails, the program stops with [RE2026](../../error-catalog.md#re2026).

A literal argument takes its type from the parameter, so `msleep(500)` needs no cast. The
examples use `match` or `.realise(...)` in `main`. `main` is bare, so `??` in `main` is
[CE0131](../../error-catalog.md#ce0131).

## Functions

### `sleep(i64 seconds) -> Result@(i32, StdError)`

Sleep for N seconds.

```sushi
use <time>

fn main() i32:
    println("Waiting 1 second...")
    match sleep(1):
        Result.Ok(_) -> println("Done!")
        Result.Err(_) -> println("Sleep failed")

    return 0
```

**Parameters:**
- `seconds` - Number of seconds to sleep

**Returns:** `Result@(i32, StdError)`
- `0` on success
- Remaining microseconds if interrupted by signal
- `Result.Err(StdError.Error)` if the duration is not valid

### `msleep(i64 milliseconds) -> Result@(i32, StdError)`

Sleep for N milliseconds.

```sushi
use <time>

fn main() i32:
    println("Waiting 500ms...")
    match msleep(500):
        Result.Ok(_) -> println("Done!")
        Result.Err(_) -> println("Sleep failed")

    return 0
```

**Parameters:**
- `milliseconds` - Number of milliseconds to sleep

**Returns:** `Result@(i32, StdError)`
- `0` on success
- Remaining microseconds if interrupted by signal
- `Result.Err(StdError.Error)` if the duration is not valid

### `usleep(i64 microseconds) -> Result@(i32, StdError)`

Sleep for N microseconds.

```sushi
use <time>

fn main() i32:
    println("Waiting 1000 microseconds...")
    match usleep(1000):
        Result.Ok(_) -> println("Done!")
        Result.Err(_) -> println("Sleep failed")

    return 0
```

**Parameters:**
- `microseconds` - Number of microseconds to sleep

**Returns:** `Result@(i32, StdError)`
- `0` on success
- Remaining microseconds if interrupted by signal
- `Result.Err(StdError.Error)` if the duration is not valid

### `nanosleep(i64 seconds, i64 nanoseconds) -> Result@(i32, StdError)`

Sleep with nanosecond precision.

```sushi
use <time>

fn main() i32:
    # Sleep for 1.5 seconds
    match nanosleep(1, 500000000):
        Result.Ok(_) -> println("Done!")
        Result.Err(_) -> println("Sleep failed")

    return 0
```

**Parameters:**
- `seconds` - Number of seconds to sleep
- `nanoseconds` - Additional nanoseconds (0-999,999,999)

**Returns:** `Result@(i32, StdError)`
- `0` on success
- Remaining microseconds if interrupted by signal
- `Result.Err(StdError.Error)` if the duration is not valid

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
- The value is UTC. Civil date conversion is a separate concern.
- `now_ns()` gives the same clock in nanoseconds.

### `monotonic_ns() -> i64`

Read the monotonic clock, in nanoseconds. The clock never goes backward and is independent of the wall clock. Only the difference between two reads has meaning; the zero point is unspecified (boot time on most systems).

```sushi
use <time>

fn main() i32:
    let i64 start = monotonic_ns()
    msleep(50).realise(0)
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
- **The arithmetic saturates.** `from_secs`, `from_millis`, `from_micros`, `plus`, `minus`
  and `times` give the smallest or the largest value when the result is out of the range
  of `i64` nanoseconds. They never wrap, and they never stop the program, in each
  `--overflow` mode.
- **The accessors truncate toward zero.** `Duration.from_millis(-1500).as_secs()` is `-1`,
  and its `subsec_nanos()` is `-500000000`: the rest has the sign of the duration.
- **`Display` gives seconds.** The text is the whole seconds, then a `.` and the fraction
  when the fraction is not zero, then `s`. The fraction has no trailing zeros: `1.5s`,
  `0s`, `-0.25s`, `3600s`, `0.000000001s`.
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
    msleep(50).realise(0)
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

All sleep functions can be interrupted by signals (e.g., SIGINT from Ctrl+C). When interrupted:
- The function returns early
- Return value indicates remaining sleep time in microseconds
- A remaining time of more than 2,147,483,647 microseconds (about 35 minutes) returns 2,147,483,647
- Use pattern matching or `??` operator to handle interruption

```sushi
use <time>

match msleep(1000):
    Result.Ok(remaining) ->
        if (remaining == 0):
            println("Completed full sleep")
        else:
            println("Interrupted with {remaining} microseconds remaining")
    Result.Err(_) ->
        println("Sleep failed")
```

## Implementation

The module is Sushi source, `sushi_stdlib/src_sushi/time.sushi`. It calls the C library
through an `unsafe external` block:
- The sleep functions call `nanosleep()`. `sleep`, `msleep` and `usleep` divide their
  argument into seconds and nanoseconds, and call `nanosleep`. The division truncates
  toward zero, so a negative argument gives a negative part, and the sleep is not valid.
- The clocks call `clock_gettime()`: `now()` and `now_ns()` read `CLOCK_REALTIME`, and
  `monotonic_ns()` and `Instant.now()` read `CLOCK_MONOTONIC`. The clock ids, the size of `struct timespec` and `EINTR` come
  from `<sys/platform>`.
- A sleep that a signal stops is not started again. The function gives the remaining time.

## Best Practices

- Use `sleep()` for coarse-grained delays (seconds)
- Use `msleep()` for UI delays and polling intervals
- Use `usleep()` for fine-grained timing
- Use `nanosleep()` when you need explicit control
- Always handle Result with `??` or pattern matching
- Be aware of scheduler limitations for sub-millisecond sleep
- Avoid busy-waiting loops - use sleep functions instead

## Common Use Cases

These fragments are the body of a function with the `StdError` channel, so `??` can
propagate a failed sleep. `process_item`, `try_operation` and `render_frame` stand for
your own functions.

**Rate limiting:**
```sushi
foreach(i in 0..100):
    process_item(i)
    msleep(10)??  # 10ms delay between items
```

**Retry with backoff:**
```sushi
fn retry_operation() Result@(i32, StdError):
    foreach(attempt in 0..5):
        match try_operation():
            Result.Ok(value) ->
                return Result.Ok(value)
            Result.Err(_) ->
                println("Attempt {attempt} failed, retrying...")
                msleep(1000)??  # 1 second backoff
    return Result.Err(StdError.Error)
```

**Animation timing:**
```sushi
foreach(frame in 0..60):
    render_frame(frame)
    msleep(16)??  # ~60 FPS
```

## See Also

- [Random Module](random.md) - For random delays
- [Environment Module](env.md) - For environment-based configuration
- [I/O Console](../io/console.md) - For progress indicators
