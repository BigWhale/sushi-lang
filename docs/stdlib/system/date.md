# Date Module

[← Back to Standard Library](../../standard-library.md)

The `DateTime` type: an instant in UTC, with its calendar date and its time of day.

## Import

```sushi
use <time/date>
```

## Overview

A `DateTime` is an instant: the unix seconds (`i64`) and the nanoseconds of the second
(`i32`) since 1970-01-01 00:00:00 UTC. A `DateTime` is always UTC. Local time zones are not
in this version.

The methods give the civil parts of the instant: the year, the month, the day, the hour,
the minute, the second and the weekday. The calendar is the proleptic Gregorian calendar:
the rules of today apply also before 1582. The year 0 is the year before the year 1.
Leap seconds are not counted: each day has 86,400 seconds.

**Available types:**
- `DateTime` - An instant in UTC
- `Weekday` - A day of the week, `Monday` to `Sunday`
- `DateError` - The error of `DateTime.from_civil`

`plus`, `minus` and `since` take or give a `Duration` of `<time>`. Write `use <time>` also
when the program names `Duration`.

```sushi
use <time>
use <time/date>

fn main() i32:
    match DateTime.from_civil(2024, 2, 28, 23, 0, 0, 0):
        Result.Ok(t) ->
            let DateTime later = t.plus(Duration.from_secs(7200))
            println("{later.year()}-{later.month()}-{later.day()} {later.hour()}h")
            println("{later.weekday()}")
            println("{later.since(t)}")
        Result.Err(_) -> println("not valid")
    return 0
```

This prints `2024-2-29 1h`, `Weekday.Thursday` and `7200s`.

## DateTime

`DateTime` is a `public opaque struct`: a program cannot construct it with its fields, and
cannot read or write the fields. Use the statics and the methods.

### Rules

- **The nanoseconds are always from 0 to 999,999,999**, also before 1970.
  `DateTime.from_unix_nanos(-1)` is 1969-12-31 23:59:59.999999999: the division rounds
  down, not toward zero.
- **`from_civil` checks each part.** A part out of its range gives
  `DateError.OutOfRange`: a year outside -999,999,999 to 999,999,999, a month outside 1 to
  12, a day that the month does not have, an hour outside 0 to 23, a minute or a second
  outside 0 to 59, a nanosecond outside 0 to 999,999,999. February 29 is valid only in a
  leap year: 2000-02-29 and 2024-02-29 exist, 1900-02-29 and 2100-02-29 do not. A second of
  60 is not valid.
- **The arithmetic saturates.** `plus`, `minus` and `since` give the smallest or the
  largest value when the result is out of the range. They never wrap, and they never stop
  the program.
- **`==` and `<` compare two instants.** The seconds compare first, then the nanoseconds.

```sushi
use <time/date>

fn main() i32:
    let DateTime t = DateTime.from_unix_nanos(-1)
    println("{t.year()}-{t.month()}-{t.day()} {t.hour()}:{t.minute()}:{t.second()}")
    println(t.nanosecond())
    match DateTime.from_civil(1900, 2, 29, 0, 0, 0, 0):
        Result.Ok(_) -> println("ok")
        Result.Err(e) -> println("{e}")
    println(t < DateTime.from_unix(0))
    return 0
```

This prints `1969-12-31 23:59:59`, `999999999`, `DateError.OutOfRange` and `true`.

### Statics

| Static | Result |
|---|---|
| `DateTime.now()` | The instant of now, from the wall clock |
| `DateTime.from_unix(i64 secs)` | The instant `secs` seconds after 1970-01-01 00:00:00 UTC, with 0 nanoseconds |
| `DateTime.from_unix_nanos(i64 nanos)` | The instant `nanos` nanoseconds after 1970-01-01 00:00:00 UTC; the division rounds down |
| `DateTime.from_civil(i64 year, i32 month, i32 day, i32 hour, i32 minute, i32 second, i32 nanosecond) -> Result@(DateTime, DateError)` | The instant of the civil parts, in UTC; `DateError.OutOfRange` when a part is out of its range |

### Methods

| Method | Result |
|---|---|
| `unix() -> i64` | The whole seconds since 1970-01-01 00:00:00 UTC |
| `nanosecond() -> i32` | The nanoseconds of the second, from 0 to 999,999,999 |
| `year() -> i64` | The year |
| `month() -> i32` | The month, from 1 to 12 |
| `day() -> i32` | The day of the month, from 1 to 31 |
| `hour() -> i32` | The hour, from 0 to 23 |
| `minute() -> i32` | The minute, from 0 to 59 |
| `second() -> i32` | The second, from 0 to 59 |
| `weekday() -> Weekday` | The day of the week |
| `plus(Duration d) -> DateTime` | The instant moved forward by `d`, saturated |
| `minus(Duration d) -> DateTime` | The instant moved back by `d`, saturated |
| `since(DateTime earlier) -> Duration` | The time from `earlier` to the instant, saturated; it is negative when `earlier` comes after the instant |

## Weekday

`public enum Weekday` has the variants `Monday`, `Tuesday`, `Wednesday`, `Thursday`,
`Friday`, `Saturday` and `Sunday`, in this order. `"{w}"` gives `Weekday.Thursday`.

```sushi
use <time/date>

fn main() i32:
    match DateTime.from_unix(0).weekday():
        Weekday.Saturday -> println("weekend")
        Weekday.Sunday -> println("weekend")
        _ -> println("workday")
    return 0
```

This prints `workday`.

## DateError

`public error DateError` is the error type of the module.

| Variant | Meaning |
|---|---|
| `Syntax(i64)` | The text does not have the form. The payload is the byte offset of the first byte that does not fit, or the length of the text when the text ends too early |
| `OutOfRange` | A part of the date or of the time is out of its range |

`DateTime.from_civil` gives `OutOfRange` only.

## Implementation

The module is Sushi source, `sushi_stdlib/src_sushi/time/date.sushi`. It uses no C
function: `DateTime.now()` reads `now_ns()` of `<time>`. The conversion between a day
number and a civil date is the algorithm of Howard Hinnant (`days_from_civil` and
`civil_from_days`), with a division that rounds down.

## See Also

- [Time Module](time.md) - `Duration`, `Instant` and the clocks
