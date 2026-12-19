"""Runtime errors (RExxxx) -- trapped at run time, not compile time."""
from __future__ import annotations

import re

from sushi_lang.internals.errors.registry import (
    Category,
    ErrorMessage,
    Severity,
    _add,
)

_CONVERSION = re.compile(r"%(?:%|[-+ #0-9.*]*(?:hh|h|ll|l|z|j|t)?[a-zA-Z])")


def printf_conversions(text: str) -> tuple[str, ...]:
    """The printf conversions of a runtime text, in order. A SLIR `Trap` gives one operand to
    each (docs/design/ir.md 8.8). `%%` prints a percent sign and takes no operand."""
    return tuple(hit for hit in _CONVERSION.findall(text) if hit != "%%")


# Array bounds errors. The text is the printf format: two %lld, matching the
# (index, size) pair the bounds check passes, each an i64.
_add(ErrorMessage("RE2020", Severity.ERROR,
    "array index %lld out of bounds for array of size %lld",
    Category.RUNTIME, "Array access with index outside valid range [0, size). The index may be of any integer type, and the check compares it and the size as 64-bit values read unsigned, so a negative index and an index that a u32 cannot hold both fail (docs/adr/0001-index-width-i64.md)."))

# A slice range outside the array. The text is the printf format: the start (%lld), the
# operator as written (%.*s, `..` or `..=`), the end as written (%lld) and the length (%lld).
_add(ErrorMessage("RE2028", Severity.ERROR,
    "slice %lld%.*s%lld is out of bounds for a length of %lld",
    Category.RUNTIME, "A slice `data[a..b]` views the elements a to b-1 of an array, and "
    "`data[a..=b]` the elements a to b (#1226, docs/design/slices.md). On a string, the "
    "bounds and the length are CHARACTER counts, not byte counts. The range must hold "
    "`0 <= a <= b <= len()`, and a range outside that stops the program, as an index out of "
    "range does (RE2020). This is not the clamp rule of `.s()` and `.ss()`, which are the "
    "copies. The text gives the bounds as written, so `data[1..=3]` on an array of size 3 "
    "prints `1..=3`, and `data[0..=-1]` prints `0..=-1` (#1427). An inclusive end below 0 or "
    "at the i64 maximum has no exclusive end, so it stops the program before the add of one. "
    "The open slice `data[a..]` gives the length as its end. `a == b` is an empty view and is "
    "legal. Readable bounds that go "
    "down are the compile error CE2125; computed bounds that go down are this error, and "
    "not an empty view. The `dont_panic` marker does not remove this check (S7): a bad "
    "slice is a descriptor with a wrong length that leaves the marked body, and every "
    "callee checks against that length. The check runs once, when the slice is made. Until "
    "#1390 the text said `for an array of size`, which was wrong for a string and a "
    "`List@(T)`."))

# A count that a length cannot hold. The text is the printf format: one %lld, the count as
# an i64.
_add(ErrorMessage("RE2033", Severity.ERROR,
    "count %lld is too large for a length",
    Category.RUNTIME, "A count position takes any integer type (docs/adr/0001-index-width-i64.md). "
    "The length of a `T[]` and a `List@(T)` is an i64, so the count of a repeat run `[x; n]`, "
    "`T[].resize`, `List.with_capacity` and `List.reserve` stops the program only when no i64 "
    "length holds it: a u64 count above the i64 maximum, which widens to the i64 maximum and "
    "prints as that value. A count that an i64 holds but the memory does not is RE2021, when "
    "the allocator answers NULL. The count of `string.repeat` and the width of `pad_left` and "
    "`pad_right` are i64 too: they stop with RE2033 only at the i64 maximum (a u64 count that "
    "no i64 holds), and a byte size that no u64 holds is RE2021. An index or a bound of a "
    "string function is an i64 and never stops the program for its width. A negative count of a signed "
    "type is not this error: it counts as zero (#478). "
    "An index or a clamped bound out of range is not this error either: the bounds check or "
    "the clamp answers it."))

# Memory allocation errors
_add(ErrorMessage("RE2021", Severity.ERROR,
    "memory allocation failed",
    Category.RUNTIME, "malloc or realloc answered NULL, and only that. A byte size that no "
    "u64 holds becomes the u64 maximum, so the allocator answers NULL for it too. A length "
    "limit is never this error: the length of a `T[]` and a `List@(T)` is an i64 "
    "(docs/adr/0001-index-width-i64.md)."))

