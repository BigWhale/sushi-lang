# Random Module

[← Back to Standard Library](../../standard-library.md)

The module `<random>` gives basic pseudo-random numbers for non-cryptographic use cases.
The module `<random/secure>` gives random bytes that are safe for cryptography.

## Import

```sushi
use <random>
```

Each function of `<random>` returns a bare value, not a `Result`. The signature lines below
give the parameter and return types; they are not Sushi declarations (a declared `fn` returns a
`Result`).

For random bytes that are safe for cryptography, see
[Secure random](#secure-random) below.

## Functions

### rand()

Returns a random unsigned 64-bit integer.

**Signature:**
```text
rand() u64
```

**Returns:** A random value in the range [0, 2^64-1]. All 64 bits are random: the value
comes from three `random()` calls, each with 31 bits.

**Example:**
```sushi
use <random>

fn main() i32:
    let u64 value = rand()
    println("Random u64: {value}")
    return 0
```

### rand_range()

Returns a random integer in the range [min, max).

**Signature:**
```text
rand_range(i32 min, i32 max) i32
```

**Parameters:**
- `min` - Inclusive lower bound
- `max` - Exclusive upper bound

**Returns:** Random value where `min <= result < max`. Each value in the range has the same
probability: the function uses rejection sampling, so it has no modulo bias.

**Stops:** When `min >= max`, the range is empty. The program stops with `RE2026` (an
`assert` in the module), and the message is `rand_range needs min < max`.

**Example:**
```sushi
use <random>

fn main() i32:
    # Simulate rolling a die (1-6)
    let i32 die = rand_range(1, 7)
    println("Die roll: {die}")

    # Random index for array of size 10
    let i32 index = rand_range(0, 10)

    return 0
```

### rand_f64()

Returns a random floating-point value.

**Signature:**
```text
rand_f64() f64
```

**Returns:** A value where `0.0 <= result < 1.0`. The value has 53 random bits: the high
53 bits of `rand()`, divided by 2^53.

**Example:**
```sushi
use <random>

fn main() i32:
    let f64 sample = rand_f64()
    println("Sample: {sample}")

    return 0
```

### srand()

Seeds the random number generator for reproducible sequences.

**Signature:**
```text
srand(u64 seed) ~
```

**Parameters:**
- `seed` - Seed value (same seed produces same sequence). Only the low 32 bits of the
  seed are used, so two seeds that differ only in the high 32 bits give the same sequence.

**Returns:** Blank type (`~`)

**Example:**
```sushi
use <random>

fn main() i32:
    # Seed for reproducibility
    srand(42)

    # These will be the same every run with seed 42
    let i32 a = rand_range(1, 100)
    let i32 b = rand_range(1, 100)
    let i32 c = rand_range(1, 100)

    println("Sequence: {a}, {b}, {c}")

    return 0
```

## Implementation Notes

The module is Sushi source (`sushi_lang/sushi_stdlib/src_sushi/random.sushi`). It calls
`random()` and `srandom()` of the C library through an `unsafe external` block.

**Algorithm:**
- Uses POSIX `random()` and `srandom()` from libc. The algorithm is the one that the C
  library of the platform uses (on macOS and glibc, an additive feedback generator)
- State size: 128 bytes (on most platforms)

**Quality:**
- Adequate for games, simulations, and testing
- NOT cryptographically secure
- NOT suitable for security-sensitive applications (use crypto library instead)

**Thread Safety:**
- NOT thread-safe (uses global state)
- Different threads share the same generator
- For multi-threaded use, external synchronization required

**Precision:**
- `rand()` gives 64 random bits (three `random()` calls, each with 31 bits)
- `rand_f64()` gives values in `[0.0, 1.0)`, with 53 random bits
- `rand_range()` gives each value of `[min, max)` with the same probability

**Portability:**
- POSIX-compliant systems only (Unix, Linux, macOS, BSD)
- Not available on Windows (requires POSIX compatibility layer)

## Common Patterns

### Random Boolean

```sushi
use <random>

fn coin_flip() bool:
    return rand_range(0, 2) == 1

fn main() i32:
    if (coin_flip()):
        println("Heads")
    else:
        println("Tails")
    return 0
```

### Random Element from Array

```sushi
use <random>

fn main() i32:
    let string[] choices = from(["Rock", "Paper", "Scissors"])
    let i32 index = rand_range(0, choices.len() as i32)
    let string choice = choices[index]
    println("Choice: {choice}")
    return 0
```

### Reproducible Random Sequences

```sushi
use <random>

fn generate_level(u64 level_seed) i32[] | StdError:
    # Same seed always generates same level
    srand(level_seed)

    let i32[] terrain = from([])
    foreach(i in 0..100):
        terrain.push(rand_range(0, 10))

    return Result.Ok(terrain)

fn main() i32:
    # Level 1 will always have the same terrain
    match generate_level(1):
        Result.Ok(level1) -> println("{level1.len()} tiles")
        Result.Err(_) -> println("no level")
    return 0
```

## Seedable generator

`Rng` is a generator with its own state. It is in `<random>`. The algorithm is xoshiro256**
of Blackman and Vigna. `Rng.from_seed` fills the four state words with SplitMix64, the
method of the authors. Two `Rng` values do not share state, and `rand` and `srand` do not
change an `Rng`. `Rng` is not safe for cryptography.

A seed gives the same sequence on every platform and in every version of the compiler. A
change of the algorithm is a breaking change.

### Rng.from_seed(u64 seed) -> Rng

Makes a generator. Every seed is valid, 0 too. For a seed from the operating system, use
`<random/secure>`: `Rng.from_seed(secure_u64()??)`.

### next_u64(poke self) -> u64

Gives the next value, with 64 random bits.

### next_f64(poke self) -> f64

Gives a value in [0, 1). The value has 53 random bits.

### range(poke self, i64 min, i64 max) -> i64

Gives a value in [min, max). Each value has the same probability. The range can be as wide
as the full `i64` range, and the function never overflows. `min >= max` stops the program
with RE2026, as `rand_range` does.

### fill(poke self, poke u8[] buf) -> ~

Fills the buffer. Each `u64` of `next_u64()` gives 8 bytes, the low byte first
(little-endian). The last `u64` can be cut.

```sushi
use <random>

fn main() i32:
    let Rng r = Rng.from_seed(0)
    println(r.next_u64())
    let i64 die = r.range(1, 7)
    println("{die >= 1 and die < 7}")
    return 0
```

This prints `11091344671253066420` and `true`.

## Secure random

### Import

```sushi
use <random/secure>
```

`<random/secure>` is a Sushi-source module. It calls `getentropy()` of the C library, which
reads the random generator of the operating system. The bytes are safe for cryptography.
`getentropy()` gives at most 256 bytes for each call, so the module asks in chunks. A request
of 256 bytes or less takes one call, with no copy. Each function can fail, so each gives a
`Result` with `StdError`.

### fill_secure(poke u8[] buf) -> ~ | StdError

Fills the buffer with random bytes. An empty buffer gives `Ok`. `StdError.Error` means that
`getentropy()` failed.

### secure_bytes(i64 n) -> u8[] | StdError

Gives an array of `n` random bytes. `0` gives an empty array. `StdError.Error` means that `n`
is negative, or that `getentropy()` failed.

### secure_u64() -> u64 | StdError

Gives a random `u64` with 64 random bits. `StdError.Error` means that `getentropy()` failed.

### secure_range(i64 min, i64 max) -> i64 | StdError

Gives a random `i64` in the range [min, max), the same range as `Rng.range`. Each value in
the range has the same probability: the function rejects the random values that would give
a bias, and asks the operating system again. The range can be as wide as the full `i64`
range. `StdError.Error` means that `min` is not less than `max` (the range is empty), or that
`getentropy()` failed. An empty range does not stop the program, as it does for `range`.

```sushi
use <random/secure>

fn main() i32:
    match secure_range(1, 7):
        Result.Ok(die) -> println("{die >= 1 and die < 7}")   # true
        Result.Err(_) -> println("no entropy")
    match secure_range(5, 5):
        Result.Ok(_) -> println("value")
        Result.Err(_) -> println("empty range")               # empty range
    return 0
```

The example makes a token of 32 bytes and prints it as hex text.

```sushi
use <random/secure>
use <encoding/hex>

fn main() i32:
    match secure_bytes(32):
        Result.Ok(token) -> println(encode(token))
        Result.Err(_) -> println("no entropy")
    return 0
```

This prints 64 hex digits. The digits are different each time.

## See Also

- [Math Module](math.md) - Mathematical operations
- [Time Module](time.md) - Sleep and clocks
- [Arrays](../collections/arrays.md) - Array operations
