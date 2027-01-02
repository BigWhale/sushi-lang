# Iteration — the `foreach` protocol, and where a fallible iterator puts its failure

Status: SHIPPED. This is the decision record.
The rulings here are David's and are settled.

The headline: `foreach` walks a type that carries `next()`, and a fallible iterator says
so in its ITEM rather than on the loop head.

```sushi
use <io/fs>
use <io/buf>

fn show(string path) ~ | IoError:
    let File f = open(path, FileMode.Read())??
    let BufReader@(File) r = BufReader.new(nom f, 8192)
    foreach(line?? in r.lines()):
        println(line)
    return Result.Ok(~)
```

## The concept

Two things are walkable, and they are walked by different machinery.

An **iterator** is a value `{next_fn, state, drop_fn, clone_fn}`, with the shape of a
closure (ruling 10). `next_fn(state)` answers the next item, or `None` at the end. Each
source supplies its own state: `.iter()` on an array, a `List@(T)` or a slice,
`.keys()` / `.values()` / `.entries()` on a `HashMap`, a range, an adapter and
`Iterator.new`. The state of a lent iterator over contiguous storage (`.iter()` on a `T[]`,
a `T[N]`, a `List@(T)` and a slice) is the cursor `{i64 index, i64 length, T* data}`. The
index and the length have the width of the stored length of a `T[]`
(`docs/adr/0001-index-width-i64.md`). When the loop header of a `foreach` writes such an
`.iter()` or a range, the lowering makes no iterator value: it is a direct walk, which calls
no `next_fn`. The loop reads the length (or the count of the range) one time and indexes. A
direct walk of `.keys()`, `.values()` or `.entries()` steps the bucket cursor of the
`HashMap`. A walk of any other iterator calls `next_fn` until it answers `None`. Its type is `Iterator@(T)`, and a program can write
that name after `use <collections/iter>` (ruling 9). Its methods are `clone()`, `next()` (ruling 12), the
adapters (ruling 11) and the extension methods of a program (ruling 13):
`a.iter().len()` is **[CE2008](../error-catalog.md#ce2008)** at the call. A range is not a value, so `(0..3).len()` is **[CE2122](../error-catalog.md#ce2122)**. `.rev()` is the one method a range takes:
the AST builder folds it into the range, which then yields the same values, last first.

A **protocol iterator** is any type carrying a nullary `next()` that answers `Maybe@(T)`.
The loop calls it until it answers `None`. There is no type to implement and no perk to
name: a struct becomes walkable by gaining one method.

```sushi
struct Countdown:
    i32 at

extend Countdown next(poke self) Maybe@(i32):
    if (self.at <= 0):
        let Maybe@(i32) ended = Maybe.None()
        return ended
    let i32 now = self.at
    self.at := self.at - 1
    let Maybe@(i32) got = Maybe.Some(now)
    return got
```

`foreach(n in c)` walks a `Countdown`.

## The rulings

### 1. A protocol, not a type and not a perk

`foreach` knows the METHOD, and `Iterator@(T)`'s layout does not change. Two other candidates
are dropped.

A **perk** — `perk Iterator@(Item): fn next() Maybe@(Item)` — is not expressible: a perk
cannot carry a type parameter (**[CE4010](../error-catalog.md#ce4010)**), so the contract cannot name what it yields.
Widening perks to carry type parameters is a language change with no other consumer, and
buying it for one loop is the wrong trade.

A **closure payload** on the iterator struct is the second candidate. It
needs a layout change to a type every array walk in the language goes through, and it buys
nothing the protocol does not: a protocol on `next()` needs no layout change at all, which
is strictly less machinery.

The cost of the protocol is a method call per iteration where the cursor walk has an index
increment. That is the correct cost, because the two are not doing the same work: a cursor
knows every element up front, and a `Lines@(R)` cannot know the next line without reading
it.

### 2. The protocol carries NO error channel

A `next()` declaring `| E` answers `Result@(Maybe@(T), E)` rather than `Maybe@(T)`, and is
therefore not walkable. This is the ruling everything else follows from, so it is worth the
argument in full.

**Three shapes were available** for a loop over something that can fail mid-stream.

| shape | who does it | the item the body sees |
|---|---|---|
| the failure in the ITEM | this design | `Result@(T, E)` — a value |
| the failure on the LOOP HEAD | Swift's `for try await` | a bare `T`; the loop machinery consumed the error |
| a call inside a `while` | Zig, C | whatever the caller unpacks |

A fourth is ruled out before the others: a deferred **`.err()` after the loop** — Go's
`Scanner` shape — cannot report WHICH line failed, and per-line detection is the whole
reason for the protocol. Sushi also has no unwind, so a throw out of the loop body is not
an option.

**The loop-head form has no long form, and that is what decided it.** Its item is a bare
`T`, so the error has already been consumed by the loop machinery by the time the body
runs. "Report this line's failure and carry on" is then not expressible at any price. The
item-as-value form gives all four behaviours one mechanism:

```sushi
foreach(item in r.lines()):
    match item:
        Result.Ok(line) -> println(line)          # use it
        Result.Err(_) -> println("<unreadable>")  # report and CARRY ON
```

Bail out, substitute, skip, stop — one mechanism instead of four, because the item is an
ordinary value and every tool the language already has works on it: a `match`,
`.realise(default)`, `break`, `return`.

So a fallible iterator sets `T` to a `Result`: `next()` answers
`Maybe@(Result@(T, E))`. The outer `Maybe` says whether the input has more; the inner
`Result` says whether reading it worked. **The two are never the same answer** — a blank
line is `Some(Ok(""))` and the end is `None` — which is the same distinction
`File.readln()` makes.

### 3. `??` on the binder is the short form, and it is a MARKER

The common case is "leave on the first failure", and writing a `match` for it every time
would be a tax on the ordinary path. `foreach(line?? in r.lines())` is the short form.

It is **not a second feature**. The AST builder renames the loop's own binding to a hidden
name and prepends one statement to the body:

```
foreach(line?? in it):        →     foreach(#fe_itemN in it):
    BODY                                  let <T> line = #fe_itemN??
                                          BODY
```

That is the entire implementation. The unwrap, the error-type check (the same type, or a
declared conversion that the `??` calls, else **[CE2511](../error-catalog.md#ce2511)**), the refusal in a bare body
(**[CE0131](../error-catalog.md#ce0131)**, `main` included) and the scope cleanup on the propagation path are the ones
`??` already has in every other position — there is no second implementation to keep in
step. The one thing the parser cannot know is that `let`'s type, and the `foreach` validator
fills it in from the item type.

The `let` is ONE object in two places: the first statement of the body, and the loop's
`item_try_let`, which is how the validator reaches it. A pass that copies the loop keeps
the two as one object. The copy of a generic template takes `item_try_let` from the copied
body, so a `??` binder in a generic function, a generic extension, a lambda inside one and
an `expand` body works as it does in a plain body (#1140).

A declared type on a `??` binder names what the USER binds, which is the unwrapped value,
so `foreach(string line?? in r.lines())` puts `string` on the `let`.

A `??` binder over an item that is not a `Result` has nothing to unwrap: **[CE2517](../error-catalog.md#ce2517)**. It is
not [CE2515](../error-catalog.md#ce2515), which is a resolution fallback for a chained call whose channel is unhandled,
and not [CE2516](../error-catalog.md#ce2516), which is a wrapper standing where a bool belongs. Here the item is the
right shape for the loop and the wrong shape for the marker.

### 4. A stop must be reachable, so four `next()` shapes are refused

Each refusal has the same reason: the loop must be able to call the method repeatedly and
read a stop out of its answer. All four answer **[CE2033](../error-catalog.md#ce2033)**.

| the shape | why it cannot work |
|---|---|
| `next()` answering a bare `T` | nothing says when to stop |
| `next()` declaring `\| E` | answers a `Result`, not a `Maybe` (ruling 2) |
| `next(nom self)` | answers ONCE and spends the iterator; the second call would read a value that has been given away |
| `next(i32 n)` | the loop has nothing to hand it |

A `peek self` or `poke self` receiver is fine, and `poke self` is what a real iterator
wants — a cursor that does not move is an infinite loop, which is the author's mistake to
make and not one the compiler can tell from a legitimate infinite iterator.

### 5. A line iterator stops STICKILY

`Lines@(R)` answers a read failure **once**, as `Some(Err(e))`, and every call after it
answers `None`. No budget, no retry parameter, no knob.

The reason is that a `foreach` must not be able to spin. A descriptor that fails every read
would otherwise hand the body an `Err` forever, and a loop whose body reports and carries
on (the behaviour ruling 2 exists to allow) would never end. The sticky stop makes "report
and carry on" safe by construction: the loop sees at most one failure per iterator.

### 6. `foreach` consumes its iterable, and the loop owns the iterator — except through `poke`

The same as for every other iterable, and load-bearing here: a protocol iterator can own a
resource. A `Lines@(R)` owns a `BufReader@(R)` that owns a `File`, so the loop holds a real
resource, three levels deep.

The iterator therefore lives in a local of its own in a scope that closes after the loop's
end block, and drop placement (`docs/design/ir.md` 8.10) drops it on every exit path: the end
of the input, a `break`, a `return` from the body, and the propagation path a `??` binder
takes.

The move into that local is a consuming position, the same as `let T x = it`: the borrow
pass decides it as it decides that `let`, and SLIR lowering writes the answer as a `Move`
into the hidden local (`docs/design/ir.md` 8.10, rules 3 and 7). So the loop destroys the
iterator and nothing else does (#1145):

- a named local or a `nom` parameter is marked moved, so its scope exit skips it, and a
  later mention of it is **[CE2405](../error-catalog.md#ce2405)**;
- a borrow that owns a resource (a plain or a `peek` parameter, a field read) is
  **[CE2411](../error-catalog.md#ce2411)**, because another owner still frees it and
  `next()` moves the cursor, which is a write; `.clone()` gives the loop a value of its
  own;
- a plain or a `peek` borrow of a value that owns nothing is copied, and the loop walks
  the copy, so the source does not change;
- a temporary (`foreach(line?? in r.lines())`) has no owner, and the loop adopts it.

**The exception is a walk through `poke`** (#1258). When the iterable is a place whose root
is a `poke` reference (a `poke` parameter, a `poke self` receiver, a `let poke` binding, a
`poke` pattern or item binding, or a member or an index chain off one of them), the loop
walks the value IN PLACE. It does not consume the value: `next()` runs on the caller's
storage, and after the loop, a `break` or a `return`, the caller's value is where the walk
stopped. This holds for every walkable value, an owning one and a plain one alike:

```sushi
fn first(poke Words w) ~:
    foreach(s in w):          # walks the caller's `w`; it does not take it
        println(s)
        break
```

The caller then continues the walk where `first` stopped. The borrow pass decides it once
and stamps `Foreach.walks_in_place`; the backend reads that stamp. The borrow pass also sets
the stamp for a `let` that holds a LENT iterator (ruling 10): that `let` cannot give its
value away, so the loop walks it in place and does not take it.
In the borrow pass the walk is a change of the walked value, the same as a call of
`next()` on it, so a `let`-borrow that reads out of the same owner and is used after the
loop is **[CE2412](../error-catalog.md#ce2412)**. In the backend the loop's hidden slot is a
`poke` reference to the caller's storage, and the loop exit destroys nothing. The body may
read or rebind the walked value: each round calls `next()` on the storage that the value
holds at that time.

The item of a protocol iterator is registered as an owner too: it is the payload of a
fresh `Maybe@(T)` nobody else frees, so the iteration owns it, the body may hand it away,
and the scope exit destroys what the body did not take. The `??` binder is the same rule
and not an exception: `foreach(line?? in it)` is `let T line = <item>??`, and `??` over a
named wrapper the writer owns SPENDS it (`borrow-model.md` §10d). On the Ok path the
payload becomes the `let`'s, on the Err path it becomes the caller's, and the item is freed
by nobody because the `??` marked it moved through the ownership seam. The binder has no
special case in the backend.

### 7. A reference binding is refused over a protocol iterator

`foreach(poke r in it)` binds a POINTER into the container's element storage. A protocol
iterator has none: the item is the value `next()` answered, held in the loop's own slot.
So a reference binding over one is **[CE2423](../error-catalog.md#ce2423)**, whatever the iterable's spelling — the check
asks the protocol and not the method name, because a user `iter()` answering a protocol
iterator would otherwise pass the name test and bind a pointer into a temporary.

### 8. `_` discards the item

A loop that only repeats its body (fill `n` slots, skip `n` bytes) has no use for its
item. A named binder that the body never reads is [CW1001](../error-catalog.md#cw1001), and that is correct: it hides
nothing that a reader must know. So `_` is the binder that binds nothing, the spelling a
`match` pattern has. It is never [CW1001](../error-catalog.md#cw1001), and the body cannot name it,
because `_` is not a name in an expression.

The AST builder gives the loop a hidden name with no span, and the scope pass never
reports a binding with no written name. So every later pass sees an ordinary `foreach`.
The discard takes every binder form: a written type, `peek`/`poke`, and the `??` marker.
`foreach(_?? in it)` keeps the propagation and discards the value: the desugar of ruling 3
binds the unwrapped value to a second hidden name with no span, and the scope exit destroys
it. It needs no new AST shape.

```
foreach(_?? in it):           →     foreach(#fe_itemN in it):
    BODY                                  let <T> #fe_discardM = #fe_itemN??
                                          BODY
```

### 9. `Iterator@(T)` is a type a program can write, and its item has a mode

`Iterator@(T)` is the compiler's own type, as `HashMap@(K, V)` is: one `IteratorType`
answers the written name, `xs.iter()` and a range (epic #1230, #1227).

**The import gates the name only.** Writing `Iterator@(...)` needs
`use <collections/iter>`. With no import, the name is
**[CE2001](../error-catalog.md#ce2001)**, and the help names the import. Behind
`use <collections/iter> as it`, the name is `it.Iterator`. A value, a `foreach`, `.iter()`
and a range need no import. `<collections/iter>` is also a Sushi-source module, and it
brings the name as a re-export of its unit: the provider of the unit
holds the generic name as one more re-export (`_reach`, `passes/namespaces.py`).

**The item has a mode.** `Iterator@(T)` gives OWNED items. `Iterator@(peek T)` gives
BORROWED items. A tuple item takes the mode on each element:
`Iterator@((i32, peek string))`. `poke` is not an item mode.

```sushi
use <collections/iter>

fn total(poke Iterator@(peek i32) numbers) i32:
    let i32 sum = 0
    foreach(n in numbers):
        sum := sum + n
    return sum

fn main() i32:
    return 0
```

**`peek` is a type argument only here.** It stands at the top of the item, or at the top
of one element of a tuple item, and nowhere deeper. Every other position keeps its error:
`List@(peek T)`, `Maybe@(peek T)`, `Result@(peek T, E)`, `Iterator@(poke T)`,
`Iterator@(peek (i32, string))` and `Iterator@(List@(peek T))` are
**[CE2419](../error-catalog.md#ce2419)**, a `peek` field is
**[CE2415](../error-catalog.md#ce2415)**, and a `peek` in a tuple deeper in the item is
**[CE6107](../error-catalog.md#ce6107)**.

**A plain item makes one type.** For an item that holds no resource,
`Iterator@(peek T)` and `Iterator@(T)` are one type: equal, one hash and one interned
name. The rule reads `owns_resource` with the program's `Drop` set, so a type that
implements `Drop` owns, also when no field owns heap. Each element of a tuple item is
decided alone. The rule is decided at each INSTANCE and never in a template, because a
template does not know whether its `T` holds a resource: in a template,
`Iterator@(peek T)` and `Iterator@(T)` stay two types.

The rule holds inside a generic instance too: `Maybe@(Iterator@(peek i32))` and
`Maybe@(Iterator@(i32))` are one instance, and so are a `List`, a `Result` payload, a user
struct instance and a tuple that hold the iterator. After the collect pass the analyzer
gives the enum table the owner of an item (`install_item_owner`), as the table carries the
derived methods, and every seam that interns an instance settles its arguments by it: the
monomorphizer entry, the `Result` and `Maybe` interning, and the tuple interning. The
typecheck pass settles a declared generic type before it names the instance.

**The name is reserved.** As for `HashMap`, a user struct named `Iterator` is
**[CE0004](../error-catalog.md#ce0004)**, and a user enum of that name is
**[CE0006](../error-catalog.md#ce0006)**.

**How it is stored.** `IteratorType.element_type` is the value type, with no `peek` in it.
`IteratorType.peeks` is the mode: empty when every item is owned, one flag for the whole
item, one flag per element for a tuple item. A diagnostic and an interned name show the
item as written (`Iterator@(peek string)`, `Iterator<$Tuple<i32, peek string>>`), so a
library's manifest carries the mode and `--lib-info` prints it.

### 10. An `Iterator@(T)` is a value

An iterator can be stored, passed and walked, and an iterator over a container copies
nothing (#1259).

```sushi
use <collections/iter>

fn count(poke Iterator@(peek string) it) i32:
    let i32 n = 0
    foreach(s in it):                  # walks the caller's iterator in place
        n := n + (s.len() as i32)
    return n

fn main() i32:
    let string[] names = from(["a", "b"])
    let Iterator@(peek string) it = names.iter()     # borrows names, no copy
    println(count(poke it))
    let Iterator@(i32) r = 0..3                      # a range is a value here
    foreach(x in r):
        println(x)
    return 0
```

**The value has the shape of a closure:** `{next_fn, state, drop_fn, clone_fn}`.
`next_fn(state)` answers `Maybe@(T)`: the next item, or `None` at the end. `drop_fn(state)`
frees what the state owns; it is null when the state owns nothing. `clone_fn(state)`
answers a whole new value. A function value `fn() -> Maybe@(T)` has the same four fields,
so the backend reads the SEMANTIC type, never the layout, to know which one it has.

**Each source supplies its own three functions**: a cursor over contiguous elements (`T[]`,
`T[N]` and `List@(T)` share it), a cursor over the buckets of a HashMap for each of
`keys()`, `values()`, `entries()` and `pairs()` (a bucket with no entry is stepped over), a
cursor over the text of a string for each of `chars()`, `split(d)`, `lines()` and
`split_whitespace()`, a range, and `Iterator.new`. A function is emitted once per module, with a name made from
the source and its types (`__sushi_iter_next_...`).

**The producers lend their items.** `xs.iter()` on `T[]`, `T[N]` and `List@(T)`, and the
four HashMap methods, answer `Iterator@(peek T)`. For a plain `T` that is the type
`Iterator@(T)` (ruling 9). Over the text of a string, `s.split(d)`, `s.lines()` and
`s.split_whitespace()` answer `Iterator@(peek string)`, and each item is a view of the
text. `s.chars()` answers `Iterator@(char)`: a `char` is a plain value. `Entry@(K, V)` is not a writable type name, so the iterator of
`.entries()` is reached through a generic or walked where it is made; `.pairs()` is the
writable alternative.

**The state.** A producer over a PLACE (`xs.iter()`, `self.items.iter()`, `m.keys()`)
makes a LENT iterator: its state is a stack slot of the function (an `entry_alloca`, no
`malloc`), because a lent iterator stays in its function, and its `drop_fn` is
null. A lent iterator that leaves through a `peek` return or goes to a lent parameter of a
user function moves its state to the heap (below). The answer of a call with a `peek` return that
owns (`rest(peek a).iter()`) is a view of its sources, so its iterator is lent too, and borrows the
owners of the sources. A producer over a TEMPORARY (`from([1, 2]).iter()`, `make_map().keys()`) makes an
OWNED iterator: the iterator takes the temporary, and its state holds the cursor and the
container on the heap. A slice of a temporary (`make()[1..].iter()`) cannot be taken, so its iterator is
LENT: it reads the temporary, which lives to the end of the statement, and a `let` of it is CE2444
(#1730). A range and `Iterator.new` are owned too. The `drop_fn` of an owned
state destroys the container or the value it holds, and then frees the state. A `drop_fn`
never frees a stack slot.

**The state of a text cursor** is `{string text, i64 pos, string delimiter}`: the text,
the byte offset of the next item and the delimiter of `split`. A lent cursor holds a view
of the text (the owned bit clear), so it frees nothing. `split` over a place also borrows a
delimiter place, as `zip` borrows its second side (ruling 11): the owners of the delimiter
join the owners of the iterator, and a change of the delimiter while the iterator lives is
CE2412. A delimiter that is a temporary goes into the state, and the `drop_fn` destroys it.
An owned cursor takes the text, and it holds its own copy of a delimiter place, so it
borrows nothing. The walk of a text cursor is always a walk of a value: there is no direct
walk over a text. The `clone_fn` keeps a view as a view and copies an owned string.
The one byte search (`emit_find_bytes`) finds each delimiter and each `\n`, and the one
decode of a character (`emit_char_decode`) reads each `char`. The borrow pass chooses, and writes LENT or OWNED for the
producer and its heap decision in `OwnershipResults` (`passes/borrow/iterators.py`). SLIR
lowering puts the heap decision in the `heap` field of `AggIterator` (`ir.md` 8.7).

**The walk.** A `foreach` over an iterator VALUE calls `next_fn` until it answers `None`. A
`foreach` over a source the compiler can read keeps its DIRECT walk, with no call through
`next_fn` and no allocation: `foreach(x in xs.iter())`, `foreach(i in 0..n)`,
`foreach(k in m.keys())`, `foreach(poke r in xs.iter())`. The typecheck pass decides it,
and records the `LoopKind` of the loop in `TypeckResults` (`semantics/shir/loop_kind.py`):
`IteratorValue` for a walk of a value, and `CountedRange`, `Cursor` or `HashMapCursor` for a
direct walk. SLIR lowering reads the kind. The loop owns the item of an
`Iterator@(T)` (it is the payload of a fresh `Maybe`, as for a protocol walk), and it
borrows the item of an `Iterator@(peek T)`, as it borrows an array element.

**The borrow.** A lent iterator is a let-borrow of the owners of its place: the owners are
frozen until the last use of the iterator (**[CE2412](../error-catalog.md#ce2412)**), and
the iterator cannot be returned as an owned value, stored in a field or a container, or
captured (**[CE2411](../error-catalog.md#ce2411)**). It can be given with `nom` only to a
position that takes a lent iterator: a built-in adapter (ruling 11) and a `nom
Iterator@(...)` parameter of a user function (below). It is still DESTROYED at scope exit,
because it owns its value: "it borrows its source" and "it owns its value" are two facts,
and the borrow pass keeps them apart (`borrow-model.md` §10g): the source is a borrow, and
the local of the iterator is an owning local of drop placement (`ir.md` 8.10, rule 7). A
write through a lent `let` is legal: `count(poke it)` moves its own cursor, and a `foreach`
walks it in place.
An owned iterator owns everything it walks, and it moves freely.

**What the body can change.** The loop evaluates its iterable one time. A round reads only the
container that the loop walks, and what a lent iterator borrows. So the body can change the
owner of a view that only the evaluation reads: `foreach(n in v.clone().iter())`,
`foreach(n in make(v).iter())` for an owned return, and `foreach(n in z.iter().take(v.len()))`
(#1612, #1613). A walk of the view (`v.iter()`, `v[0..2].iter()`), of the answer of a `peek`
return over it, or of a lent iterator with it as an input (`map`, `chain`, `zip`) reads the
storage of its owner on each round, and a change of the owner that reaches the next round is
**[CE2412](../error-catalog.md#ce2412)**. The compiler rule is in `ir.md` 7.9.

**A fixed array.** The length of a `T[N]` does not change, but a round reads the elements where they
are. A write of the whole array (`h.o := [7, 7]` in the body of a walk of `h.o.iter()`), a move and
a `destroy` of its owner are [CE2412](../error-catalog.md#ce2412), for plain and for owning elements
(#1710). A write of one element is legal, and a later round reads the new value, as for a `T[]`.

**The walk reads its view one time** (#1689). A `foreach` over `v.iter()`, or over `m.keys()`,
`m.values()` or `m.entries()`, where `v` or `m` is a view, copies the view (not the elements
that it views) at the loop entry, and each round reads that copy. So a rebind of the view in
the body is legal, and the loop walks the first view to its end:

```sushi
fn main() i32:
    let i32[] a = from([1, 2, 3])
    let i32[] v = a[0..]
    foreach(x in v.iter()):
        v := v[1..]
        println(x)                     # 1 2 3
    return 0
```

A walk through an adapter (`v.iter().filter(f)`, `v.iter().enumerate()`) has the same rule
(#1712). The state of a lent iterator holds a copy of the descriptor of a `T[]`, but the address
of a fixed array `T[N]`, so for that one the loop copies the view first. A part of an item that
a pattern binds (`foreach((i, x) in v.iter().enumerate())`) is in the storage of the owner, as
the item is (#1716, #1718).

The answer of a call with a `peek` return has no name and no rebind, so an iterator of a
`peek T[N]` answer walks the array of the source and makes no copy (#1711).

An iterator that a `let` holds has the same rule (#1708): it holds its own copy of the view from
its `let` on, and for a fixed array the block of the `let` keeps the copy. So a rebind of `v`
is legal while `it` is live, and the iterator walks the first view:

```sushi
use <collections/iter>

fn main() i32:
    let i32[] a = from([1, 2, 3])
    let i32[] v = a[0..]
    let Iterator@(i32) it = v.iter()
    foreach(x in it):
        v := v[1..]
        println(x)                     # 1 2 3
    return 0
```

A `peek` item points into the storage of the owner and not into the view, so it is legal to read
it after a rebind of the view:

```sushi
fn main() i32:
    let i32[] a = from([1, 2, 3])
    let i32[] v = a[0..]
    foreach(peek i32 x in v.iter()):
        v := v[1..]
        println(x)                     # 1 2 3
    return 0
```

An iterator that a call answers from a view at a `peek T[N]` parameter holds the address of the
view local: there a rebind of the view before the last read of the iterator is
[CE2412](../error-catalog.md#ce2412).

The loan of the walk is on the owners of the view: a change, a move or a `destroy` of `a` in
the body is [CE2412](../error-catalog.md#ce2412), also after a rebind of `v`. Go (`range`
copies the slice header), Rust (`iter()` of a `&[T]` borrows the data and not the variable) and
C++ (`begin` and `end` of a `span` are taken one time) have the same rule.

**A returned iterator.** A lent iterator leaves its function in one form: a function or a
method with a borrowed return, `peek Iterator@(T)` (#1229, `borrow-model.md` §10h).

```sushi
use <collections/iter>

fn evens(i32[] xs) peek Iterator@(i32):
    return xs.iter().filter(nom |i32 x| x % 2 == 0)

fn main() i32:
    let i32[] xs = from([1, 2, 3, 4])
    foreach(x in evens(xs)):           # the answer borrows xs and owns its state
        println(x)
    return 0
```

Its state cannot stay in a stack slot of the function, so it moves to the HEAP at that
return. The two facts stay apart: LENT says what the value borrows, and the heap decision
says where its state is (two rows of `OwnershipResults`). The borrow pass puts each link of
the chain that the return gives on the heap (`lend_to_the_caller`: a producer and each lazy
adapter, through each `let` that held a link), so EVERY link moves: an
adapter state holds its inner iterator by value, and the state pointer of that inner value
must not point into the frame. A heap lent cursor frees its block in its `drop_fn`, and a
heap adapter state destroys what it holds and frees its block. The caller holds a lent
iterator (§10g): the owners of the source arguments are frozen, and the caller destroys the
answer. `peek Iterator@(T) | E` gives the iterator in the `Ok` payload.

**A lent iterator parameter.** A parameter holds a lent iterator when its mode is `nom` and
its WRITTEN type is `Iterator@(...)`, bare or behind a unit alias (`it.Iterator@(...)`).
This is one predicate (`holds_lent_iterator`, `semantics/lent_iterator_params.py`). A
generic `nom T` stays owned-only, also when `T` is an iterator: a lent iterator binds no type
parameter, so it is [CE2449](../error-catalog.md#ce2449) at the call ("A type parameter",
below).

```sushi
use <collections/iter>

fn count(nom Iterator@(peek string) w) i64:
    let i64 n = 0
    foreach(_ in w):
        n := n + 1
    return n

fn evens(nom Iterator@(i32) w) peek Iterator@(i32):
    return w.filter(nom |i32 x| x % 2 == 0)

fn main() i32:
    let string[] names = from(["a", "", "b"])
    println(count(nom names.iter()))   # 3
    let i32[] xs = from([1, 2, 3, 4])
    foreach(x in evens(nom xs.iter())): # the answer borrows xs
        println(x)
    foreach(x in evens(nom 0..5)):     # an owned argument: the answer borrows nothing
        println(x)
    return 0
```

- **The caller** gives a lent iterator with `nom`; a `let` that held it is spent, as for a
  built-in adapter. An owned iterator (`nom 0..3`) is legal too. Each link of a lent chain
  given to the parameter moves its state to the heap (`lend_to_the_caller`), because the
  callee drops it. The callee walks the storage of the owners during the call, so the call
  holds a shared borrow of each owner for the statement: an argument of the same call that
  changes an owner (`count(nom xs.iter(), poke xs)`) is
  **[CE2407](../error-catalog.md#ce2407)**. An owner that the call itself takes
  (`f(nom xs.iter(), nom xs)`) is **[CE2401](../error-catalog.md#ce2401)** in both orders.
  An argument that moves an owner (`f(nom xs.iter(), eat(nom xs))`), or that changes it
  through a reference or in the body of a function (a unit `var`), is
  **[CE2412](../error-catalog.md#ce2412)**, as it is for a built-in adapter (#1637).
  A second take of the same iterator by the call (`two(nom it, nom it)`, `it.chain(nom it)`)
  is **[CE2405](../error-catalog.md#ce2405)** at the second operand; a `nom self` receiver
  is taken after the arguments. A clone beside the take (`two(nom it.clone(), nom it)`) is
  legal in both orders, because the clone reads `it` before the call takes it (#1646).
- **The callee** can walk the parameter, adapt it, give it on to another lent position, and
  drop it. Every other escape is [CE2411](../error-catalog.md#ce2411), with a help that
  names the parameter: a store in a field, a return as an owned value, a returned clone, a
  push into a container, and a capture.
- **A `let` or an adapter** can take the parameter, because the function owns it: `let j = it`
  moves the iterator, and so does `let j = f(nom it)??`. The new `let` can do all that the
  parameter could: a walk, `next()`, an adapter, a `nom` argument, another `let` and a `peek`
  return. It holds the storage of the parameter then, so an item of `next()` borrows it
  (ruling 12). It does not borrow the parameter, so a use of the parameter after the move is
  **[CE2405](../error-catalog.md#ce2405)** and no second error at the next use of `j`
  (`went_on`, `semantics/passes/borrow/iterator_calls.py`, #1638).
- **A `peek` return** can give back the parameter, or a lazy adapter over it. The parameter
  is a member of the source set of the `peek` return (`borrow-model.md` §10h). The answer
  borrows the owners of the caller's argument; an owned argument gives no owner.
- **A function value.** A call of a function value can give a lent iterator to each
  parameter of an iterator type. A function whose written parameter at that position is a
  type parameter (a generic `nom T`, `poke T` or `T` at `T = Iterator@(...)`) cannot become
  such a value: [CE2093](../error-catalog.md#ce2093), also when the program gives it only
  owned iterators. A copy of a template takes such a value with no error only when the value
  stays in the copy: the copy binds it to one name and only calls it, so each call gives it a
  `T`, and a `T` is never a lent iterator. A value that the copy returns, stores, gives to a
  call, binds to a second name or captures is CE2093 in the copy.

**A store in an iterator parameter** (#1643). The caller reads the iterator that it gave as
the value that its `let` was bound to, and it cannot see a store in the callee. So a store of an
iterator that can own storage (ruling 12) is **[CE2426](../error-catalog.md#ce2426)** in a
parameter that is not `nom`: `it := owned()`. The rule is the same for a destructure place, for a
`Result` that holds the iterator (`r := Result.Ok(owned())`), for `poke self`, for a lambda
parameter, and for a view of the parameter (`let poke`, or a `poke` binder of a `match`). A `poke`
view of a `let` that holds a lent iterator refuses the store too, as the `let` itself does. These
stay legal: a step of the cursor (`next()`, a `foreach` in place), a store in a view of an owned
`let`, a store in a part of a container or of a struct (that part is owned), an iterator over a
string literal, and an iterator that lends no part of an item (`it := 5..7`), because its item
views nothing. The escape is a function that returns the new iterator. The checks are
`can_be_lent`, `semantics/passes/borrow/loans.py`, and `adds_owned_storage`,
`semantics/passes/borrow/iterators.py`.

**A type parameter** (ruling of 2026-12-29, #1656). A value that owns itself and
borrows cannot bind a type parameter. A lent iterator is such a value: it owns its cursor, and
it borrows the storage that it walks. Its type does not say that it borrows, and a template is
checked one time with `T` as a type that the check knows nothing about, so its body can keep,
clone, store and return a `T`. So the call refuses a lent iterator, a parameter written as
`Iterator@(...)`, a `Result` that holds one, and another name for one of them, at each
parameter whose written type is a type parameter, in each mode (`T`, `peek T`, `poke T`,
`nom T`) and as the `Ok` type of a written `Result@(T, E)`:
**[CE2449](../error-catalog.md#ce2449)**, at the argument, with a note at the parameter. The
rule is the same for a function, a method with a type parameter of its own, a static, a
method of a generic target, a pack, and a call of a function value. An iterator that owns its
storage (`0..3`, an iterator over a temporary) is legal there, and so is each value that
borrows nothing. The escape is a parameter written as `Iterator@(...)`, which knows that its
value borrows. In a copy of a template, a name whose written type binds a type parameter thus
holds an owned iterator: its clone has no owner, and a store in it has no error
(`binds_a_type_parameter`, `semantics/passes/borrow/iterator_calls.py`). The check is
`reject_borrowing_value_at_type_parameter`, `semantics/passes/borrow/calls.py`, over the type
parameter row of the call (`TypeckResults.type_parameters_of`). A construction of a generic
struct or enum is no such position: a field does not know that its value borrows, so a lent
iterator there is [CE2411](../error-catalog.md#ce2411). A `peek T` return of an iterator is
[CE2447](../error-catalog.md#ce2447), also when the iterator owns its storage.

**`.clone()` copies the cursor, not the container.** The clone of a lent iterator borrows
the same owners, and its cursor is a heap copy that its `drop_fn` frees. The clone of an
owned iterator deep-copies what its state holds, so the two walk alone. An `Iterator@(T)`
parameter that is not `nom` can hold a lent iterator of the caller, so its clone, and a lazy
adapter of that clone, is lent with the parameter as its owner, and it cannot leave through
an owned return (CE2411, #1371). The parameter is an owner of the clone for that rule only, and
the clone does not freeze it: the clone owns a copy of the storage that the parameter owns, and
the caller keeps the storage that it borrows. So a move, a `next()`, a rebind or a `poke` of the
parameter is legal while the clone, a `let` or an adapter over it, or an item of it is in use
(#1647). A `foreach` over the clone of a view of the parameter (`foreach(w in y.clone())`) is the
same: the body can change the parameter. The same is true of a `nom` parameter and of
`nom self`. An item of the parameter, an iterator over such an item and the answer of a `peek`
call over the parameter can read the storage of the parameter, so they freeze it (`clone_copies`,
`semantics/passes/borrow/loans.py`). A view of a whole iterator (a `let`, a `let peek`, a `let
poke`, a binder of a `match`, or `r??` of a `Result`) does not change what the clone borrows:
the owners are those of the parameter or of the lent iterator behind each view (#1636). A
built-in method that answers the payload of a `Result` or a `Maybe`, or the whole wrapper
(`realise`, `expect`, `map_err`, and `clone()` of a `Result`), answers a lent iterator when its
receiver holds or views one, or when the default of `realise` is one. A binder of a `match` over
a lent iterator that no name holds (`match (xs.iter(), 1):`) freezes the owners of the iterator to
its last use, as a `let` does (**[CE2412](../error-catalog.md#ce2412)**).

**A generic parameter with the bound `Clone`** (#1650). `fn dup@(T: Clone)(T a) T` can return
`a.clone()`. A clone of an iterator borrows what the iterator borrows, so this is one case of
the rule of a type parameter: a lent iterator there is CE2449, also when the body only walks the
clone, and also for an iterator that lends no part of an item, because a clone of an
`Iterator@(i32)` over an `i32[]` reads that array.

A `let` of a `Result` that holds a lent iterator owns the state of the iterator, as a `let` of
the iterator does, and it borrows the storage of the owners. The two facts give two rules:

- `r??` spends `r` (`borrow-model.md` §10d) and gives the lent iterator to its position: a
  `foreach`, a `nom` argument, an adapter, a `let` or a `peek` return. A use of `r` after it is
  **[CE2405](../error-catalog.md#ce2405)**, so `r.clone()??` is the form that keeps `r`.
  `match nom r:` spends `r` too, and a `nom` binder holds the lent iterator. A `nom` binder is
  also legal over a temporary clone (`match r.clone():`), but `match nom` over a temporary that
  holds a lent iterator is CE2411.
- The owners stay with the iterator: they are frozen to its last use, and an owned return of
  it, of its clone or of an adapter over it is CE2411.

An iterator in a field or in a container is owned, so the clone of a view of it is owned. The
clone of an iterator made by `Iterator.new` over a value that holds a resource has no deep copy,
and the type of the iterator does not show it: the program stops there with
**[RE2027](../error-catalog.md#re2027)**. Beside `clone()`, an iterator has the adapters of
ruling 11.

**A range has the type of its bounds** (docs/adr/0001-index-width-i64.md, #1301). In
`a..b` and `a..=b`, a literal bound takes the type of the other bound, two literal bounds
take `i32`, and two typed bounds of different integer types are
**[CE2121](../error-catalog.md#ce2121)**, with the help `as` and a note at the bound that gave
the type. The `foreach` variable over a range has the type `T` of the range. The count of a
range is an `i64`, and the counter is an `i64` too; the item is `first + k` at `T`, with a
copy of `k` at `T` that wraps with it (`counted_walk`, `semantics/slir/lower_control.py`).
The state of a range value is `{i64 k, i64 count, T first, T step}`, one `next_fn` for each
`T` (`backend/runtime/iterators.py`). A range of `i64` or `u64` bounds that are more than the
`i64` maximum apart has a count that wraps. A run of an array literal obeys the same rule,
and its slots have the type `T`: with an `i64 n`, `let i64[] a = from([0..n])` is an `i64`
run. An integer element type of the array is the type of two literal bounds, as in a
value position: `let i64[] a = from([0..5])` is an `i64` run. A typed bound keeps its type.
The fill stores each slot at the element type
(`backend/types/arrays/runs.py`).

**A range is a value** in every position where an `Iterator@(T)` of an integer `T` is
expected, written or propagated: a `let`, an argument, a `return`, a constructor field, a
payload, a container element. The position gives its `T` to the literal bounds:
`let Iterator@(i64) r = 0..5` is an `i64` range. The typecheck pass records it in `TypeckResults`
(`record_range_value`), SLIR lowering reads the answer, and the backend makes an owned
iterator over the formula `first + step * k` (`emit_range_iterator`,
`backend/runtime/iterators.py`). In an array literal a range keeps its meaning
as a run of elements (`from([0..3])` is 0, 1, 2). A generic `T` that nothing else solves
stays **[CE2122](../error-catalog.md#ce2122)**, and so does every other position.

**`Iterator.new(nom x)`** is a static in the built-in statics table. `x` is a value of a
type with `next()` answering `Maybe@(T)` (the protocol of ruling 1;
**[CE2033](../error-catalog.md#ce2033)** otherwise), and the result is `Iterator@(T)` with
owned items. It names the type, so it needs `use <collections/iter>`
(**[CE2001](../error-catalog.md#ce2001)** without it). There is no implicit conversion. The
typecheck pass builds and checks the `next()` call, as for a protocol `foreach`, and the
backend reads the symbol and the receiver mode from it.

**CE2127 is retired.** It refused a HashMap iterator outside the iterable of a `foreach`,
because the walk found the bucket layout only from the receiver of the call. The value now
carries its own `next_fn`. A borrowed HashMap iterator in a position that takes it is
CE2411, as every other lent iterator is.

### 11. The adapters are compiler code

An iterator has fourteen built-in adapters (#1228). The LAZY ones answer a new iterator:
`map`, `filter`, `enumerate`, `zip`, `clone_each`, `take`, `skip`, `step_by`, `chain`,
`take_while` and `flat_map`. The CONSUMERS walk their receiver to the end at the call:
`fold`, `partition` and `collect` (into a `List@(T)`).

```sushi
fn main() i32:
    let i32[] xs = from([1, 2, 3, 4])
    let List@(i32) squares = xs.iter().filter(nom |i32 x| x % 2 == 0).map(nom |i32 x| x * x).collect()
    let string[] names = from(["a", "bb"])
    foreach(p in names.iter().zip(nom squares.iter())):
        println("{p.0} {p.1}")                 # a 4, then bb 16: nothing is copied
    return 0
```

**Why the compiler.** A Sushi body cannot hold a `peek` item: `peek` is a legal type
argument only in `Iterator@(...)`, so there is no `Maybe@(peek T)`, and a Sushi struct
cannot hold a lent iterator as the state of an adapter (a store in a field is CE2411). So the adapters are a method
family of the compiler (`"iterator"` in `METHOD_TYPE_REGISTRY`), and they travel with the type: no import.
`use <collections/iter>` is necessary only to write the name. An import used only for an
adapter gets [CW3006](../error-catalog.md#cw3006): a name that stands only behind a dot as
a called method is no use of a function of the same name that the import brings.

**The signature.** Each adapter is written as a built-in signature
(`ITERATOR_METHOD_SIGNATURES`, `semantics/generics/iterators.py`), as a generic extension
of `Iterator@(T)` would be: `map@(U)(nom fn(T) -> U f)`, `filter(nom fn(T) -> bool pred)`,
`zip@(U)(nom Iterator@(U) other)`, `fold@(A)(nom A init, nom fn(A, T) -> A f)`,
`partition(nom fn(T) -> bool pred)`, `take(i64 n)`, `skip(i64 n)`, `step_by(i64 n)`,
`chain(nom Iterator@(T) other)`, `take_while(nom fn(T) -> bool pred)`,
`flat_map@(U)(nom fn(T) -> Iterator@(U) f)`, and no argument for the other three. Every
receiver is `nom self`. `T` is the VALUE type of the item, with no `peek`: a function reads
the item as a borrow, whatever its mode. The one solver of a built-in signature solves the method-level
type parameter from the arguments.

**The item mode of the result** follows the receiver (`adapter_result`,
`semantics/passes/types/iterator_adapters.py`):

| Adapter | Item of the result |
|---|---|
| `map` | the owned result `U` of the function |
| `filter` | the item of the receiver, in its mode |
| `enumerate` | `(i64, item)`, the item in its mode: `Iterator@((i64, peek string))` |
| `zip` | `(left item, right item)`, each in its mode: `Iterator@((peek string, i32))` |
| `clone_each` | the item, owned: one `.clone()` for each lent part (the rule of `.clone()`) |
| `take`, `skip`, `step_by`, `chain`, `take_while` | the item of the receiver, in its mode |
| `flat_map` | the item `U` of each inner iterator, owned |

`peek` stands only at the top of an item or of one tuple element. So `enumerate` or `zip`
over a tuple item whose parts have two modes is refused with
[CE2419](../error-catalog.md#ce2419): the `peek` would stand deeper. A tuple item whose
parts are all lent is lent whole in its element.

**The count.** The count of `take`, `skip` and `step_by` is an index position
(docs/adr/0001): it takes any integer type, and SLIR widens it to `i64`. No adapter stops
the program. `take(n)` with `n` of 0 or less gives no item, and `skip(n)` with `n` of 0 or
less skips none. `step_by(n)` gives the first item, then each n-th item. A step that the
compiler can read (a literal, a named constant, an expression of them) and that is 0 or
less is [CE2131](../error-catalog.md#ce2131); any other step below one takes a step of 1.

**`chain`.** `chain` gives the items of its receiver, then the items of `other`. The two
sides give items in one mode, so the parameter has the type of the receiver, its item mode
included: `Iterator@(peek string)` chained with `Iterator@(string)` is
[CE2006](../error-catalog.md#ce2006). For a plain item the two modes are one type (ruling
9), so `xs.iter().chain(nom 0..3)` is legal over `i32`. `chain` and `take_while` stop for
good: `chain` does not ask its receiver again after its end, and `take_while` does not ask
its source again after the first item that its predicate refuses.

**`flat_map`.** `flat_map` gives the items of the first inner iterator that its function
answers, then the items of the next one, and so on. The function makes each inner iterator
from one item of the receiver, and the state keeps it after the call. So the inner iterator
must be OWNED (ITER Q2): a function that answers a lent iterator (`xs.iter()` of a captured
list) is [CE2411](../error-catalog.md#ce2411) in the function, because that iterator
borrows storage of the function. Its items are OWNED too. An owned inner iterator can lend
its items from storage that it owns (`words(n).iter()` over the `string[]` that `words`
answers is `Iterator@(peek string)`). That storage is in the state of the `flat_map`, not
in the owners of the receiver, and `flat_map` drops the inner iterator when it ends. The
item of a lent iterator borrows only its owners (ruling 12), so an item of that inner
iterator could live after its storage. Thus a function that answers an inner iterator with
a `peek` part of an owning type is [CE2129](../error-catalog.md#ce2129), and the help is
`.clone_each()` at the end of the function. For a plain item the two modes are one type
(ruling 9), so `|i32 x| from([x, x * 10]).iter()` is legal. The item mode of the result is
then OWNED in all cases, and a `next()` answer of a `flat_map` borrows nothing: it stays
good after a later `next()` moves on to the next inner iterator. A function that answers no
iterator holds no `U`: [CE2063](../error-catalog.md#ce2063), as for `zip`.

**`collect` and `partition` over a borrowed item.** There is no `List@(peek T)`, and the
compiler inserts no deep copy. So `collect` and `partition` over an item with a `peek` part
of an owning type are [CE2129](../error-catalog.md#ce2129), with the help
`.clone_each().collect()`. Over a plain item they are legal. In a template `T` is opaque and
may own, so the check holds where the template is written.

**The borrow.** Each adapter takes its receiver with `nom self`. A built-in adapter accepts
a LENT iterator as its receiver, and `zip` and `chain` accept one as their argument
(`take_lent_iterator`, `semantics/passes/borrow/iterators.py`): a `let` that held it is
spent, as `f(nom it)` spends a local. The result borrows the owners of each lent input, so
`zip` or `chain` of two lent iterators borrows both: a change of the owner of the second
side while the result lives is [CE2412](../error-catalog.md#ce2412). The result borrows the
temporaries of its inputs too: a `let` of `words(make()).skip(1)` is
[CE2444](../error-catalog.md#ce2444) (#1645, `borrow-model.md` §10h). The `init` of `fold` is
no such position: `fold` can give it back as its answer, which is an owned value. So a lent
iterator there is [CE2411](../error-catalog.md#ce2411) (#1653), and an iterator that owns its
storage is legal. At a `nom T` parameter of a program it is
[CE2449](../error-catalog.md#ce2449) (ruling 10). A user function takes
a lent iterator at a `nom Iterator@(...)` parameter (ruling 10, "A lent iterator
parameter"), and it can adapt it there with these adapters. A `foreach` over a lent value
that a `let` does not hold (an adapter chain, `it.clone()`) freezes its owners for the
whole loop, as a direct walk freezes its container.

**The state.** A lazy adapter over a lent input is LENT: its state is a stack slot of the
function, as the state of its input is. Over owned inputs it is OWNED: its state is on the
heap. The borrow pass writes the answer in `OwnershipResults`. The state holds the inner iterator
and the function (`map`, `filter`, `take_while`, `flat_map`), a count (`enumerate`, `take`,
`skip`, `step_by`) or the second iterator (`zip`, `chain`), and a third field where the
adapter needs one: the items that `step_by` skips next, the stop flag of `chain` and
`take_while`, or the current inner iterator of `flat_map` (empty before the first item and
after the end of each inner iterator).
Its `next_fn` asks the inner iterator for an item and changes it. Its `drop_fn` destroys the
inner iterator, the function and the current inner iterator of `flat_map`, and frees the
state only when it is on the heap. Its `clone_fn` makes a heap state with a clone of each
held value, so the clone of a `flat_map` in the middle of an inner iterator walks alone. So
a `break` out of a `foreach` over a chain frees the whole chain: the loop destroys the
outer value, and each `drop_fn` destroys the value it holds.

**Items that are not passed on.** `map` destroys each item after its function reads it,
`filter` destroys an item that its predicate refuses, `skip` and `step_by` destroy each item
that they skip, `take_while` destroys the item that ends it, `zip` destroys a left item when
the right side ends, `flat_map` destroys each item of its receiver after its function reads
it and each inner iterator at its end, and `fold` destroys each item after its step. Each destroys only the parts
that the item OWNS (`destroy_owned_parts`, `backend/runtime/iterator_adapters.py`); a lent
part is left to its owner. A `foreach` over a tuple item whose parts have two modes binds
the item as a borrow, and gives each owned part a hidden local that the body frees.

**The consumers** run in the caller's function: a loop over `next_fn` that fills a
`List@(T)` (`collect`, `partition`) or carries the accumulator (`fold`). The consumer took
the iterator and the function, so it destroys both after the last item. `fold` gives the
accumulator and the item to its function as borrows, and destroys each accumulator that a
step replaces.

**The eager methods stay.** `xs.map(f)`, `xs.filter(p)`, `xs.fold(...)`,
`xs.enumerate()`, `xs.zip(...)` and `xs.partition(p)` on `List@(T)` and `T[]` keep their
signatures. Each is a one-line forwarder over the adapters
(`docs/design/ufcs-combinators.md`).

### 12. `it.next()` reads one item

`it.next()` reads one item of an iterator by hand. It answers `Maybe@(T)`: the next item, or
`None` at the end. It never stops the program. It calls the `next_fn` of the value one time
with its state, as one round of a value walk does, so it works on each iterator: a lent
`xs.iter()`, an owned iterator, a range, `Iterator.new` and each adapter. A parser reads one
token ahead with it, and a `foreach` can walk the rest of the same iterator.

```sushi
use <collections/iter>

fn main() i32:
    let string[] tokens = from(["let", "x", "1", "end"])
    let Iterator@(peek string) it = tokens.iter()
    let bool going = true
    while (going):
        match it.next():
            Maybe.Some(t) ->
                if (t == "let"):
                    let string name = it.next().realise("?")
                    println("bind {name} = {it.next().realise("?")}")
                else:
                    println("word {t}")
            Maybe.None -> going := false
    return 0
```

**The receiver is a `poke` place.** `next()` moves the cursor, so its row in
`ITERATOR_METHOD_SIGNATURES` takes `poke self`, and its receiver is `Inout`
(`WRITING_RECEIVER_METHODS`, `semantics/method_effects.py`). The receiver is a `let`, a
`poke` parameter, or a place under one. The iterator of `make().iter().next()` is a
temporary that the statement drops after the call: that is
**[CE2429](../error-catalog.md#ce2429)**. A plain parameter is
**[CE2422](../error-catalog.md#ce2422)**, and a `peek` parameter is
**[CE2408](../error-catalog.md#ce2408)**. A `let` that holds a lent iterator can call it,
because the write moves its own cursor (ruling 10).

**The item mode.** Over an owned item the answer is a new `Maybe@(T)`, and the caller owns
it. Over a lent item (`Iterator@(peek T)`) the answer is `Maybe@(peek T)` in effect: the
payload is a borrow of what the iterator walks, as a walk item is. There is no written
`Maybe@(peek T)`, so the typecheck pass gives the call the source row of a `peek` return,
with the receiver as its source (`next_answer`,
`semantics/passes/types/iterator_adapters.py`). The borrow pass and SLIR lowering read that
row as they read it for a method with a `peek` return (`borrow-model.md` §10h): a `let` of the
answer is a view, and the answer cannot leave the function as an owned value
(**[CE2411](../error-catalog.md#ce2411)**).

**What the item borrows.** The item is in the storage that the iterator walks
(the call arm of `loans_of`, `semantics/passes/borrow/loans.py`):

- Over a LENT iterator that owns no storage, the item borrows the owners of the
  iterator, not the iterator. A
  change of an owner while the item lives is **[CE2412](../error-catalog.md#ce2412)**. A
  later `next()` and a walk of the iterator keep the item, because they change the cursor
  and not the storage of the owners. So two calls in one statement are legal
  (`"{it.next().realise("-")} {it.next().realise("-")}"`). In SLIR the view of the answer
  is in a region over the owners of the region of the `let` (`view_of_item`,
  `semantics/slir/lower_views.py`), not over the iterator.
- Over any other iterator (an owned one, a `poke` parameter, and a lent iterator that can
  have an owned source anywhere in its adapter tree, as a `chain` or a `zip` of a lent and an
  owned iterator), the item borrows the iterator, because the iterator owns that storage or
  can be rebound. The item of a lent iterator also borrows its owners. A later `next()`, a
  rebind, a move and a walk of the iterator while the item lives are
  **[CE2412](../error-catalog.md#ce2412)**. One walk is legal: a `foreach` over the name of a
  lent iterator that can have an owned source, because it moves the cursor only and frees nothing. In one statement the call keeps the exclusive
  borrow of the iterator to the end of the statement, as a `poke self` call does, so a
  second `next()` in that statement is **[CE2403](../error-catalog.md#ce2403)**.

The caller of a function can give an iterator that owns its storage, and the function cannot
see it. So these iterators can own storage, and an item of them borrows them (#1641):

- a clone of an iterator parameter, of a view of it or of `self`, and an adapter over that
  clone: the clone owns a copy of the storage;
- a `let` or an adapter that takes a `nom` parameter: it holds the storage of the parameter. The
  item of the `nom` parameter itself borrows the parameter, which is its owner;
- the answer of a `peek` function whose source is an iterator that can own storage: the answer
  can be a clone of a source, or the iterator of a `nom` argument.

A clone of an iterator that the function made over storage that it only borrows
(`text.split_whitespace().clone()`) owns no storage, so its item borrows the owners only. To keep
an item after its iterator, use `s.clone()`.

For a `let`, the pass reads the value that the `let` was bound to. No store changes that answer:
a rebind of a lent `let`, a store through a view of it, and a store in the callee of
`rebind(poke c)` refuse an iterator that can own storage (CE2426, ruling 10).

One predicate decides between the two cases (`item_borrows_iterator`,
`semantics/passes/borrow/loans.py`). The borrow pass writes its answer for each call
in the item view row, and SLIR lowering reads that row (`view_of_item`).

**A `peek` return of an iterator that owns storage.** The caller knows only the arguments
that it gave, so it cannot see an owned iterator that the body adds. Thus a `peek` function
may answer an iterator only if no source in its adapter tree owns storage, except the iterator
of a parameter: `return xs.iter().chain(nom make().iter())` is
**[CE2443](../error-catalog.md#ce2443)** in the body (#1439). `return it.clone()` of a
parameter is legal, and so is `return it.take(2)` of a `nom` parameter (a borrowed one gives
`it.clone().take(2)`). A view of the whole parameter is another name for it, so with
`let peek Iterator@(i32) y = it`, `return y.clone()` is legal too (#1647). The caller decides from its argument if an item borrows the answer.
The same predicate decides (`holds_owned_storage`, in `_why_not_a_view`,
`semantics/passes/borrow/borrowed_returns.py`). The check is in the body, so a `.slib`
records nothing more: its consumer compiles the source of the function and gets the same
check. The escapes: give the owned source as a source parameter, or drop `peek` and answer
an owned iterator (`xs.clone().iter().chain(nom make().iter())`), whose item then borrows the
iterator. The rule for a
LENT iterator with no owned source holds because each of its items is in the storage of
the owners. `flat_map` keeps each inner iterator in its state and drops it at its end, so
its items are owned (ruling 11).

**A `peek` return of an item.** The function frees its own iterators, so an item in storage
that such an iterator can own cannot leave: `foreach(w in it.clone()): return w` and the item
of `it.clone().next()` are **[CE2443](../error-catalog.md#ce2443)** (#1641).

An item of a `nom` parameter can leave, because the caller knows what it gave (#1644). The
function drops the parameter at its return, with the storage that the iterator owns. So the
caller decides:

- The argument is a lent iterator that owns no storage: the answer borrows the owners of the
  iterator, and it is legal as each other borrowed answer is (`borrow-model.md` §10h).
- The argument can own storage (`holds_owned_storage`): the storage is gone when the call
  returns. The call is **[CE2444](../error-catalog.md#ce2444)**, for a `let` of the answer and for
  a use in the same statement. A string literal is storage that the program keeps, so
  `f(nom "a b".split(" "))` is legal.

An iterator that lends no part of an item (a range) gives the answer nothing to view, so it is
legal beside another source. In a function that returns such an item, each `nom` iterator
parameter only borrows, because each call refuses an argument that can own storage. So the
function can give the parameter, or a clone of it, to another such function and read the answer.
In a function that returns anything else (a number, an owned value, an iterator), the parameter
can own storage, and that use is CE2444. A clone of a view of an iterator that owns no storage
owns none too (`names_without_storage`).

A template has the error of each of its copies (`_only_borrows`). In a copy with a plain `T`,
the answer `peek Box@(T)` owns nothing, and a call of that copy accepts an iterator with storage
of its own. So in the template a use of an item is legal only when there is nothing to view in
such a copy: the item, or the answer of the inner call, is plain there too. With the answer
`peek Box@(T)`, an item `peek T` or `peek Box@(T)` is legal, and an item `peek string` is CE2444.

**A tuple item with two modes.** An item that lends one part and owns a resource in another
part (a `zip` of a lent iterator and a `map`) would need `Maybe@((peek string, string))`.
One `Maybe@(T)` cannot both own and lend, so that call is
**[CE2419](../error-catalog.md#ce2419)**: clone each item first with `.clone_each()`. A part
that owns nothing does not count, so `Iterator@((peek string, i32))` answers a borrowed
`Maybe`.

**In a walk of the same iterator.** The body of a walk in place (ruling 6) can call `next()`
on the walked iterator: each call moves the cursor, so the walk and the body take turns. The
item of the round borrows the walked iterator too, so the item ends at that call: a use of
the item after the call, or after a rebind of the iterator, is
**[CE2412](../error-catalog.md#ce2412)**.

**The backend.** SLIR lowering makes one call of the `next` row of the iterator family,
with the receiver `Inout`. The backend loads the value and calls its `next_fn` with its
state (`emit_next`, `backend/runtime/iterators.py`).

### 13. `extend@(T) Iterator@(T)` is a legal target

A program can extend an iterator: a user consumer gets the method form (`it.sum()`).
`use <collections/iter>` is necessary, because the target writes the name
(**[CE2001](../error-catalog.md#ce2001)** without it).

```sushi
use <collections/iter>

extend Iterator@(i64) sum(nom self) i64:
    let i64 total = 0
    foreach(x in self):
        total := total + x
    return total

extend@(T) Iterator@(T) count_all(nom self) i64:
    let i64 n = 0
    foreach(_ in self):
        n := n + 1
    return n

extend@(T) Iterator@(T) advance(poke self) bool:
    return self.next().is_some()

fn main() i32:
    let i64[] xs = from([1, 2, 3])
    println(xs.iter().sum())            # 6: a lent receiver
    let Iterator@(i64) r = 0..5
    println(r.sum())                    # 10: an owned receiver
    let string[] names = from(["a", "b"])
    println(names.iter().count_all())   # 2
    let Iterator@(peek string) it = names.iter()
    println(it.advance())               # true
    return 0
```

**The two targets.** A name that the `extend@(...)` list declares, as the item
(`extend@(T) Iterator@(T)`, `extend@(T: Display) Iterator@(T)`), makes a TEMPLATE. It applies
to every iterator, in each item mode, and `T` is the VALUE type of the item, as in the
signature of a built-in adapter (ruling 11). A `peek` on the name keeps its mode:
`extend@(T) Iterator@(peek T)` is a template too, by the same rule as every template target
(`method-resolution.md`, ruling #1442). A name that is neither declared in the list nor a
type is CE2001: `extend Iterator@(peek Strnig)` is a misspelling and not a template. It applies only to an iterator that lends its
items. An item that owns nothing has one type in each mode, so
`Iterator@(peek T)` takes `Iterator@(i64)` too, and it does not take the owned strings of
`clone_each()` ([CE2008](../error-catalog.md#ce2008) at the call). The
copy of the template for a receiver has the receiver's own type as its `self`, the item
mode included, so over `Iterator@(peek string)` a walk of `self` borrows each item. A
written `Iterator@(T)` in the body or the signature has owned items, because `T` is the value
type: `let Iterator@(T) c = self.clone_each()` and a parameter `nom Iterator@(T) other` hold
owned items in each copy. A binding of `self` is the one exception: `let peek Iterator@(T) c =
self` has the type of `self`, its item mode included (#1657). A place that gives `self` to
another written `Iterator@(T)` (a generic function with an `Iterator@(U)` parameter, a
function value) fails only in the copy for a receiver that lends its items:
[CE2136](../error-catalog.md#ce2136). A call
cuts the copy, as a call cuts the copy of an `extend@(T) T[]` template: the templates are filed
under the base key `$iterator`. Any other item names one iterator type, its mode included:
`extend Iterator@(i64)` applies to `Iterator@(i64)`, and `extend Iterator@(peek string)` to
`Iterator@(peek string)` and not to `Iterator@(string)`. The key of a concrete target is that
type in its one form (ruling 9), by the same `settle` that a template's mode reads:
`Iterator@(peek i64)` is `Iterator@(i64)`, so it applies to a lent and to an owned iterator of
`i64`, and a method of one name on each spelling in one unit is
[CE0101](../error-catalog.md#ce0101). A tuple item and a generic instance name the interned
type: `extend Iterator@((i64, i32))` applies to the iterator of `enumerate()` over an `i32`
iterator, and `extend Iterator@(Maybe@(i32))` to an iterator of `Maybe@(i32)`. The collect
pass reads the target, and files the method under its settled key after `derive`, because
an instance in the item exists only after `monomorphize` (#1431). A template and a concrete
target of one name in one unit are [CE0101](../error-catalog.md#ce0101), as for an array
target.

**The receiver.** A `nom self` receiver follows the rule of a lent iterator parameter
(ruling 10): it can hold a lent iterator. The caller gives `xs.iter()`, a `let` that holds a
lent iterator (the `let` is spent), a lent adapter chain or an owned iterator; each link of a
lent chain moves its state to the heap, and the owners are held for the call
(the errors for an argument that changes, moves or takes one are those of ruling 10). The body can walk
`self`, adapt it and give it on to a lent position. Every other escape of `self` is
[CE2411](../error-catalog.md#ce2411): a store in a field, a return as an owned value, a push
into a container and a capture. A `poke self` receiver is a `poke` place, so the body can
call `self.next()` (ruling 12) and the caller walks on from where the method stopped. A
plain or a `peek` receiver borrows the iterator, and it cannot move the cursor.

**A parameter of type `T`.** `T` of `extend@(T) Iterator@(T)` is the value type of the item,
and it is a type parameter of the method. So a parameter of the method that is written as `T`
binds a type parameter, and a lent iterator there is [CE2449](../error-catalog.md#ce2449)
(ruling 10). The receiver is written as `Iterator@(T)`, so it knows that its value borrows,
and it takes a lent iterator.

**No static.** `Iterator.name()` reaches only the built-in statics of the iterator
(`Iterator.new`), so a static on an iterator target could never be called:
`extend@(T) Iterator@(T) static make()` and `extend Iterator@(i64) static make()` are
**[CE2104](../error-catalog.md#ce2104)**, as a static on an array target is.

**Built-ins first.** A built-in method answers each call first (method-resolution.md), so
an extension named `next`, `clone` or an adapter name is
[CE2097](../error-catalog.md#ce2097). A template is judged where it is written, with no call,
and so is a method-generic extension on a concrete target (`extend Iterator@(i64) next@(U)`).
An iterator is no target of a perk implementation, so the help of that CE2097 does not name
one.

**No perk implementation.** An iterator is a target of an extension method, but not of a
perk implementation (#1515, ruling of 2026-12-11). `extend@(T) Iterator@(T) with P` and
`extend Iterator@(i64) with P` are **[CE4025](../error-catalog.md#ce4025)** at the target,
with a help that writes the method as an extension method. The implementation is refused
whole, so a call of one of its methods on that iterator adds no second error. Before #1515
the target was CE2001 "unknown type 'Iterator'", also with `use <collections/iter>`: the
reader of a perk-implementation target did not know `Iterator@(...)`. The reader is now
`parse_method_target`, as for an extension method, and the collect pass refuses the
iterator target (`_reject_iterator_target`, `passes/collect/perks.py`).

## A `File` has no line loop

**A `File` has no line loop**, and that is a decision rather than an omission: an
unbuffered handle yielding lines is one system call per line, which is the cost the buffer
exists to remove. `File.readln()` stays as the one-line unbuffered read.

## Where the pieces live

| piece | file |
|---|---|
| the `??` binder's desugar, and the `_` binder | `semantics/ast_builder/statements/loops.py` |
| the protocol's resolution, and the call it builds | `protocol_item_type`, `semantics/passes/types/statements.py`; `next_call`, `semantics/passes/types/visit/iterator_methods.py` |
| the method ladder it resolves through | `resolve_method`, `semantics/passes/types/calls/methods.py` |
| the loop arm | SHIR-to-SLIR lowering of the `Loop` (`docs/design/ir.md` 8.9) |
| `Lines@(R)` and `lines()` | `sushi_stdlib/src_sushi/io/buf.sushi` |
| the written `Iterator@(...)` and its item mode | `semantics/ast_builder/types/iterators.py` |
| the item mode: the written item, the manifest string, one type for a plain item | `semantics/generics/iterators.py` |
| the plain-item rule in the typecheck pass | `settle_item_modes`, `semantics/passes/types/utils.py` |
| the plain-item rule where an instance is interned | `settle_in_tables` over `EnumTable.item_owner`, `semantics/generics/iterators.py` |
| the reserved name | `_compiler_type_names`, `semantics/passes/collect/utils.py` |
| the choice of the walk (direct, or a value) | `check_iterator_walk`, `semantics/passes/types/visit/walks.py` |
| the range value | `check_range`, `semantics/passes/types/visit/ranges.py` |
| `Iterator.new` | `check_iterator_new`, `semantics/passes/types/visit/iterator_methods.py`; `emit_new_iterator`, `backend/runtime/iterators.py` |
| the lent and the owned iterator in the borrow pass | `semantics/passes/borrow/iterators.py` |
| a parameter that takes a lent iterator | `holds_lent_iterator`, `semantics/lent_iterator_params.py`; the callee side is `declare_lent_iterator_param`, `semantics/passes/borrow/iterators.py` |
| the value, the state and the three functions of each source | `backend/runtime/iterators.py` |
| the producers over a text: their rows, the owners and the delimiter, the SLIR row | `TEXT_ITERATORS`, `semantics/generics/iterators.py`; the `INLINE_SPECS` rows of `<collections/strings>`; `_producer_owners`, `semantics/passes/borrow/loans.py`; `IterText`, `semantics/slir/rvalues.py`; `emit_text_iterator`, `backend/runtime/iterators.py` |
| the HashMap cursor | `bucket_source`, `backend/generics/hashmap/methods/iterators.py` |
| the walk of a value | SHIR-to-SLIR lowering of the `Loop`, with the C3 group |
| the adapter signatures and the item mode of `enumerate` and `zip` | `ITERATOR_METHOD_SIGNATURES`, `enumerated`, `zipped`, `semantics/generics/iterators.py` |
| `it.next()`: its row, the item mode of its answer, its receiver | the `next` row of `ITERATOR_METHOD_SIGNATURES` and `next_lends`, `semantics/generics/iterators.py`; `next_answer`, `semantics/passes/types/iterator_adapters.py`; `WRITING_RECEIVER_METHODS`, `semantics/method_effects.py` |
| what the item of `it.next()` borrows | the call arm of `loans_of`, and the predicates `item_borrows_iterator` and `holds_owned_storage`, `semantics/passes/borrow/loans.py` |
| the call of `it.next()` in the backend | `emit_iterator_method`, `backend/slir/iterators.py`; `emit_next`, `backend/runtime/iterators.py` |
| an `extend Iterator@(...)` target: the read, the classification, the collection | `parse_method_target`, `semantics/ast_builder/types/generics.py`; `classify_iterator_extension_target` and `ITERATOR_BASE_KEY`, `semantics/generics/extension_targets.py`; `_collect_element_extension`, `semantics/passes/collect/functions.py` |
| the key of a concrete `Iterator@(...)` target: the interned item in its one form | `file_iterator_extensions`, `semantics/passes/collect/functions.py`; `_file_iterator_extensions`, `semantics/semantic_analyzer.py` |
| the copy of an `Iterator@(T)` template at the call | `instantiate_array_extension`, `semantics/passes/types/calls/methods.py` (the one rung of `T[]` and `Iterator@(T)`) |
| the lent `nom self` receiver, and the owners held for the call | `_lent_receiver`, `semantics/passes/borrow/calls.py`; `hold_owners_for_the_call`, `semantics/passes/borrow/iterators.py` |
| the result of an adapter, and CE2129 | `adapter_result`, `semantics/passes/types/iterator_adapters.py` |
| the count of `take`, `skip` and `step_by`, CE2131, and the parameter of `chain` | `COUNTED_ADAPTERS`, `semantics/generics/iterators.py`; `index_arguments`, `semantics/passes/types/arrays.py`; `reject_constant_step` and `chain_instance`, `semantics/passes/types/iterator_adapters.py` |
| the answer of the function of `flat_map`, and its owned items (CE2129) | `flat_map_instance` and `_flat_items`, `semantics/passes/types/iterator_adapters.py` |
| an adapter that takes a lent iterator | `take_lent_iterator`, `semantics/passes/borrow/iterators.py` |
| the state and the three functions of each adapter, and the consumers | `backend/runtime/iterator_adapters.py` |

## See also

- [Language Reference](../language-reference.md) — For-Each Loops, the normative surface
- [io/buf](../stdlib/io/buf.md) — `Lines@(R)`, `next()`, and the buffered layer under it
- [Error Handling](../error-handling.md) — `??` in every position it is legal
- [Method Resolution](method-resolution.md) — the ladder `next()` resolves through