# HashMap probe exhaustion
_add(ErrorMessage("RE2022", Severity.ERROR,
    "insert into an unusable HashMap: no free bucket",
    Category.RUNTIME, "HashMap.insert() probed every bucket without finding a slot. A live map "
    "always resizes below a 0.75 load factor, so this means the map has no buckets at all -- it "
    "was destroyed. Using a destroyed map is CE2406, which now also catches a destroy through a "
    "`poke` parameter (#168). This trap remains as defense-in-depth for the destroy-effect "
    "summary's deliberate under-approximation: a generic callee, an extension method destroying "
    "its implicit `self`, a library callee, or an argument that is not a bare name."))

# Pattern match exhaustion
_add(ErrorMessage("RE2023", Severity.ERROR,
    "no match arm matched the value (expected %.*s)",
    Category.RUNTIME, "A match tested its last candidate arm, and the value did not match "
    "it. The text names that arm as it is written: the trap gives its source text as a "
    "string operand (docs/design/ir.md 8.8). Exhaustiveness checking makes this unreachable: one "
    "checker reads every match, nested patterns and tuple patterns included (ruling 17 of "
    "the tuple design), and a match that does not cover a value is the compile error "
    "CE2040. The check stays in the program as a backstop. Before ruling 17 the checker "
    "compared only the outer variant names, so a nested match such as "
    "`Maybe.Some(Color.Red) -> ...` with `Maybe.None -> ...` compiled and stopped here."))

# RE2024 ("array element count %d is negative") was RETIRED before it ever shipped. It
# trapped a negative count reaching a fill or a copy, because the counted walk compares with
# an unsigned predicate and -1 would read as four billion. Both writers now CLAMP instead --
# `clamp_range` for a copy and `_clamp_count` for a repeated element -- which removes the
# hazard by construction rather than by a guard that has to fire, and matches `string.s` and
# `string.ss`, which have always clamped. A count of zero was already data rather than an
# error, so a negative one reaching the same answer needed no rule of its own.

# A false assert. The text is the printf format: two %.*s, the position and the message.
_add(ErrorMessage("RE2026", Severity.ERROR,
    "assertion failed at %.*s%.*s",
    Category.RUNTIME, "An `assert(cond)` or `assert(cond, message)` found its condition false. "
    "The text gives the file, the line and the column of the `assert`, with the file named as "
    "a compile-time diagnostic names it; a message, when there is one, follows after `: `. An "
    "assert states an invariant, so a failure is a defect and not data: the program stops "
    "with exit code 1, and no error channel catches it. A failure that a caller can handle "
    "belongs in the channel, `| E` (docs/design/assert.md)."))

# An expect on an Err or a None. The text is the printf format: two %.*s, the position of
# the call and the message.
_add(ErrorMessage("RE2029", Severity.ERROR,
    "expect failed at %.*s: %.*s",
    Category.RUNTIME, "`.expect(message)` found an `Err` in a `Result`, or `None` in a `Maybe`. "
    "The text gives the file, the line and the column of the call, with the file named as a "
    "compile-time diagnostic names it, and then the message. The message is evaluated only "
    "when the call fails. The program stops with exit code 1, and no error channel catches "
    "it. Use `??`, `.realise(default)` or `match` when a caller can handle the failure "
    "(docs/design/ir.md 8.8)."))

# An integer division or remainder by zero (#1295)
_add(ErrorMessage("RE2030", Severity.ERROR,
    "integer division by zero",
    Category.RUNTIME, "`a / b` or `a % b` on an integer type found `b` equal to 0 at run "
    "time. A division by zero has no answer, so the program stops with exit code 1 in every "
    "overflow mode (docs/adr/0004-overflow-wrap-default.md). A divisor of 0 that the compiler can "
    "read is the compile error CE0112, in a constant and in a body. A divisor that is a "
    "constant other than 0 gets no check. A float division by zero is not this error: it "
    "gives an infinity or a NaN."))

# A signed MIN / -1 or MIN % -1 (#1295)
_add(ErrorMessage("RE2031", Severity.ERROR,
    "integer division overflow: the smallest value of a signed type divided by -1",
    Category.RUNTIME, "`a / b` or `a % b` on a signed integer type found `a` equal to the "
    "smallest value of the type and `b` equal to -1 at run time. The quotient is one more "
    "than the largest value, so the type cannot hold it, and the machine instruction of "
    "`%` divides first. The program stops with exit code 1. This is a code of its own, and "
    "not RE2030, because the divisor is not 0. It is the division case of the integer "
    "overflow rule (docs/adr/0004-overflow-wrap-default.md): `--overflow=trap` keeps this "
    "stop, and the default mode `wrap` gives the smallest value for `/` and 0 for `%`."))

