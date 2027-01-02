# Unit-level storage: the `var` declaration

**Status: DECIDED** (#546). A `var` is one storage
per program, in the data segment, with an address.

## The rule

```sushi
public var File stdout = File(fd: STDOUT_FD, owned: false)   # in <io/fs>; another unit may name it
var i32 next_id = 0                                          # this unit only
```

A `var` declaration stands at the top level of a unit, beside a `const`. It has the same
shape -- a marker, a type, a name, an initializer -- and a different kind:

| | `const` | `var` |
|---|---|---|
| storage | `.rodata`, one copy per module that reads it | the data segment, ONE per program |
| address | none: a read copies the value out | yes: a rebind, a `poke`, a field write and a mutating method reach it |
| initializer | a constant expression | a constant expression, plus an EMPTY container |
| lifetime | none | initialized before `main`, never destroyed at exit |
| moved out of | never ([CE2436](../error-catalog.md#ce2436)); a plain value copies out | the same |
| visibility | `public` explicit, private by default | the same |

## What it is for

The console handles are the main case. `stdout`, `stderr` and `stdin` are `public var
File`, because the `Writer` contract takes `poke self` (so that a `BufWriter@(W)` can
implement it), and nothing writes a constant ([CE2400](../error-catalog.md#ce2400)). A `var` gives the console handle
storage the contract can write.

A private `var` is the common case in Go and Zig code, and it is what keeps `public var`
honest:

- **A flag set once, read everywhere in the unit.** `var bool verbose = false`, set from
  `argv` in `main`, read by every printer in the file, with no parameter threaded through
  twenty signatures.
- **A counter or an id generator.** `var i32 next_id = 0` behind `fn fresh_id() i32`.
- **State a module keeps for itself.** A random generator's seed.
- **A cache or a registry**, filled on first use: `var List@(Entry) cache = List.new()`.

## The initializer

The initializer is a constant expression, evaluated by the same evaluator a `const` uses:
a literal, a constant, an operator, `as`, an interpolation, a struct or an enum variant
built from constants.
There is no run-before-`main` initializer (Go's), because that brings initialization ORDER
with it. Two consequences:

- **A `var` cannot name another `var`** in its initializer, and a `const` cannot name a
  `var` at all: the value is read at run time ([CE0108](../error-catalog.md#ce0108) either way).
- **An empty container qualifies**: `List.new()`, `from([])` and `new()` are the literal
  descriptor `{0, 0, null}` and allocate nothing, so the backend emits them as the zero
  value of the type. `HashMap.new()` does not qualify: it mallocs its buckets on the
  spot. `from([1, 2])` does not either: the elements need a buffer. Both are [CE0108](../error-catalog.md#ce0108). One
  predicate, `allocates_nothing` in `semantics/const_eval.py`, is read by the typecheck pass
  and the backend alike, so the two cannot disagree about what qualifies.
- **An enum variant qualifies**: a payload-free variant is a tag over a zero
  payload, so `var Maybe@(HashMap@(K, V)) cache = Maybe.None` is the cache-filled-on-
  first-use shape the ruling names, and the first call rebinds it with
  `cache := Maybe.Some(map)`. The variant is built against the DECLARED type -- the
  interned `Maybe<HashMap<K, V>>`, not the bare `Maybe` -- which is why the declaration
  is resolved before the initializer is read.

## The borrow checker: one storage class beside "local"

A `var` is a `StorageRef` of SHIR, and the borrow pass gives it a `BorrowState`
at its first borrow in a body, keyed by the symbol of its global (`storage_state`,
`passes/borrow/reads.py`), so the rules that already exist apply to it with one addition:

- **Borrowable like a local.** `peek v` and `poke v` take its address; one `poke` at a
  time ([CE2403](../error-catalog.md#ce2403)); a `poke` beside a `peek` is [CE2407](../error-catalog.md#ce2407). `foreach(poke r in v.iter())` points
  into its element storage.
- **Never moved out of** ([CE2436](../error-catalog.md#ce2436)). `f(nom v)`, `let T x = v`, `return v`, `v??` and a `nom self`
  method such as `close()` would hand storage nothing re-initializes to a callee or a
  binding that frees it. The rule is [CE2410](../error-catalog.md#ce2410)'s, the one that fences `main`'s argv view,
  and it applies to an OWNING type only: a plain `var i32` copies out freely. It reads
  the same for a `const`, which has no owner either: a take of a `const string`
  is [CE2436](../error-catalog.md#ce2436) and `.clone()` is the escape, while a `const i32` copies out.
- **A rebind is the one way to change what it holds.** `stdout := f` consumes `f`, drops
  the old value the way a local's rebind does, and stores the new one. A `let`-borrow out
  of a `var` (`let string first = names[0]`) freezes it exactly as it freezes a local:
  a mutation of the `var` while the binding is live is [CE2412](../error-catalog.md#ce2412) at the binding's next use.
- **A call changes each `var` that its body can change** (#1608), through its own calls
  too. A view of such a `var` ends at the call, as at the same write in this body
  ([CE2412](../error-catalog.md#ce2412) at a later use). The next section has the rule.

The scope pass owns "what kind of name is this". It and the typecheck pass ask one gate
for every borrow position: `reject_borrow_of_constant` in `semantics/constant_borrow.py`. A `var` passes every
position a constant fails there -- a `poke`/`peek` of it, a `poke` foreach over it, a
`let poke`/`let peek` bound from it, a `poke self` call on it, a `poke` pattern binding
into it, and the same through an alias -- and it passes the [CE1002](../error-catalog.md#ce1002) gate on a rebind
target. The typecheck pass's [CE2096](../error-catalog.md#ce2096) gate (a write into a constant) asks the record's
`is_var` and lets a `var` through -- behind an alias too, so `geo.count := 3` writes and
`geo.SIZE := 3` is refused.

Every one of those readers asks the SCOPED lookup, never `ConstantTable.by_name`. The
flat view holds one record per NAME over the whole program and is first-wins, so it
cannot tell the `var` of one unit from the `const` of the same name in another unit.

## A call that changes a `var`

<!-- docs-sweep: error CE2412 -->
```sushi
var string G = ""

fn bump() i64:
    G := "zzzz".repeat(8)
    return 4

fn main() i32:
    G := "abcd".repeat(8)
    let string v = G.trim()
    let i64 n = bump()          # changes G, as `G := ...` does here
    println(n)
    println(v)                  # CE2412: `v` reads storage that `bump` freed
    return 0
```

No function owns a `var`, so a callee may rebind a `var` that its caller reads. For a plain
value the caller then reads another value. For a view of a type that owns, the caller would
read freed memory, and a view that is a shallow copy of a struct would read an old value. So the compiler computes, for each function, the set of the `var`s that a
call of it can change.

**What is in the set.** Each write of a `var`: a rebind, a write of a field or of an element,
a method that changes its receiver, a `poke` of it (an argument, a `let poke`, a binder, a
`foreach` item). Each row says whether the write can free or move storage. The set keeps the
field place, so a write of a sibling field is no change of the view: after
`config.count := 3`, a view of `config.name` stays legal. The sets of the called bodies are in
the set too, to a fixed point.

**A write of a part that owns nothing (#1725).** Such a write frees nothing, and its row keeps
each step of its place, an element included. The call is then the same change as the write
itself, in the rules of the check of a view ([ir.md](ir.md), 8.6):

- a view of the struct that holds the part is a shallow copy, so the call is CE2412 when the
  view is read later;
- a write of a whole fixed array (`cells := [7, 7]`) is CE2412 in a walk or under a slice of
  the array, and a write of one element (`cells[1] := 7`) is legal there;
- a built-in method that writes a fixed array in place (`cells.fill(7)`) is a write of its
  elements;
- an argument that goes by address stays legal when the body changes only a plain part of the
  `var` by its name: nothing that the callee reads is freed.

**What a call does.** The change occurs DURING the call, after the call read its arguments:

- a view, a reference, a binder and a walk of the `var` end at the call. A last use before
  the call is legal;
- an argument or a receiver that borrows the `var` (`show(G)`, `write(poke G)`, `G.shown()`),
  or that is a view of it (`let string w = bump(v)`), is CE2412 at the call. The escape is
  `.clone()`. An argument that moves into the call, and a plain value that is copied, is
  independent of the `var`;
- a read of a plain value in the same statement is a complete copy before a later call, so the
  call makes nothing old: `"{count} {bump()}"`, `f(count, bump())` and `count + bump()` are legal,
  and each one reads the old `count`. A `poke` of the `var` that the statement itself writes
  (`"{count} {add(poke count)}"`) is CE2412.

**The set is never too small.** When the compiler does not know the target, each target that
is possible counts:

| Call | Its set |
|---|---|
| a function, also behind an alias or in another unit | the set of that declaration |
| a generic function or method, and a default body of a perk | the set of the template, and the `Drop` bodies of the receiver, the arguments and the written type arguments: the template can make a value of its type argument and drop it, also when it borrows each argument |
| a method of a known type | the methods of the name on that type, and the default body of a perk |
| a method of a type parameter, or of a type that the source does not state | every method of the name |
| a method of a number literal, or of the answer of an operator | the methods of the name on every primitive type, because the context gives the type |
| a function value | each function and lambda with that count of parameters whose value the program takes, in a body or in the initializer of a constant or a `var` |
| `==`, `!=` | the `Eq` bodies of what the type holds |
| `<`, `<=`, `>`, `>=` | the `Ord` bodies |
| an interpolation, `print` | the `Display` bodies |
| a built-in method | the contracts that it can run: `clone()` runs `Clone`, `contains()` runs `Eq`, a lookup of a map runs `Hashable` and `Eq`. A method with no row in the table (`METHOD_CONTRACTS`) counts as all five |
| `??` and `as` | every conversion |
| a `foreach` over a value, a consumer of an iterator | the `next()` of the type; for an `Iterator@(T)` each `next()` and each function value |
| a drop | the `Drop` bodies of what the type holds; a closure and an iterator hide their types, so each `Drop` body counts |
| a C function | nothing: Sushi gives no function to C ([FFI](../ffi.md)) |

A `Drop` body also runs in the caller itself: at a rebind, at the end of a block, at the end
of a statement for a value that nothing took, and in a method that drops what its receiver
holds. Each of these counts as a call of the body.

**A legal program that this refuses.** The set names what a body CAN do:

- a branch that does not run still counts;
- a `poke self` method counts as a rebind of its receiver, so `helper()` that writes to
  `stdout` ends a `let poke File out = stdout` of its caller;
- two function values with one count of parameters are one target;
- a template counts as a drop of its type arguments, so a generic call that only reads a value
  whose `Drop` body changes the `var` is refused;
- a local whose `Drop` body changes the `var` counts as dropped in its function, also when the
  function returns the local. `return Guard(n)` does not count.

The summary is the second half of the `effects` pass
([semantic passes](../internals/semantic-passes.md)).

## Never destroyed at exit

A `var` is registered with no scope, so nothing frees it when `main` returns. That is
deliberate: the process ends, the operating system reclaims the pages, and an exit-time
destructor pass would need an order between units that nothing else needs. A program whose
`var` holds heap at exit therefore shows those bytes to a leak checker; a test over such a
program carries no `EXPECT_NO_LEAKS`.

## The backend: one storage, external linkage

A constant is emitted `internal` into every module that reads it, which is harmless for
a value. A `var` is ONE storage, so:

- the declaring unit's module DEFINES it (`@io$fs$stdout = global %File {...}`), with
  external linkage under the unit-mangled symbol (`docs/design/unit-namespaces.md`
  section 9);
- every other module DECLARES it (`@io$fs$stdout = external global %File`).

A `var` of a library is a `var` of a library unit, so the same two rules apply.

The reads and writes reach it as a `Global` place of SLIR (`semantics/slir/places.py`),
which carries the symbol of the global and the declared type of the `var`. The emitter finds
the global in the module by its symbol (`backend/slir/values.py`, `global_address`). A
rebind, a `poke`, a field write and a mutating method all go through that one place. A read
of a plain `var` by value is copied into a temporary of its statement first, so a later
call of the statement that changes the `var` does not change the value that was read. A
`var` of a type that owns is read where it is, because a temporary would own a second copy
of its value. Its rebind drops the old value and then stores the new one, and nothing drops
it at an exit (`docs/design/ir.md`, 8.4 and 8.10).

## Library manifest

`public_variables` mirrors `public_constants` -- `name`, `unit`, `type`, the declaration as
`source`, an optional `doc`. It is an index for `--lib-info`: the consumer recompiles the
units of the library, and the per-unit rule above applies.

## What was refused

- **`static`**: in Sushi "static" already means a function called on a TYPE name
  (`List.new()`, `f64.from_bits(b)`; `Static(ty, name)` in `docs/design/ir.md`), "static
  dispatch" is everywhere, and in C `static` means internal linkage, close to the
  opposite of an exported unit-level value. The word is the surface marker for a
  receiver-less method -- `extend Vec static at(i32 x, i32 y) Vec:` -- so it means
  exactly what it means internally, and
  Sushi has no static STORAGE at all. The record is
  `docs/design/method-resolution.md`.
- **`let` at the top level**: `let` names a block-scoped binding with RAII drop, and one
  word would carry two lifetimes.
- **`global`**: the runner-up. `var` is the Go, Zig, Swift, Nim and Pascal word for
  unit-level storage, and it reads against `const` the way the language needs.
- **A kind public by nature**: a `var` that could only be public would be the one place
  where the visibility rule bends, and a unit's own counter, cache or flag has every
  reason to stay private.
- **Two contracts** (a `BufRead`-style perk for the buffered types) and **relaxing
  [CE2400](../error-catalog.md#ce2400)** so a constant could satisfy a `poke self` contract: both were the routes the
  ruling did not take. A buffered-direction contract for `lines()`, `read_line()`
  and `fill()` is a separate, later question.
