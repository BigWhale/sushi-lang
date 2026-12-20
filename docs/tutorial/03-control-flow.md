# 3. Control Flow

So far our programs have run straight from top to bottom. Real programs need to *decide*
and *repeat*. If you've written `if`/`else` and loops in Python or Java, everything here
will feel familiar — the main surprises are small syntactic ones, like the parentheses
around conditions and the colon-and-indent block style.

## Making decisions with `if`

An `if` tests a boolean condition. The condition goes in parentheses, the line ends in a
colon, and the body is indented. You can chain alternatives with `elif` (one word, like
Python) and finish with an `else`:

```sushi
--8<-- "docs/tutorial/examples/03-control-flow/conditionals.sushi"
```

Output:

```
That is the answer.
You are a hoopy frood.
```

The condition must be a `bool`. A `bool` variable like `has_towel` can stand on its own —
you don't need to write `if (has_towel == true)`. Comparisons (`==`, `!=`, `<`, `<=`, `>`,
`>=`) and the logical operators `and`, `or`, `xor` and `not` all produce booleans you can
test. Each logical operator also has a symbol spelling: `&&`, `||`, `^^` and `!`. Every
operand of a logical operator must be a `bool` too.

!!! note "Conditions are strict booleans"
    Unlike Python or C, Sushi won't treat `0`, an empty string, or any non-boolean as a
    truth value. `if (count)` is an error; write `if (count > 0)`.

## Repeating with `while`

A `while` loop runs its body over and over as long as its condition stays true. Remember
that rebinding a variable uses `:=`, which is how we make the loop eventually stop:

```sushi
--8<-- "docs/tutorial/examples/03-control-flow/while-loop.sushi"
```

Output:

```
Hyperspace countdown:
T-minus 5
T-minus 4
T-minus 3
T-minus 2
T-minus 1
Jump!
```

## Iterating with `foreach` and ranges

When you want to walk over a sequence of values, reach for `foreach`. The cleanest source
of values is a **range**. Ranges come in two flavours:

- `start..end` is **exclusive** — it stops just before `end` (so `0..5` yields `0,1,2,3,4`).
- `start..=end` is **inclusive** — it includes `end` (so `1..=3` yields `1,2,3`).

A range always counts **up**. If `start` is not below `end`, the range is empty. To count
down, put `.rev()` on the range: `(1..=3).rev()` yields `3,2,1`, the same values, last
first. The two bounds
of a range are `i32` values. A bound of a different type, such as a `u8` variable, is an
error ([`CE2121`](../error-catalog.md#ce2121)); convert it with `as i32`. You can also
`foreach` over an array by calling `.iter()` on it:

```sushi
--8<-- "docs/tutorial/examples/03-control-flow/ranges.sushi"
```

Output:

```
Exclusive 0..5:
  0
  1
  2
  3
  4
Inclusive 1..=3:
  1
  2
  3
Descending (1..=3).rev():
  3
  2
  1
Over an array:
  Arthur
  Ford
  Trillian
```

A range needs no array: it counts from `start` to `end`. (`from([...])` builds a dynamic
array; arrays get their own [chapter](07-arrays.md) later.)

## Making your own type walkable

`.iter()` is how you walk an array, but `foreach` is not limited to containers. **Any type
that carries a `next()` answering `Maybe@(T)` is walkable**: the loop calls it until it
answers `Maybe.None`, and that is the whole protocol. There is no interface to implement
and no perk to name — the type gains one method and the loop accepts it.

```sushi
--8<-- "docs/tutorial/examples/03-control-flow/countdown.sushi"
```

Output:

```
  3
  2
  1
Liftoff!
```

The receiver is `poke self` because `next()` has to MOVE the cursor; a `next()` that
changes nothing is an infinite loop.

**When reading the next item can fail**, the failure goes IN the item: `next()` answers
`Maybe@(Result@(T, E))`, where the outer `Maybe` says whether there is more and the inner
`Result` says whether reading it worked. Reading a file line by line is the everyday case:

```sushi
use <io/fs>
use <io/buf>

fn show(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)
    foreach(line?? in r.lines()):
        println(line)
    return Result.Ok(~)

fn main() i32:
    match show("/etc/hosts"):
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

The `nom` in `BufReader.new(nom f, 8192)` gives the file `f` to the reader: after this
line, the reader owns the file and `f` is not usable. [Chapter 4](04-functions.md#parameter-modes)
explains `nom` and the other parameter modes.

The `??` on the binder is the short form: it unwraps each item and leaves the function on
the first failure, exactly as `??` does anywhere else. Leave the marker off and the body
gets the `Result` itself, which is what lets a loop report one bad line and keep going.
[Buffered I/O](../stdlib/io/buf.md) has the whole reading surface.

## `break` and `continue`

Inside any loop, `break` exits the loop immediately, and `continue` skips to the next
iteration without running the rest of the body. They work the same as in Python, Java, and
C:

```sushi
--8<-- "docs/tutorial/examples/03-control-flow/break-continue.sushi"
```

Output:

```
Numbers 1..10, skipping 5, stopping at 8:
  1
  2
  3
  4
  6
  7
```

`5` is missing because `continue` skipped its `println`, and the loop halts before `8`
because `break` fired. Using one of these outside a loop is a compile error ([`CE1003`](../error-catalog.md#ce1003)).

A statement after a `break` or a `continue` in the same block can never run, so the
compiler refuses it with [`CE0140`](../error-catalog.md#ce0140) ("unreachable statement"). The same rule applies after a
`return`, and after an `if` with an `else` whose every branch ends in one of the three.

## What you learned

- `if` / `elif` / `else` choose between branches; conditions go in parentheses and must be
  real `bool` values.
- `while (condition):` repeats while the condition holds; rebind with `:=` to make
  progress.
- `foreach(x in source):` iterates; ranges give you `start..end` (exclusive), `start..=end`
  (inclusive), and they always count up; `(start..end).rev()` counts down. A range bound
  is an `i32`.
- `.iter()` lets `foreach` walk an array. Any other type becomes walkable by carrying a
  `next()` that answers `Maybe@(T)` — the loop calls it until it answers `Maybe.None`.
- A fallible iterator puts the failure in its item (`Maybe@(Result@(T, E))`), and `??` on
  the binder is the short form for leaving on the first one.
- `break` leaves a loop early; `continue` jumps to the next iteration. A statement after
  either one in the same block is an error ([`CE0140`](../error-catalog.md#ce0140)).

We've been calling `println` and `from` without thinking about it. Time to write our own
functions. On to [Functions](04-functions.md).
