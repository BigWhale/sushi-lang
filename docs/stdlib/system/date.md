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
the minute, the second and the weekday. `to_rfc3339` writes the instant as RFC 3339 text,
and `DateTime.parse_rfc3339` reads it. The calendar is the proleptic Gregorian calendar:
the rules of today apply also before 1582. The year 0 is the year before the year 1.
Leap seconds are not counted: each day has 86,400 seconds.

**Available types:**
- `DateTime` - An instant in UTC
- `Weekday` - A day of the week, `Monday` to `Sunday`
- `DateError` - The error of `DateTime.from_civil` and `DateTime.parse_rfc3339`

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
- **The year can be outside the range of `from_civil`.** The year of
  `DateTime.from_unix(9_223_372_036_854_775_807)` is 292277026596. `year()` gives it, and
  `to_rfc3339` writes all its digits.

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
| `DateTime.parse_rfc3339(string text) -> Result@(DateTime, DateError)` | The instant of RFC 3339 text, converted to UTC; see [RFC 3339 text](#rfc-3339-text) |

### Methods

| Method | Result |
|---|---|
| `unix() -> i64` | The whole seconds since 1970-01-01 00:00:00 UTC |
| `nanosecond() -> i32` | The nanoseconds of the second, from 0 to 999,999,999 |
| `year() -> i64` | The year |
| `month() -> i32` | The month, from 1 to 12 |
| `day() -> i32` | The day of the month, from 1 to 31 |
| `civil_date() -> (i64, i32, i32)` | The year, the month and the day in one call; the same answers as `year()`, `month()` and `day()` |
| `hour() -> i32` | The hour, from 0 to 23 |
| `minute() -> i32` | The minute, from 0 to 59 |
| `second() -> i32` | The second, from 0 to 59 |
| `weekday() -> Weekday` | The day of the week |
| `plus(Duration d) -> DateTime` | The instant moved forward by `d`, saturated |
| `minus(Duration d) -> DateTime` | The instant moved back by `d`, saturated |
| `since(DateTime earlier) -> Duration` | The time from `earlier` to the instant, saturated; it is negative when `earlier` comes after the instant |
| `to_rfc3339() -> string` | The RFC 3339 text of the instant, in UTC with `Z`; see [RFC 3339 text](#rfc-3339-text) |

`DateTime` implements `Display`: `"{t}"` gives the same text as `t.to_rfc3339()`.

## RFC 3339 text

**The format.** `to_rfc3339` writes `YYYY-MM-DDTHH:MM:SSZ`. When the nanoseconds are not 0,
a `.` and the fraction come before the `Z`, with no trailing zeros: `1970-01-01T00:00:01.5Z`.
The text is always in UTC and always ends with `Z`. The year has at least 4 digits, with
zeros on the left. A year above 9999 has all its digits (`10000-01-01T00:00:00Z`), and a
year below 0 has a `-` and at least 4 digits (`-0001-12-31T23:59:59Z`). `parse_rfc3339`
does not read the text of such a year.

**The parse.** `DateTime.parse_rfc3339` reads exactly this form, with nothing before it and
nothing after it:

- `YYYY-MM-DD`: a year of 4 digits, a month of 2 digits and a day of 2 digits;
- `T` or `t`;
- `HH:MM:SS`: 2 digits each;
- optional: a `.` and 1 to 9 digits of fraction;
- `Z`, `z`, `+HH:MM` or `-HH:MM`.

The offset is the difference between the local time of the text and UTC: `+01:00` is one
hour ahead of UTC, so `2026-01-01T00:30:00+01:00` is `2025-12-31T23:30:00Z`. `-00:00` is
accepted and is the same as `Z`. The parse gives:

- `DateError.Syntax(at)` when the text does not have the form. `at` is the byte offset of
  the first byte that does not fit, or the length of the text when the text ends too early.
- `DateError.OutOfRange` when a part is out of its range. The rules of `from_civil` apply
  (a second of 60 is not valid), an offset hour is from 0 to 23, and an offset minute is
  from 0 to 59.

```sushi
use <time/date>

fn main() i32:
    println("{DateTime.from_unix_nanos(-1)}")
    match DateTime.parse_rfc3339("2026-06-30T22:00:00-05:30"):
        Result.Ok(t) -> println(t.to_rfc3339())
        Result.Err(e) -> println("{e}")
    match DateTime.parse_rfc3339("2026-1-01T00:00:00Z"):
        Result.Ok(t) -> println("{t}")
        Result.Err(e) -> println("{e}")
    match DateTime.parse_rfc3339("2026-12-31T23:59:60Z"):
        Result.Ok(t) -> println("{t}")
        Result.Err(e) -> println("{e}")
    return 0
```

This prints `1969-12-31T23:59:59.999999999Z`, `2026-07-01T03:30:00Z`,
`DateError.Syntax(6)` and `DateError.OutOfRange`.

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
| `Syntax(i64)` | `parse_rfc3339` only: the text does not have the RFC 3339 form. The payload is the byte offset of the first byte that does not fit, or the length of the text when the text ends too early |
| `OutOfRange` | A part of the date or of the time is out of its range |

`DateTime.from_civil` gives `OutOfRange` only. `DateTime.parse_rfc3339` gives `Syntax`
first, when the form is wrong, and `OutOfRange` when the form is correct but a part is out
of its range.

## Implementation

The module is Sushi source, `sushi_stdlib/src_sushi/time/date.sushi`. It uses no C
function: `DateTime.now()` reads `now_ns()` of `<time>`. The conversion between a day
number and a civil date is the algorithm of Howard Hinnant (`days_from_civil` and
`civil_from_days`), with a division that rounds down.

## See Also

- [Time Module](time.md) - `Duration`, `Instant` and the clocks