# An integer + - * or unary minus whose result leaves its type, in trap mode (#1299)
_add(ErrorMessage("RE2032", Severity.ERROR,
    "integer overflow: '{op}' on {type}",
    Category.RUNTIME, "`a + b`, `a - b`, `a * b` or `-a` on an integer type gave a result "
    "that the type cannot hold, at run time, in a program built with `--overflow=trap`. "
    "The program stops with exit code 1 (docs/adr/0004-overflow-wrap-default.md). The text "
    "names the operator and the type at compile time. `.add_up()` on an integer array is a "
    "`+` for this rule. The default mode `wrap` loses the bits that leave the type and "
    "does not stop. A checked twin (`a.checked_add(b)`) answers `Maybe` in both modes. The checked operators are the CE2077 set; for `/` and `%` the overflow "
    "is RE2031. The arithmetic that the compiler makes (the count of a range, a loop "
    "counter) gets no check. `~`, `&`, `|`, `^` and `as` are width-defined, and a wider "
    "type or a cast is the escape."))

# A shift count at or above the width, or negative, in trap mode (#1304)
_add(ErrorMessage("RE2034", Severity.ERROR,
    "shift count %lld is out of range: '{op}' on {type}",
    Category.RUNTIME, "`a << n` or `a >> n` on an integer type found a count `n` that is "
    "equal to or larger than the width of the type, or a negative count of a signed count "
    "type, at run time, in a program built with `--overflow=trap`. The program stops with "
    "exit code 1 (docs/adr/0004-overflow-wrap-default.md). The text names the count as written, the "
    "operator and the type of the shifted value; the count of a type of width W runs from 0 "
    "to W - 1. A u64 count above the i64 maximum prints as the i64 maximum. The default mode `wrap` "
    "masks the count to the width (`a << (n & (W - 1))`) and does not stop. A count that the compiler can read is the compile error CE2512. To shift every "
    "bit out of the type, cast the value to a wider type first."))

# A set_len count that is negative or above the capacity (#1357)
_add(ErrorMessage("RE2035", Severity.ERROR,
    "set_len count %lld is out of range for a capacity of %lld",
    Category.RUNTIME, "`buf.set_len(n)` found a count `n` that is negative or above the "
    "capacity of the `u8[]`. The range is 0 to the capacity. The program stops with exit "
    "code 1. A negative count is usually the error answer of a C call that nothing checked: "
    "check the answer before `set_len`. A C function such as `snprintf` can answer more "
    "than the capacity, and then the wrapper writes `buf.set_len(n.min(buf.capacity()))`. A "
    "u64 count above the i64 maximum prints as the i64 maximum."))

# A foreign return declared non-null (#1085)
_add(ErrorMessage("RE2025", Severity.ERROR,
    "a foreign call returned a null pointer where its declaration says non-null",
    Category.RUNTIME, "An `unsafe external` function declared to return a plain `string` or "
    "`ptr` answered NULL. Null is never a Sushi value, so a plain pointer type asserts that C "
    "cannot answer one, and the call stops the program instead of passing the null on to "
    "`strlen` or to the next C call. Declare the return `Maybe@(string)` or `Maybe@(ptr)` when "
    "C can answer NULL: the call then answers `Maybe.None` (docs/ffi.md, \"Null at the "
    "boundary\")."))

# The clone of an iterator over a value that holds a resource (#1259)
_add(ErrorMessage("RE2027", Severity.ERROR,
    "an iterator that walks a value holding a resource cannot be cloned",
    Category.RUNTIME, "`it.clone()` copies the cursor of an iterator, and for an iterator made "
    "with `Iterator.new(nom x)` the cursor is the value `x` itself. A value that holds a "
    "resource (a type that implements `Drop`, or one that holds such a type) has no deep copy "
    "(CE2431), so its iterator has none either. The type of the iterator does not show what "
    "it walks, so the compiler cannot refuse the clone, and the program stops at it instead. "
    "Make a second iterator over a second value, or walk the one iterator through `poke`."))
