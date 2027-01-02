# Slices: a borrowed view of a part of an array

Status: BUILT (#1226, phase 5 of the epic #1230). The rulings are David's (2026-10-10 and
2026-10-11) and are settled.

```sushi
fn send(u8[] bytes) i32:
    return bytes.len() as i32

fn main() i32:
    let u8[] data = from([1, 2, 3, 4, 5, 6])
    let u8[] head = data[0..4]       # a view of data[0], data[1], data[2], data[3]
    println(send(head))              # the call reads the bytes of `data`; nothing is copied
    return 0
```

## 1. The problem

Before the slice, the stdlib copied a part of an array to give it to a function that only
reads it. `send_all` in `<net/tcp>` copied the rest of the buffer after each partial send,
which is quadratic in the length when the peer takes small parts. The zlib decoder copied
the body of a stream and two lists of code lengths. `.s()` and `.ss()` are copies, and
there was no other spelling.

## 2. The rulings

| # | Ruling |
|---|---|
| **S1** | The spelling is `data[a..b]`, `data[a..=b]` and the open slice `data[a..]`, whose end is `len()`. A range in an index position is a slice. A range with no end is legal only in the index of `[]`: `data[a..=]` and `foreach(i in 5..)` are parse errors (CE6001). The index is a position of a range, beside a `foreach` iterable, an array-literal element and a value where `Iterator@(i32)` is expected. `.s()` and `.ss()` stay: they are the copies |
| **S2** | Outside `0 <= a <= b <= len()` is a run-time trap. The open slice checks only `0 <= a <= len()`. This is the rule of `arr[i]`, not the clamp rule of `.s()` and `.ss()`. `a == b` is an empty view. A range whose readable bounds go down is CE2125, as in every other range position |
| **S3** | The receivers are `T[]`, `T[N]`, `List@(T)` and `string`. The value of an array is a `T[]` from index 0, and the value of a string is a `string` (S6) |
| **S4** | A slice is read-only. It is not a `poke` view: a callee could `push` on a `poke T[]` and move the storage that an interior pointer points into. A writable view needs its own no-growth rule, and that is not in this design |
| **S5** | A slice does not escape. It cannot be returned, stored in a field or a container, captured, or given with `nom`. One exception: a function or a method with a borrowed return (`peek T`, #1229) returns a slice of a SOURCE of it (`return xs[a..b]`), and the caller's answer is a let-borrow of the owners of the source arguments (`borrow-model.md` §10h) |
| **S6** | A string slice `s[a..b]` is a borrowed `string` view, not a new type (ruling Q4a, 2026-12-04). The bounds are CHARACTER indexes, and the check of S2 compares them with the count of characters. The value is `{data + a', b' - a', owned = 0, ascii}`, where `a'` and `b'` are the byte offsets of the characters `a` and `b`, and `ascii` is the ASCII bit of `s`. A slice cuts at a character boundary, so it needs no boundary trap. Rules S4, S5 and S8 hold as for a `T[]` slice. A slice of a string literal is legal in a `let`: the literal lives for the whole program. `.clone()` is the copy that owns. An index `s[i]` uses the same `CharRange` as the slice `s[i..i+1]`, and its check is RE2020 against the count of characters, but it answers a `char`, not a view (2026-12-06; ruling Q4b gave a view before). A `char` is a plain value, so the rules of a view do not apply to it. For raw bytes, `s.as_bytes()` (#1359) returns a borrowed read-only `u8[]` view over the string buffer under the same rules (`s.as_bytes()[a..b]` slices it with no copy) |
| **S7** | The `dont_panic` marker removes the bounds check of an element access `[]` (D2 of [dont_panic](dont-panic.md)), and NOT the range check of a slice. A bad slice is a descriptor with a wrong length that leaves the marked body, and every callee checks against that length, so the undefined behaviour would reach code that is not marked (against D6). The check runs once, when the slice is made, not in the inner loop |
| **S8** | A slice of a temporary lives for one statement. `send(make()[0..4])` is legal: the temporary lives until the end of the statement. `let u8[] h = make()[0..4]` is an error, because the array is freed at the end of the statement. A slice never copies, in any position. An element index of a temporary `T[]` is different: `let i32 n = make()[1]` reads the one element out, and that stays legal. An index of a temporary STRING also reads a value out: `let char c = make()[0]` is legal. Only the slice of a temporary string stays an error (`let string v = make()[0..2]`, CE2437). A literal root stays legal |
| **S9** | A `let` of a view (a slice, a string slice, a `s.as_bytes()` view) can be rebound to a view whose owners are the same owners or a part of them (ruling Q4c, 2026-12-04): `rest := rest[1..rest.len()]`. The new value is a slice, the view of a receiver (`answers_view`) or the answer of a call with a `peek` return that views no temporary (`v := v.trim_chars("x")`). A slice or a view call can read a part of that answer too (`w := inner(peek g).c[1..]`, #1728), as it can read a part of a place; the part with no slice (`w := inner(peek g).c`) is no such value. No call that the view reads through takes its receiver or an argument by `poke`; an argument that the answer does not view can change another local (`v := v.sleft(step(poke pos))`). The owners of the new value, without the local itself, are owners of the local. The owner set of the local does not change: it never grows, and the owners stay frozen while the local lives (CE2412). A rebind to a view of another owner, to a value that is no view, and of a lent iterator stay CE2426 |

**The value.** A slice is a BORROWED `T[]`, not a new type. Its descriptor is
`{b - a, b - a, data + a}`, the `{i64 len, i64 cap, T* data}` layout of every `T[]`
([array representation](array-representation.md)). An index read is already a borrow, so
a `let` of a slice is a let-borrow: the owner is frozen while the slice lives, and a
consuming use and a write through the slice are refused. No lifetimes are necessary.

**The lend.** A whole `List@(T)` is also lent as a `T[]`. This needs no slice syntax (3.4).

**Ruled out.** The Go model, where a slice shares the array with no check, and the Swift
model, copy-on-write with a reference count. Sushi frees an array at scope exit and has no
reference count.

## 3. Semantics

### 3.1 Where a slice is legal

A slice is legal in every position that reads a `T[]`: a plain argument and a `peek`
argument, a `let`, a receiver of a method that does not change the array (`len`, `get`,
`contains`, `iter`, `clone`, `hash`), the source of a bulk copy (`out.extend(data[a..b])`),
an interpolation hole, and the array of another index or slice (`data[1..4][0]`,
`data[1..4][1..3]`). A slice of a slice views the storage of the first array.

### 3.2 What is refused, and with which code

| Fault | Code |
|---|---|
| A write through a slice: an element write, a method that changes the array (`push`, `sort`), a `poke` argument, a `poke` item of a `foreach`, a rebind of a `let` of a slice to a value that is not a view of a part of its owners (S9) | CE2426 |
| A `nom` argument, a `return` from an owned return, a constructor field, a container insert, a capture | CE2411 |
| A `return` of a slice of a local, of a temporary or of a parameter that is not a source, from a `peek` return | CE2443 |
| A `return` of a slice of a `T[N]` that is inline in a copy, from a `peek` return: the copy of a plain parameter, of a `let`, of a bare binder or of a temporary is in the stack frame of the function (#1649, `borrow-model.md` §10h) | CE2443 |
| A change of the array while a `let` of a slice of it lives | CE2412 |
| A bound that changes the owner of the sliced view, or takes it with `nom` (`v[0..f(poke s)]` for a view `v` of `s`): the slice is made after its bounds | CE2412 |
| A new value of a rebind (S9) that changes an owner of the view while a read of the OLD view can come after the change. The rebound view reads only its new place, so a change of the old owner that no later read of the old view reaches is legal: `v := g.b.sleft(f(poke g.a))` for a view `v` of `g.a`, with a use of `v` after it, is legal (#1616) | CE2412 |
| A `poke` of the array and a slice of it in one call | CE2407 |
| A bulk copy into the array from a slice of the same array (`data.extend(data[0..2])`) | CE2430 |
| A `let` of a slice of a temporary (a slice of a string literal is legal) | CE2437 |
| A `let peek` or a `let poke` of a slice: a slice is a value, not a place | CE2404 |
| A bound that is not an integer (any width and sign is legal), or a typed bound of another type than the other bound | CE2121 |
| Readable bounds that go down (`data[3..1]`) | CE2125 |
| A range with no end outside the index of `[]` (`foreach(i in 5..)`), and an inclusive range with no end (`data[1..=]`) | CE6001 |
| A slice with a reversed range (`data[(0..3).rev()]`) | CE2122 |
| A range outside `0 <= a <= b <= len()` at run time | RE2028 |

### 3.3 The run-time check

The check is `0 <= a <= b <= len()`. The end is exclusive: `data[a..=b]` checks `b + 1`.
Two unsigned compares hold it: `end <= len()` holds the end in `[0, len()]`, and then
`start <= end` holds the start in `[0, end]`. An inclusive end below 0 or at the `i64`
maximum has no exclusive end: `-1 + 1` is `0`, and the maximum plus one wraps. So for an
inclusive end the check `0 <= b < i64::MAX` comes first (#1427). A `u64` end above the
`i64` maximum widens to the maximum, so it fails here too.

RE2028 prints the bounds as written, with the operator of the range, and the length
(ruling of David, 2026-12-08): `data[1..=3]` on an array of size 3 prints
`slice 1..=3 is out of bounds for a length of 3`, and `data[0..=-1]` prints
`slice 0..=-1 is out of bounds for a length of 3`. The operator is a string operand of the
trap (`%.*s`). On a string, the bounds and the length are character counts: `"čaj"[1..5]`
prints `slice 1..5 is out of bounds for a length of 3`. Until #1390 the text said
`for an array of size`. The open slice `data[a..]` has one compare, `a <= len()` as
unsigned values, and its message gives the length as the end: `data[4..]` on an array of
size 3 prints `slice 4..3 is out of bounds for a length of 3`.

### 3.4 The lend of a `List@(T)` as a `T[]`

A `List@(T)` is lent whole as a `T[]` in two positions:

- at a plain or a `peek` parameter of the type `T[]`;
- at the plain or `peek` receiver of a `T[]` method (a built-in method or an extension),
  after the `List` methods. A method of the `List` with the name wins
  (`method-resolution.md`, row 4).

The lend has these limits:

- It is never at a `nom` or a `poke` parameter or receiver: the callee could free the
  `List` or grow it. A parameter is CE2006 and a receiver is CE2134, and the help of each
  gives this rule.
- It is never across element types: a `List@(i32)` is not lent as an `i64[]`.
- A lent `List` is a borrow, as a slice is: CE2411, CE2412 and CE2426 hold.

A `List@(T)` and a `T[]` have the same layout, `{len, cap, data}`
([array representation](array-representation.md)), so the lend copies no element. The
typecheck pass records the lend as a row of `TypeckResults`. SLIR lowering reads that row
and makes a whole-list view that owns nothing (`ir.md` 7.3, `semantics/list_lend.py`).
The combinators of `<collections/iter>` use the lend: each one has one body, on `T[]`, and
a `List@(T)` reaches it as an argument and as a receiver.

## 4. Build choices

- **The node.** In the AST, a slice is an `IndexAccess` whose index is a `RangeExpr`, and
  `IndexAccess.is_slice` is the one predicate. Lowering makes it the SHIR node `Slice`
  (`lower_index`, `semantics/shir/lower_aggregates.py`), with the two bounds and the
  `inclusive` flag. The grammar gives an open slice only in the `index` rule
  (`"[" shift RANGE "]"`), and its `RangeExpr` and its `Slice` have no end (`end = None`).
  Each stage has one arm for the missing end; there is no second path. Every walk that
  reads a place (`walk_place`, `loans.owner_of`) sees a `Slice` as a read through the owner
  of its array.
- **The type.** The typecheck arm `check_slice` (`passes/types/visit/arrays.py`) checks each bound as an index position, of any integer type (CE2121), refuses bounds
  that the compiler can read and that go down (CE2125), and answers `T[]` in the type row
  of the node. A string base answers `string`. A `List@(T)` base answers `T[]` with the
  element type of the instance (`parse_list_types`, `semantics/generics/list.py`). An
  element read `xs[i]` on a `List@(T)` stays CE2114. SHIR lowering
  makes a slice the node `Slice`, with its two bounds and no range value, so a slice in a
  generic argument solves its type.
- **The borrow pass.** `source_provenance` answers BORROWED for a slice, and its row is
  `REJECT`: a consuming use is CE2411, and a `let` of it is a `let`-borrow of the owner of
  its array. `bind` refuses a `let` of a slice of a temporary with CE2437
  (`reject_part_of_temporary`, `passes/borrow/consume.py`): the end of the owner walk
  (`read_walk`, `passes/borrow/loans.py`) is a temporary. A string literal is static
  storage, as a local, a constant and a `var` are, so a `let` of a slice of it is legal.
  The answer of a function that returns `peek` is a view of its arguments, so a `let` of
  a slice or a part of it is legal (`first(peek s)[0..6]`, `s.trim_matches(" ").trim()`).
  `reject_readonly_write` refuses a write whose receiver crosses a slice (`readonly_view_on_path`,
  `passes/borrow/reads.py`), with CE2426, before it reads the table of read-only
  receivers. An unmarked slice argument takes a shared borrow of the owner of its array
  (`register_implicit_borrow`), so a `poke` of that array in the same call is CE2407.
  The rebind of S9 is `takes_a_smaller_view` (`passes/borrow/statements.py`): it is
  accepted before the gate of CE2426, the write of the local is a use of it (CE2412 after a
  change of an owner), and the value gets the row `REJECT` with no error, as at a `let`.
  `borrows_from` does not change. The check of a change is the check of a view on SLIR
  (`slir/borrowck/`), by liveness: the rebind writes the whole view local, so the old value
  is dead from the rebind on, and a change that the new value makes to an owner of the old
  value reaches no read. The rebound view reads only its new place. A read of the old value
  after the change (an operand of the new value that reads the view after the change) is
  CE2412. A value that has an error of its own gives that one error only.
- **The rebind in SLIR.** `rebind_view` (`semantics/slir/lower_views.py`) writes the view
  local again with a `Copy` of the new view, in a region of its own over the owners of the
  new value. The old value owns nothing, so nothing drops. The
  verifier lets a view local be written again on a path when the new value comes from a
  `Slice`, or from a call that answers a view, of the local itself or of an owner of its
  regions (`docs/design/ir.md` 8.13). The temporary view that a call with a `peek` return
  makes inside the chain is in a region over the owners of the local, not over the local
  (`view_of_sources`), so the write of the local is no change of an owner.
- **The storage of a fixed array.** A slice of a `T[N]` is an address in the storage of the
  array. The answer of a call with a `peek T[N]` return is the ADDRESS of the array, so a slice of
  it reads the real storage, and a later write of a plain element shows through the slice
  (#1711). The slice borrows the owners of the answer (#1685). The address goes into a temporary
  of the statement, and after the bounds into a hidden local of the block of the view
  (`kept_for_a_view`, `semantics/slir/lower_views.py`; `SlirLocal.by_address`). An answer with no
  place that outlives its function (a part of a plain parameter, a copy in a `let`) is a copy in
  the spare storage of that local. The payload of an `Own` in a place (`o.get().cells[1..3]`) is
  read where it is too, and the slice borrows the owner of the receiver (#1691). Any other array
  in a temporary (a field of a `peek` struct answer) is copied into the hidden local. A rebind in
  a loop writes that local in each round, so a read of the view of an earlier round after the
  write is CE2412 (`semantics/slir/borrowck/storage.py`). An array that is a place is never
  copied: when a bound can call, the lowering holds it before the bounds through an address
  local of the statement (`addressed`, `semantics/slir/lower_aggregate.py`), and the slice reads
  it there (#1690).
- **SLIR and the backend.** SLIR lowering (`view`, `semantics/slir/lower_arrays.py`) puts
  the bounds into locals of the statement, adds one to an inclusive end after the check
  `0 <= b < i64::MAX` (`_exclusive_end`, before the `CharRange` of a string), and emits the check
  `end <= len` and `start <= end` as unsigned compares, with `Trap("RE2028")` on the failing
  edge. The trap gets the start, the operator (`..` or `..=`), the end as written and the
  length. A check that the compiler can prove is left out. An open slice reads the length as
  its end and checks only `start <= len`. Then a `Slice` rvalue writes a VIEW local
  (`docs/design/ir.md` 8.7). The emitter makes the descriptor with `slice_value`
  (`backend/types/arrays/indexing.py`) through the `gep_utils` descriptor trio. A `List@(T)`
  has the layout of a `T[]`, and `array_data` reads its data pointer. On a string, ONE
  `CharRange` gives the byte offsets of the two bounds and the check (`emit_char_range`,
  `backend/string_chars.py`): with the ASCII bit the offsets are the bounds, else one
  forward scan stops at the character `end`. The failing edge alone counts the characters,
  for the length of the message. The `Slice` then reads the two byte offsets. The
  `CharRange` of an open slice has no end: its end offset is the size, with no scan, and
  only the start goes through the byte-offset entry (`emit_byte_offset`) of
  `emit_char_range`. The view clears the owned bit and keeps the ASCII bit. Each UTF-8 scan
  is a function with internal linkage that the module which calls it emits
  (`backend/runtime/text_scan.py`); a slice of an array calls none. A method receiver, a chained index and a `peek` argument read the view local as any
  other place.
- **No free.** The slice is BORROWED: a view local owns nothing, so drop placement gives
  it no drop. Nothing frees a slice.
- **`dont_panic`.** `stamp_unchecked_indexes` does not stamp a slice, and SLIR lowering
  does not read the mark for a slice. A marked body whose only `[]` is a slice removes no
  check, so the marker gets CW0004.

## 5. The tests

The fixtures are in `tests/array/slices/`, the fixtures of the string view are in
`tests/strings/view/`, and the fixtures of the open slice are in `tests/array/open_slice/`.
They cover `a..b`, `a..=b` and `a..a` on `T[]`, `T[N]` and `List@(T)`, an owning element
type (`string[]`), a plain and a `peek` argument, a slice of a temporary in one statement,
computed bounds, a slice in many reading positions, the run-time traps (an end past the
length, bounds that go down, a negative start, an inclusive end at the length), the
`dont_panic` body, and each refusal of section 3.2.

## 6. Not in this design

A writable slice, a stored view and a lazy iterator of views. A function returns a slice
through a borrowed return (`peek T`, `borrow-model.md` §10h, #1229).
