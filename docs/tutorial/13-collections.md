# 13. Collections

Python gives you `list` and `dict`; Java gives you `ArrayList` and `HashMap`. Sushi gives you
`List@(T)` and `HashMap@(K, V)` — the same two everyday workhorses, with one important
difference you already met in the [previous chapter](12-memory-management.md): they manage
their own memory. You never free them by hand; RAII does it at scope exit. And because they're
**generic**, the element types are checked at compile time, so a `List@(i32)` can never
accidentally hold a string.

This chapter covers both, end to end.

## List@(T): the growable array

`List@(T)` is an ordered, dynamically-sized sequence. It starts empty, grows as you push onto
it, and is built into the language — **no import required**.

```sushi
--8<-- "docs/tutorial/examples/13-collections/list-basics.sushi"
```

Output:

```
Crew size: 3
Captain: Arthur Dent
  - Arthur Dent
  - Ford Prefect
  - Zaphod Beeblebrox
Beamed out: Zaphod Beeblebrox
Remaining: 2
```

The core methods at a glance:

- `List.new()` — create an empty list.
- `.push(value)` — append an element (the list resizes itself as needed).
- `.len()` — how many elements it holds.
- `.get(index)` — **safe** indexed access, returning `Maybe@(T)`.
- `.pop()` — remove and return the last element as `Maybe@(T)`.
- `.iter()` — produce an iterator for a `foreach` loop.

The thing to internalise is that **`.get()` and `.pop()` return `Maybe@(T)`, not `T`**. There's
no way to read past the end of a Sushi list and get garbage or a crash: an out-of-bounds
`.get()` simply hands you `Maybe.None()`, and you `match` on it. (We met `Maybe@(T)` back in
[error handling](06-error-handling.md); this is the same idea applied to indexing.)

### Inserting and removing in the middle

Appending isn't the only option. `.insert(index, value)` places an element at a position,
shifting the rest right, and `.remove(index)` takes one out, shifting the rest left and
returning it as `Maybe@(T)`.

```sushi
--8<-- "docs/tutorial/examples/13-collections/list-insert-remove.sushi"
```

Output:

```
After insert: 10 15 20 30
Removed: 20
After remove: 10 15 30
Length after free: 0
```

That last line shows `.free()`. You don't normally need it — RAII frees the list at scope
exit either way — but it lets you reclaim the buffer *early* if you're done with a large list
long before its scope ends. After `.free()` the list is empty but still perfectly usable.

!!! note "`insert`/`remove` cost"
    `.push()` and `.pop()` are O(1) (amortised), but `.insert()` and `.remove()` are O(n)
    because every later element has to shift over. For a stack-like workload, prefer pushing
    and popping the end; for frequent middle-insertions, reconsider whether a list is the
    right shape.

## HashMap@(K, V): key-value lookups

When you want to look things up *by name* rather than by position, you want a `HashMap@(K, V)`.
It maps keys to values with O(1)-average lookups. Unlike `List`, it lives in the standard
library, so it needs an import:

```sushi
use <collections/hashmap>
```

If you import it with a name, `use <collections/hashmap> as hm`, the type is behind that
name: write `hm.HashMap@(string, i32)` and `hm.HashMap.new()`. The bare `HashMap` is then
unknown ([`CE2001`](../error-catalog.md#ce2001)).

```sushi
--8<-- "docs/tutorial/examples/13-collections/hashmap-basics.sushi"
```

Output:

```
Entries: 3
Arthur is 42
No Marvin here
Arthur is now 43
Entries after free: 0
```

The essentials:

- `HashMap.new()` — create an empty map.
- `.insert(key, value)` — add a pair, or **replace** the value if the key already exists.
- `.get(key)` — look up a value, returning `Maybe@(V)` (so a missing key is `Maybe.None()`).
- `.contains_key(key)` — test for a key without pulling the value out.
- `.len()` — number of entries.
- `.free()` — reclaim memory early (the map stays usable, just like a list).

The same safety theme runs through it: `.get()` hands back a `Maybe@(V)`, so "key not found"
is a value you handle, not an exception that explodes or a sentinel you might forget to check.

### Changing a value in the map

You do not have to take a value out with `.remove()` and put it back with `.insert()`. Two forms
change it where it is, with one lookup and no copy:

```sushi
use <collections/hashmap>

fn main() i32:
    let HashMap@(string, i32) visits = HashMap.new()

    # A missing key gets a default: bind the value in the map with `let poke`.
    foreach(name in from(["Arthur", "Ford", "Arthur"]).iter()):
        let poke i32 n = visits.get_or_insert(name.clone(), 0)
        n := n + 1

    # A missing key is a case of its own: bind the payload of `.get()` with `poke`.
    match visits.get("Ford"):
        Maybe.Some(poke n) -> n := n + 41
        Maybe.None -> println("Ford was never here")

    println("{visits.get("Arthur").realise(0)} {visits.get("Ford").realise(0)}")   # 2 42
    return 0
```

The `poke` binding also works for `.get()`, `.first()` and `.last()` of a `List` and of an
array. While it lives, you cannot change the container ([`CE2412`](../error-catalog.md#ce2412)).

A key must support equality. A `List` or a `HashMap` cannot be a key ([`CE2055`](../error-catalog.md#ce2055)). The
primitives, `string`, and a struct or enum of those can.

### Iterating over a map

A `HashMap` gives you three iterators:

- `.keys()` — each key.
- `.values()` — each value.
- `.entries()` — each `Entry`, a small struct exposing both `.key` and `.value`.

```sushi
--8<-- "docs/tutorial/examples/13-collections/hashmap-iter.sushi"
```

Output:

```
Number of names: 3
Total name length: 18
Sum of scores: 277
Entries seen: 3
Total via entries: 277
```

Notice the example accumulates totals (counts and sums) rather than printing each entry as it
comes. That's deliberate: **a hash map has no defined iteration order**, so relying on the
order things come out would be a bug. Aggregate, or sort afterwards, if you need determinism.
(`.len()` on the string keys needs no import: a method of a built-in type is available in
every unit.)

The receiver of `.keys()`, `.values()` and `.entries()` can be any expression that gives a
map: a variable (`scores.entries()`), a field (`h.m.values()`) or the result of a call.

## What you learned

- **`List@(T)`** is the built-in growable array: `.new()`, `.push()`, `.pop()`, `.len()`,
  `.get()` (returns `Maybe@(T)`), `.insert()`, `.remove()`, iterate via `.iter()`, and free
  early with `.free()`.
- **`HashMap@(K, V)`** needs `use <collections/hashmap>` and maps keys to values: `.new()`,
  `.insert()` (replaces on duplicate key), `.get()` (returns `Maybe@(V)`), `.contains_key()`,
  `.len()`, `.free()`.
- To change a value in place, match `.get(key)` with `Maybe.Some(poke v)`, or bind
  `let poke V v = m.get_or_insert(key, default)`.
- Iterate a map with `.keys()`, `.values()`, or `.entries()` (whose `Entry` has `.key` and
  `.value`). Never assume an order.
- Both collections are **generic** (type-checked at compile time) and **RAII-managed** (freed
  automatically at scope exit), and both lean on `Maybe@(T)` to make missing elements safe.

Next up: reaching beyond your own code — the standard library, foreign functions, and shared
libraries. On to [Standard Library, FFI & Libraries](14-stdlib-ffi-libraries.md).
