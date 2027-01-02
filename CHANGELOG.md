# Changelog

All notable changes to Sushi Lang will be documented in this file.

## [Unreleased]

### Added

- **`HashMap.get_or_insert(K key, V value)` gives the value in the map, to change it in place.**
  `let poke i32[] xs = m.get_or_insert(word, from([]))` binds the value of the key, and stores
  the default first when the key is not in the map. The call takes both arguments: for a key
  that the map holds, the map keeps its entry and the two arguments are dropped.
- **A `peek` or `poke` binder of a `match` can point into the slot that `get`, `first` or `last`
  reads.** `match m.get(key):` with `Maybe.Some(poke xs) -> xs.push(n)` changes the value in the
  `HashMap`, the `List` or the array, with one lookup and no copy. The call must be the whole
  scrutinee, on a variable or a field or an element of one; it was CE2404.
- **`sushic --explain CODE` explains a diagnostic.** It prints the message and the description
  of one CE, CW, RE or NE code, wrapped for the terminal, and compiles nothing. An unknown code
  is CE3029.
- **`SPAWN_FILE_ACTIONS_SIZE` and `POINTER_SIZE` in `<sys/platform>`.** The size of
  `posix_spawn_file_actions_t` and the size of a C pointer, in bytes.

### Changed

- **The borrow rule is checked in one place.** A use after a move, a use after a `destroy` and a
  change of an owner while a view of it is live are now checked on the lowered form of each
  function, and the view ends at its last read on each path. The rule does not change, but some
  answers do:
  - **A view is exact to the part that it reads.** A write of another field does not end it:
    `let string v = g.title.trim()`, then `g.author := x`, then `println(v)` is legal. Two
    elements of one array still overlap.
  - **A view of a whole value is another name for it**, for a `let`, a binder of a `match` or a
    `foreach`, a reference and a lent iterator. A view of a part of such a view also borrows the
    name behind it.
  - **A rebind of a view ends its old value.** `v := g.b.sleft(chs(poke g.a))` is legal when no
    later read reaches the old value of `v`.
  - **A `poke` argument ends when its call returns**, unless the answer holds it:
    `two(rebind(poke names), names[0])` is legal. An operand that owns, written before the
    `poke`, moves after it, so `show(s, change(poke s))` with `...string` stays CE2401. The
    same is true for a part of a tuple or an array literal: `(s, change(poke s))` is CE2401 now,
    and not CE2405. A built-in method that writes its receiver counts as such a `poke`:
    `(xs, xs.pop())` is CE2401, and so is `take(nom xs, xs.pop())`, which compiled before and
    gave the callee the changed array.
  - **A reference binding stays block-scoped for CE2403 and CE2407.** A second `let poke`, or a
    `let peek` beside a `let poke`, of one owner in the scope of the first binding is refused,
    also after the last use of the first, as before. A change of the owner on any path to the
    second binding ends the first binding (`if`, `else`, `match` arm, loop body). A `poke`
    argument of a call meets only a binding that is read later.
  - **A `let peek` of one field and a `let poke` of a sibling field of one owner are legal.**
    Each reference is exact to its part: `let peek string v = q.n`, then
    `let poke string w = q.m`, compiles. Before, this was CE2407. A `let peek` and a
    `let poke` of the same field, or of the owner and one of its fields, are still CE2407.
  - **A view of a part under a live `poke` reference is refused.** With `let poke P r = w.p`,
    a slice or a walk of `w.p.a` that is read later is CE2407, as `let peek string x = w.p.a[0]`
    was.
  - **One change is one CE2412**, at the call or the write that makes the change, with a note
    where each view borrows and at each read that the change reaches. A lent iterator beside a
    later `poke` of its owner is CE2412, not CE2407.
  - **An error in one body hides only the faults of that body.** The checks run on each body
    that has no error of its own and that names no declaration with an error (a called
    signature, a type, a constant or a constant that reads one, the template of a copy), after
    the body passes of the whole program, so a type error in `fn b` and a use after a move in
    `fn a` are both reported, in any order of the two. A missing `return` (CE0107) is a fault of
    its body only, so it does not hide the faults of the callers. An error of a whole-program pass (collect, resolve, finite-types,
    monomorphize and the other passes before the per-unit loop, except the docs pass) still
    stops the checks for the whole program.
- **A value that owns itself and borrows cannot bind a type parameter (CE2449).** A lent
  iterator (`names.iter()`) is refused at a parameter written as `T`, in each mode (plain,
  `peek`, `poke`, `nom`), or as `Result@(T, E)`, of a function, a method, a static and the
  target of a method. The check is at the call. Write the parameter as `Iterator@(...)`, or clone
  the container first. An iterator that owns its storage (`0..3`) is legal there. CE2448 (a
  borrowed iterator at a parameter with `T: Clone`) is removed: CE2449 covers it. A lambda in a
  copy of a template that only calls its function value is legal now.
- **The compiler emits the generated string methods in the module that calls them.** The
  stdlib has no `.bc` unit now. A module that calls none of these methods gets none of them.
  The stdlib build writes no `.bc` file and prints no `.bc` line. The format of the reuse
  record is 7: an old cache rebuilds one time. The answers do not change.
- **`contains`, `index_of` and `index_of_from` of a `u8` or an `i8` element are faster.** They
  use `memchr`, for an array, a slice and a `List@(T)`. A search for a byte at the end of 165
  bytes took 48 ns and takes 5 ns now. The answers do not change.
- **`starts_with` and `eq_range` of a `u8` or an `i8` element are faster for a long range.** They
  use `memcmp` for 8 elements or more, for an array, a slice and a `List@(T)`. A comparison of
  160 equal bytes took 49 ns and takes 4 ns now. The answers do not change.
- **`clone()` of an array of plain elements is faster at the low optimization levels.** It copies
  the elements with one `memcpy`. At the default level, a clone of 165 bytes took 60 ns and
  takes 15 ns now.
- **`upper`, `lower`, `cap`, `reverse`, `to_bytes`, `starts_with` and `ends_with` of a `string`
  are written in Sushi.** The answers do not change, and they need no import, as before. A
  program that calls one of them now compiles `<collections/strings>` as a unit, and the object
  comes from the cache of the user after the first build. `reverse` of a text that is not ASCII
  takes about 40 % less time. `upper`, `lower` and `cap` take the time of the old generated code
  at the two levels.
- **`replace`, `repeat`, `pad_left`, `pad_right` and `join` of a `string` do not scan the text for
  ASCII.** They copy the ASCII flag of their parts. For a long text whose first character
  that is not ASCII comes late, they take about 40 to 50 % less time at `--opt O2`.
- **`to_i32`, `to_i64` and `to_f64` of a `string` are written in Sushi.** The answers do not
  change, and they need no import, as before. `to_i32` and `to_i64` make no copy of the text
  now, so a call takes less than half the time at `--opt O2`.
- **A view local can be rebound to the answer of a call with a `peek` return.** `v := v.trim_chars("x")`
  was CE2426, and `v := v.trim()` was legal. Now the two are legal when each source of the call is
  a view of the owners that `v` already has.
- **The answer of a call with a `peek` return borrows only what the call reads.** A change of a
  sibling field in the same statement is legal: `p.left.grow(p.right[0].trim_chars("x"))` was
  the internal error CE0158, and `p.left.fill(p.right[0].trim_chars("x"))` was CE2412. The
  change can be in a later part of the statement too: `"{p.a.trim()} {change(poke p.b)}"` was
  CE0158. A `let` of a plain element or field of the answer
  (`let char c = s.trim_chars("x")[0]`) is a copy and borrows nothing: it was CE2412 after a
  change of `s`, and CE2444 on a temporary. So a function with a `peek` return cannot give back
  such a `let` (CE2443), as it cannot give back a `let` of a plain field of a parameter.
- **A method borrows a receiver that it only reads until the call returns, and not for the
  statement.** `Page(size: text.upper().len(), text: text)` was CE2401, and
  `page.set(page.title.upper().len())` with `poke self` and
  `println("{text.upper()} {change(poke text)}")` were CE2407. They are legal now, for a method
  of a program, of a perk and of the stdlib, as they are for a built-in method. A view of the
  receiver that the statement still reads keeps the error: `"{s.sleft(2)} {change(poke s)}"` is
  CE2412, and `both(s.sleft(2), poke s)` is CE2407. A plain argument of a function keeps its
  borrow for the statement.
- **The text of CE2444 is true for the receiver of a method.** It says "a temporary value", and
  not "a temporary argument".
- **BREAKING: the count of `sleft`, `sright`, `repeat`, `pad_left` and `pad_right` of a `string`
  is an `i64`.** A variable of another integer type was legal and is CE2006 now: write
  `s.sleft(n as i64)`. A literal needs no change. The five methods are written in Sushi, and
  they need no import, as before. A `let` of `sleft` or `sright` of a temporary string is
  CE2444 and not CE2437, and a `fill` of an array from such a view of its own element is CE2412
  and not CE2430.
- **BREAKING: `join` is a method of the parts, and not of the separator.** Write
  `parts.join(", ")` in place of `", ".join(parts)`. The old form is CE2008, `undefined function
  'string.join'`. The receiver is a `string[]`, a slice, or a `List@(string)`, and the answers do
  not change. The parts run before the separator now. `join` is written in Sushi, and it needs no
  import, as before. An own extension `join` on `string[]` is CE2097 now, and one on `string` is
  legal.
- **`contains`, `find`, `find_last`, `count` and `replace` of a `string` are written in Sushi.**
  The answers do not change, and they need no import, as before. `replace` makes one pass, and a
  search in a text with many first bytes of the needle calls `memchr` less often. At `--opt O2`,
  `find`, `contains` and `count` of a longer text take about the same time as before or less, and
  `replace` takes about 35 % less. At the default level, the first three take 1.04 to 1.3 times
  the old time. On a text of a few bytes, a call of one of the three takes 1.5 to 3 ns more at
  `--opt O2` and 3 to 4 ns more at the default level. `find_last` takes 15 to 50 % less time in
  most cases.
  `replace` of a result that is over the memory limit stops with RE2021 now. The old
  function gave a saturated size.
- **An own `strtod` or `snprintf` with a signature that is not the C one is CE5001 in more
  programs.** `<collections/strings>` declares the two C functions, and a program that calls a
  string method written in Sushi, such as `upper` or `to_i32`, now compiles that module. When
  the `unsafe external` block of the program declares one of them with another signature, write
  the correct one: `fn strtod(string s, ptr end) f64` and
  `fn snprintf(poke u8[] buf, i64 n, string fmt, ...) i32`.
- **A one-file program is optimized together with the stdlib methods that it calls.** At
  `--opt O2` and `O3`, a program that uses a stdlib module written in Sushi, with an import or
  without one, gets a link-time optimization with no flag. The link first removes the functions
  that the program does not reach. The build report then says `Linking (LTO):`. A second file of
  the program, or a source library, keeps the link of the objects.
- **`--keep-object` writes the object file of a one-file program that imports stdlib modules
  written in Sushi.** It had no effect there, and gave CW0003.

### Fixed

- **A slice of the payload of a `Result` with a plain fixed array compiles (#1729).** With
  `let Result@(i32[4], Bad) r`, `let i32[] v = r??[1..]` was an internal error (CE0158). The slice
  reads the array in `r`. A write of `r` while `v` is read later is CE2412, and so is a write of `r`
  in a bound of the slice (`r??[f(poke r)..]`), which read a copy before.
- **A view can be rebound to a slice of a part of a `peek` struct answer (#1728).** With
  `fn inner(peek G g) peek In`, `w := inner(peek g).c[1..]` was CE2426 and CE2411, and
  `let i32[] w = inner(peek g).c[1..]` compiled. A write of the part while `w` is read later is
  CE2412, as after the `let`.
- **An adapter on the iterator of the answer of a `peek` return compiles (#1715).** With
  `fn rest(peek i32[] r) peek i32[]`, the walk `rest(peek a).iter().filter(f)` was CE2411. The
  iterator reads the array of `a` where it is, as `v.iter()` does after a `let` of the answer, so
  a `let` can hold it and a `nom Iterator@(T)` parameter can take it. A change of `a` while the
  iterator lives is CE2412.
- **An adapter on the iterator of an answer of a temporary compiles (#1719).** With
  `fn bare(string[] r) peek string[]` and `fn mk() string[]`,
  `foreach(x in bare(mk()).iter().enumerate())` was CE2411, and the walk with no adapter compiled.
  The temporary lives to the end of the `foreach`, so the iterator reads it where it is. A `let` of
  such an iterator is CE2444 now, as a `let` of the answer is, and not CE2411.
- **An adapter on the iterator of a slice of a temporary compiles (#1730).** With `fn mk() string[]`,
  `foreach(x in mk()[1..].iter().enumerate())` was CE2411, and the walk with no adapter compiled.
  The iterator reads the temporary where it is, to the end of the `foreach`. A `let` of such an
  iterator is CE2444 now, and not CE2411.
- **An iterator of the answer of a `peek T[N]` function walks the real array (#1711).** With
  `fn cells(peek G g) peek i32[4]`, `cells(peek g).iter().filter(...)`, `.enumerate()` and
  `let it = cells(peek g).iter()` walked a copy, so a later `g.c[3] := 99` did not show. The
  iterator borrows `g` now: a write of the whole array while the iterator lives is CE2412, and a
  `return` of the iterator from a function with an owned return is CE2411.
- **A reference that reads through a view of `r.a` borrows `r.a`, and not the whole `r` (#1720).**
  With `let string[] q = r.a[0..]`, a write of `r.b` was CE2412 while a `peek` binder of `q.get(0)`,
  a `let peek string x = q[0]` or a `peek` item of a walk of `q` was live.
- **A slice and an iterator of the unwrapped answer of a `peek T[N] | E` call compile (#1721).** With
  `fn chan(peek G g) peek i32[4] | Bad`, `let i32[] v = chan(peek g)??[1..]`, a `peek self` method on
  `chan(peek g)??` and `chan(peek g)??.iter().filter(...)` stopped the compiler with an internal
  error. The `Result` holds the array inline, so the view reads a copy that the block keeps. A write
  of an element of the source is CE2412 while the view is read later, also in the body of
  `foreach(x in chan(peek g)??.iter())`, which compiled and walked the old values. The same is true
  for a view of an inline array in a plain struct that a `peek` call answers.
- **CE2412 for a take of a field points at the field, and its help says "move" (#1700).** With
  `let x = r.a[0]`, `eat(nom r.b)` ends `x`, because the take spends the whole `r`. The error
  was at the whole call, and the help said "assign".
- **A `peek` or `poke` binder of `r.a.get(0)` borrows `r.a`, and not the whole `r` (#1700).** A
  write of `r.b` in the arm was CE2412. It is legal, as with a bare binder.
- **A call that writes a plain part of a unit `var` is CE2412 where the write itself is (#1725).**
  With `let Sub v = g.inner`, a call of a function whose body does `g.inner.n := 42` compiled, and
  `v.n` showed the old value. A call that does `cells := [7, 7]` in the body of
  `foreach(x in cells.iter())` compiled, and the later rounds read the new array. Each is refused at
  the call now, also through more calls, a method, a function value or a `Drop` body. So is such a
  call under a `let peek` of the `var`. A call that writes one element in a walk, or a part that the
  view does not read, stays legal. So does a call after a plain read in one statement
  (`"{count} {raise()}"`, `count + raise()`): the read is a complete copy.
- **A plain hole before a call that replaces the whole `var` is legal (#1725).** `"{g.n} {renew()}"`,
  where `renew` does `g := G(2, "b")`, was CE2412, and `g.n + renew()` was legal. A `poke` of the
  `var` in a later hole stays CE2412.
- **A write of a plain part under a view of a struct is CE2412 (#1714).** `let Inner v = a.inner`
  holds its own copy of the plain inline parts of `a.inner`, so `a.inner.n := 99` and
  `a.inner.cells[1] := 98` compiled and `v` showed the old values. The write is refused while `v` is
  read later, and so is a write of the whole inline array. The same is true for the item of a
  `foreach`, a binder of a `match`, the answer of a `peek` call and a slice of an inline array of
  such a view. A write after the last read of the view stays legal, and so does a write of a plain
  element under a slice or a dynamic array, which reads the new value.
- **A write of a plain part under a view of a part of a `peek` struct answer is CE2412 (#1722).**
  With `fn inner(peek G g) peek In`, the view `inner(peek g).c[1..]` reads the copy that the call
  answers, so `g.i.c[1] := 8` compiled and the view showed the old value. The write is refused while
  the view is read later. The same is true for a `peek self` method on the part, a `foreach` over
  the part, and a `let peek` of a part of a view of a struct. A write after the last read stays
  legal, and so does a write of an element behind a `T[]` field, which the view reads.
- **A write of the whole fixed array in the body of its `foreach` is CE2412 (#1710).** With
  `i32[4] o`, `h.o := [7, 7, 7, 7]` in the body of `foreach(x in h.o.iter())` compiled, and the later
  rounds read the new array. With `string` elements the write compiled when it came after the last
  read of the item. A write of one element stays legal, and a later round reads it.
- **A write of a whole inline array under a view that a `peek` call answers is CE2412 (#1713).**
  With `fn cut(peek G g) peek i32[]` that answers `g.o[1..3]` of an `i32[4]` field, the write
  `g.o := [11, 12, 13, 14]` compiled while the view was read later. A write of one plain
  element stays legal, and the view reads the new value.
- **A view of the answer of a `peek T[N]` function reads the real array (#1711).** With
  `fn cells(peek G g) peek i32[4]`, the slice `cells(peek g)[1..]` and a `peek self` method on
  `cells(peek g)` read a copy, so a later `g.c[1] := 99` did not show through the view. The
  answer is now the address of the array, as the direct form `g.c[1..]` is. A slice out of an
  `Own` (`o.get().cells[1..3]`) reads the payload in the same way.
- **A `peek` return over a fixed array points at the array of the caller when a bound or a later
  argument is a call (#1690).** With `fn w(peek G g) peek string[]`, `return g.words[one(0)..3]`
  of a `string[4]` field answered a view of a copy in the stack frame of the function, which is
  dead after the return, and so did `return g.cells.tail(one(0))` with a `peek self` method. The
  program read wrong data or stopped with a memory fault. A bound that changes the array stays
  CE2412.
- **A `foreach` reads the walked view one time, so a rebind of the view in the body is safe
  (#1689).** With `let i32[] v = a[0..]`, a `v := v[1..]` in the body of `foreach(x in v.iter())`
  compiled, and the later rounds read after the end of the shorter view. The loop keeps the view
  of the loop entry now and walks it to its end. The same is true for `.keys()`, `.values()` and
  `.entries()` of a view of a `HashMap`, where the walk went on in the buckets of the second map.
  A change of the owner of the view in the body stays CE2412.
- **A `foreach` through an adapter reads the walked view one time too (#1712).** With
  `foreach(x in v.iter().filter(f)):` or `v.iter().enumerate()`, where `v` is a view of a fixed
  array `T[N]`, a `v := pick(peek g, 1)` in the body changed the next items. The loop now walks
  the array of the loop entry to its end, as `foreach(x in v.iter())` does. A slice
  that a rebind takes from such a view (`s := v[1..]`) reads the view itself: a rebind of `v`
  before a later read of `s` compiled and gave the items of the new array, and it is CE2412 now.
- **A rebind of a walked view is legal in three more forms.** With `let i32[] v = a[0..]`, each of
  these was CE2412 for a `v := v[1..]` in the body of the loop, and the loop walks the first view
  to its end now: an iterator in a `let` (`let Iterator@(i32) it = v.iter()`, then
  `foreach(x in it)`, #1708), `.enumerate()` over elements that own (#1716), and a pattern that
  binds a part that owns (`foreach((n, s) in v.iter())`, #1718). A change of the owner `a` stays
  CE2412.
- **A long chain of `trim()`, `tleft()` or `tright()` calls builds fast at `O2` and `O3` (#1559).**
  The build time grew much faster than the length of the chain: 80 `tleft()` calls took about 12
  seconds, and they take less than one second now.
- **The body of a method named `destroy` decides what a call ends (#1682).** A call of an own
  `destroy(poke self)` on a local ended the whole local, also when the body destroys nothing: a
  later use was CE2406. The name has no meaning now, as for each other method: the call ends the
  part that the body destroys, for a local and for a field receiver, and the other parts stay
  valid. The built-in `destroy()` of a type does not change.
- **The `drop()` of a generic type runs also when only a generic function makes the instance
  (#1681).** With `extend@(T) H@(T) with Drop`, a `let H@(T) h = H(x)` in `f@(T)` did not run
  `drop()` at the end of the scope when no other code named `H@(i32)`, and no diagnostic told it.
  The same is true of an instance that only the copy of a method or of another `drop()` names.
  Such an instance is a declared resource now: a use after a move is CE2405 and a `.clone()` is
  CE2431. A `drop()` that names a larger instance of its own type without end is CE0151; the end
  of that chain had no `drop()`. The fault lost data: a `BufWriter@(W)`, or any generic type with
  `Drop`, that only a generic function made did not run its `drop()`, so buffered output that was
  not finished was lost.
- **A `poke` borrow of a function value does not give one environment to two names (#1684).**
  After `change(poke f)`, `let poke fn(i32) -> i32 r = f` or a `poke` binder over `f`, a
  `let g = f` moves `f`, as after `f := pick(k)`, and a later use of `f` is CE2405. It compiled,
  and the program aborted when the two names freed one environment. The compiler does not see what
  the borrow stores, so the rule is the same when the callee only reads `f`: pass `f` or `peek f`
  to such a callee.
- **A deep nest or a long chain of slices compiles faster (#1668).** The check of a view looked
  at each view of the statement for each change in it, so the time grew with the square of the
  count of the views. It now looks only at the views that a change can reach.
- **A `peek` function can return a view or an iterator of a constant through a name (#1666).** A
  constant lives for the whole run, so `let peek i32[3] k = K` then `return k.iter()` or
  `return k[1..3]`, and `let i32[] k = K[1..3]` then `return k`, borrow no local and no
  temporary. The same is true for a chain of names and for a reference to a part of a constant
  (`let peek string n = TAG.name`). Each one was CE2443, with a reason that was not true.
- **A slice of the fixed array that a call with a `peek` return answers borrows the owner of the
  answer (#1685).** After `v := row(peek g)[1..3]`, a move of `g` while `v` lives is CE2412; it
  compiled when the elements own nothing. The array that the slice reads now lives as long as the
  view, also for `row(peek g).mid()` with a `peek self` method: the storage of the answer ended
  with the statement. In a loop, a read of the view of an earlier round after the next round
  stores its answer is CE2412.
- **A method with a `peek` return on the answer of a call with a `peek` return compiles when its
  argument is a call (#1685).** `let string[] w = cells(peek g).tail(one(0))`, where `tail` takes
  `peek self` and answers `self[n..]` of a `string[4]`, was the internal error CE0158.
- **A slice of a plain value out of `Own.get()` borrows the owner of the `Own` in a rebind and in
  an operand (#1691).** After `w := h.o.get().cells[1..3]`, a move of `h` or a new value of `h.o`
  while `w` lives is CE2412; it compiled when the payload owns nothing. The same is true for the
  slice in an operand: `f(h.o.get().cells[0..4], change(poke h))` is CE2412, and so is a slice
  out of `HashMap.get_or_insert()`. A `let` of such a slice was correct.
- **A view that a loop rebinds borrows the owner of each value that it can have at the head of
  the loop (#1687).** With `v := s.b[0..]` at the end of a loop body, a walk or a `match` of `v`
  in the next round reads `s.b`, so a change of `s.b` under it is CE2412. It compiled, and the
  walk read freed memory. In a template with an `expand`, it was the internal error CE0149.
- **A destructure of a function value does not give one environment to two names (#1669).** After
  `(f, n) := (pick(k), 1)` or `(f, n) := both(k)`, a `let` of `f` moves it when the part can hold
  an environment, as after `f := pick(k)`, and a later use of `f` is CE2405. It compiled, and the
  two names could free the environment two times. `let (c, d) = (pick(k), 1)` had the same fault
  when an earlier tuple of the same type held a named function. `(f, n) := (plain, 1)` in a program
  with no written type for that tuple was the internal error CE0158, and it compiles now.
  - **A loop finds an environment that reaches a name in a later round.** With `let g = f`, then
    `(f, a) := (a, pick(k))` or `f := a` and `a := pick(k)` in the body, `f` holds the environment
    from the third round, so the `let` moves `f`. It was a copy, and the program aborted.
  - **More programs with a named function are refused.** A whole tuple with a function element
    moves: after `let (p, m) = ((plain, 1), 2)`, `let (f, n) = p` takes `p`, and a
    later `p.0(1)` is CE2405. In a `match` of a tuple literal, a binder of a function element
    can hold an environment: `match (plain, 1):` with `(f, n) -> xs.push(f)` is CE2411, and with
    `(nom f, n)`, `f(1)` after `let g = f` is CE2405. Before, the answer depended on which tuple of
    that type the program made first.
- **A lent iterator in a `Result` or a `Maybe` keeps its borrow through `clone`, `realise` and
  `map_err` (#1673).** `match r.clone():` over a `Result` of a lent iterator, a walk of
  `r.realise(text.split_whitespace())` and `match view(peek text).map_err(...)` lost the borrow
  of the text: a change of `text` in the arm or in the body compiled, and the iterator read
  freed memory. Each is CE2412 now. The compiler also refuses, as an internal error, each view
  that it makes with no record of its owner.
- **A use after a call that destroys the value is refused for each form of the callee (#1664).**
  CE2406 was given only for a direct call of a free function that is not generic. A generic
  function, an extension method, a static, a perk method, `poke self`, a call in an expression
  and a call with a part as the argument compiled, and the program stopped with a segmentation
  fault. A call through a function value destroys what one function destroys whose value the
  program takes at that type, and the error names that function. A call in a generic template
  with a target that only a copy knows, for example a perk method through a constraint, is
  judged in each copy, and the error has a note at the call that asked for the copy. A function
  with the name of a function of another unit no longer gets the answer of that function, and a
  function that gives the place a new value before it returns destroys nothing.
- **A use after a `destroy` of a part is refused (#1663).** After `w.o.destroy()`, a use of
  `w.o`, or of a value that holds it (`f(w)`, `w.clone()`), is CE2406; it compiled, and the
  program stopped with a segmentation fault. The rule covers a field, a tuple element, a field
  of `self`, a payload that a `poke` binder names, and the place that a `let poke` names. A
  sibling part stays valid, and a new value makes the part valid again. A part of a value whose
  type implements `Drop` needs a new value before the scope ends, because `drop()` can read it.
  The `destroy` of an element of a container, of a value that a lambda captured, and of a part
  of a unit `var` is the new error CE2450: write a new value into the element, or take it out
  first (`match xs.pop():`). CE2406 has a note at the `destroy`.
- **A warm build refuses what a clean build refuses when a library starts to destroy its argument
  (#1665).** A reused unit of a source library was not checked again when a new version of
  another library destroyed the argument of a function that it calls. The build succeeded, and
  the program stopped with a segmentation fault. The record of the unit now holds the answers
  that its bodies read. A unit that is checked again writes a new record, so the next build
  reuses it.
- **A `let` of a part of the payload of `call()??` compiles.** `let string n = get_w()??.name`,
  `get_ww()??.inner`, `get_r()??[0].name` and a destructure of such a part were the internal
  error CE0158. The `let` holds the payload to the end of its block, as it does for `r??.name`.
  A diagnostic of the check of a view or of a move names a temporary by its source text.
- **A template with the return `T | E` compiles when `T` is a `Result` (#1654).** The copy was
  the internal error CE0149. It answers `Result@(Result@(T, E), E)`, as a concrete function can.
- **An iterator over a field of a `??` answer compiles (#1655).** A `let` of an iterator over an
  inline array field of `r??` or of a temporary was an internal error. An owning field of a
  spent payload is CE2411, and a `let` of a text iterator over one is CE2444.
- **A written `Iterator@(T)` in an iterator template takes the item mode of `self` (#1657).** A
  typed `let` of `self` in the copy for a receiver that lends its items was the internal error
  CE0149. A copy that gives such a `self` to another written `Iterator@(T)` is the new error
  CE2136.
- **The clone of a lent iterator copies what the iterator copies (#1658),** also for a `Result`
  that holds an iterator under `??`.
- **A `peek` return of an iterator over a constant is legal (#1659).** A constant is storage that
  the program keeps.
- **CE2443 for a view of a unit `var` names the variable (#1660).** The text said that the
  function frees a local.
- **A `let` of a borrowed iterator with a `nom` marker on a call is no internal error (#1661).**
- **A statement that is only a name or a place is the new error CE2135 (#1652).** `b` alone on a
  line, `p.n`, `b[0]`, `t.0` and `match n: 1 -> b` compiled, and the program freed the value two
  times. `b[0..1]` alone was the internal error CE0158. Nothing uses the value, so it is an error
  for each type, and also for a function name with no call. A line with only a parameter, written
  to stop the warning CW1001, is this error too: use the parameter, or remove it.
- **`it.fold(nom init, nom f)` does not take a borrowed iterator as `init` (#1653).** `fold` can
  give `init` back as an owned answer, so a function could return an iterator over freed text. It
  is CE2411 now. An iterator that owns its text is legal there.
- **A `peek` return cannot view the stack frame of its function (#1649).** A fixed array is inline
  in its value, so with `struct R` and its field `i32[4] a`, `fn f(R r) peek i32[]` with
  `return r.a[0..2]` compiled and gave a view of a dead copy. So did a `let` copy, a bare binder, a
  temporary, a plain `self`, a call over such a copy, and an iterator (`r.a.iter()`). Each one is
  CE2443 now. Write `peek R r`, `let peek` or `peek self`. A view of a `T[]`, a `List@(T)` or a
  `string` in a copy stays legal.
- **A view or a clone of a parameter is legal in more safe programs (#1647).** A clone of an
  iterator parameter does not freeze the parameter: a move, a `next()` or a rebind of `it` while
  `let c = it.clone()` lives, or in a `foreach` over a clone of it or of a view of it, was CE2412.
  A `peek` function can return a clone of a view of its iterator parameter (`let peek y = it`,
  `return y.clone()`), and a `let` of a part that it reads through a `let peek` or `let poke` view
  of a parameter. The two were CE2443.
- **A view of a temporary cannot outlive the temporary through an adapter or a clone (#1645).**
  `let j = words(make()).skip(1)` compiled, and the program read freed memory. So did a `let` of
  each lazy adapter, of a `.clone()`, and of the payload that `??`, `realise` or `expect` gives.
  Each one is CE2444 now. A `peek` return of a value that borrows a source and a temporary
  (`return words(a).chain(nom words(make()))`, an item of it, or a binder of a `match`) is CE2443.
- **A call that gives an iterator to a `peek T` return is the new error CE2447 (#1639).** With
  `fn same@(T)(T a) peek T:`, `same(words)` with an iterator was the internal error CE0149, and
  with a `Result` of an iterator CE0158. The error is at the call, for a function, a method and a
  static. A `T` that holds an iterator in a struct, a tuple, a `Maybe` or an array is legal.
- **A generic function can keep a clone of an iterator that owns its storage (#1650).** With
  `fn dup@(T: Clone)(T a) T:` and `return a.clone()`, each call with an iterator was the internal
  error CE0149. An owned iterator is legal now, and its clone is independent. A borrowed iterator
  at such a parameter is the new error CE2448 at the call, and a function value of the function at
  an iterator type is CE2093. `xs.fold(init, f)` with a borrowed iterator as `init` compiled, and
  its answer read freed memory; it is CE2448 too.
- **A store of an iterator that can own its storage in an iterator parameter is refused (#1643).**
  With `fn rebind(poke Iterator@(peek string) it)`, the store `it := make()` compiled, and an item
  that the caller held read freed memory. It is CE2426 now, also through a view of the parameter
  and through a `poke` view of a `let` that holds a borrowed iterator. Return the new iterator, or
  step this one with `next()`. A generic `poke T` parameter does not take a borrowed iterator
  (CE2426 at the call, CE2093 for a function value).
- **A function can return an item of its `nom` iterator parameter (#1644).** With
  `fn first(nom Iterator@(peek string) it) peek string`, most uses of `first(nom t.split(" "))`
  were the internal error CE0158. The answer borrows `t` now, and a change of `t` while the answer
  lives is CE2412. When the iterator can own its storage (`first(nom make().split(" "))`), the
  call frees that storage. So the call is CE2444, also for a use in the same statement: a `let`
  of the answer compiled, and the program read freed memory. A `let` of an answer over an iterator
  that walks a temporary (`rest(nom words(make()))`) is CE2444 too.
  A template refuses such a use when one of its copies can take an iterator that owns its storage.
- **`p??` over a view of a `Result` reads the payload through the view (#1642).** With
  `let peek Result@(string, StdError) p = r`, `p??.clone()` and the statement `p??` were the
  internal error CE0157, and so were a `let poke`, a binder of a `match`, a `foreach` or a
  destructure, a field (`h.r??`), an element (`rs[0]??`) and `o.get()??` of an `Own`. Each one
  follows the rule of a borrowed parameter now: a read is legal, and a position that takes the
  payload is CE2411. `??` over a constant or a `var` that owns was the internal error CE0000,
  and it is CE2436.
- **A clone of a view of a lent iterator borrows the owners of that iterator.** With `let j = it`
  of an iterator parameter, `return j.clone()` compiled, and the caller read freed memory. The
  same fault came through `let peek`, `let poke`, a `let` of `self`, a binder of a `match`, a
  `Result` that holds the iterator, the answer of `realise`, `expect` or `clone()` of that
  `Result`, a lent default of `realise`, and an adapter over the clone. Each one is CE2411 now,
  as `return it.clone()` is. A binder of `match (xs.iter(), 1):` freezes `xs` to its last use, so
  a change of `xs` before it is CE2412 (#1636).
- **An item of a clone of an iterator parameter borrows the clone (#1641).** With
  `let c = it.clone()`, the item of `c.next()` was readable after `drain(nom c)`, and the program
  read freed memory when the iterator of the caller owned its storage. It is CE2412 now, also for
  an adapter over the clone, a clone of `self`, and the answer of a `peek` function that gives
  back a clone of its source or its `nom` iterator. A second `next()` while the item is in use is
  CE2412, and two calls of `c.next()` in one statement are CE2403. Use the item first, or keep
  `s.clone()`. An item of such a clone that a `peek` function returns, from a `match` or from a
  `foreach`, is CE2443.
- **A `let` or an adapter can take a `nom` iterator parameter (#1641).** With `let c = it`, a
  call of `c.next()`, a walk of `c` and a return of `c` from a `peek` function were the internal
  error CE0158. A `peek` function can also return `r.clone()??` of a `Result` parameter that
  holds an iterator; it was CE2443.
- **A call that takes the same borrowed iterator two times is CE2405 (#1646).** With
  `let it = xs.iter()`, `two(nom it, nom it)`, `it.chain(nom it)` and a `nom self` method with
  `it` as its argument were the internal error CE0158. The error is at each take after the first.
- **A use of a `nom` iterator parameter that a `let` took is one error (#1638).** After
  `let j = it`, a use of `it` and then of `j` gave CE2405 and CE2412. It is CE2405 only now.
- **`r??` of a `let` that holds a lent iterator in a `Result` spends the `let` (#1636).** With
  `let r = view(peek text)`, `foreach(w in r??.clone())` and `walkw(nom r??.clone())` compiled,
  and the program freed the iterator two times. `r??` takes the iterator out of `r` now, as it
  does for each `Result` that the function owns, so a second use of `r` is CE2405, and
  `r.clone()??` keeps `r`. `foreach(w in r??)`, `f(nom r??)`, `return Result.Ok(r??)` in a `peek`
  function and `match nom r:` are legal; they were CE2411. `let j = r??` and then `j.clone()` was
  CE0000.
- **The clone of a temporary lent iterator can leave the function (#1636).**
  `walkw(nom s.split_whitespace().clone())`, and the return of such a clone from a `peek`
  function, were CE0158. A lambda that captures an owned iterator can answer its clone; it was
  CE2411.
- **An argument that moves the owner of a lent iterator, which the same call takes with `nom`, is
  a borrow error (#1637).** `total(nom a.iter(), eat(nom a))`, `a.iter().total(eat(nom a))` and
  the same calls with a `let` of the iterator are CE2412. They compiled, and the callee read
  freed memory. An argument that changes the owner through a reference, or that calls a function
  which changes a unit `var`, is CE2412 too. An owner that the call itself takes before the
  iterator (`f(nom a, nom a.iter())`) is CE2401, as it is after the iterator.
- **An argument that moves the function value or the `nom self` receiver of its call is a borrow
  error (#1620).** `p.f(eat(nom p))`, `f(eat(nom f))` for a closure that owns its captures, and
  `xs.tk(eat(nom xs))` for a method with `nom self` are CE2401. A field or an element under the
  moved owner (`ps[0].f(eat(nom ps))`) is CE2412, and `xs.tk(nom xs)` is CE2405. They were the
  internal errors CE0158 and CE0000.
- **A `peek` return of a borrowed iterator parameter is CE2411 (#1621).** With
  `fn f(Iterator@(peek string) it) peek Iterator@(peek string):`, `return it` was the internal
  error CE0158. The caller keeps the iterator: return `it.clone()`, or take the parameter with
  `nom`. A `return` of an iterator in a field of a parameter is refused too.
- **One change of an owner under a view argument gives one error (#1623).**
  `println(t.mix(change(poke t)))`, where `mix` answers a view of `t`, gave CE2412 and then CE2407
  for the same `poke`. It gives CE2412 only. A conflict that no CE2412 reports is still CE2407.
- **One change of an owner gives one error for operands of different kinds (#1640).**
  `println(xs.mine(xs, chn(nom xs)))`, which takes and reads `xs`, gave two CE2401, and
  `println(t.mix(t.tail().mix(change(poke t))))` gave two CE2412. Each one gives one error now,
  with a note at each operand; the first operand gives the code. The same is true for two
  bindings of the owner, and for a use of the moved owner outside the call, which gave CE2405 too.
  A call that changes two `var`s gives an error for each `var` that an operand reads.
- **A plain part of a matched tuple literal has its value at its position (#1617).**
  `match (h.xs[2], clear(poke h)):` read freed memory. `match (h.n, bump(poke h)):` gave the new
  value of `h.n` and gives the old one now, the same as `h.n + bump(poke h)`. A part that a `poke`
  binder writes stays in place. When that part is an element of a dynamic array, a later part that
  changes the owner of the array is CE2412, and a `nom` of the owner is CE2401.
- **The body of a `foreach` can change the owner of a view that only the source reads one time
  (#1612, #1613).** `v.clone().iter()`, `make(v).iter()` and `z.iter().take(v[0..2].len())` were
  the internal error CE0158. A walk that reads the view on each round stays CE2412.
- **A change of a sibling field is legal while a nested `match` binder views another field
  (#1614).** The same is true for an item of a map walk and for an earlier operand of the same
  statement. It was the internal error CE0158.
- **A rebind of a view whose new value changes its owner by name is CE2412 when the view is used
  later (#1616).** `v := g.b.sleft(f(poke g.a))`, with `v` a view of `g.a`, was the internal error
  CE0158. A change through a live reference stays legal. One change that two paths or a loop bring
  to a view is now reported one time.
- **`nom` on a whole local in a `let` or a `return` is the new error CE2446 (#1615).** It was the
  internal error CE0000. The position consumes the local with no marker. `nom` on a plain local, a
  view or a reference had no effect in a `let`, and is this error too.
- **A statement after an `if` or a `match` whose arm holds an `expand` copy that ends the path
  compiles (#1611).** So does a statement after a `while (true)` whose one `break` is in an
  `expand` over an empty pack. Both were the internal error CE0000.
- **A call counts as a change of each unit `var` that its body can change (#1608).** A view of an
  owning `var` that was live across a call of a function that rebinds the `var` read freed memory.
  A later use of the view is now CE2412, and so is an argument or a receiver that borrows the
  `var`, at the call (`show(G)`). Pass or bind a `.clone()`. The compiler computes the set for each
  function, through its own calls, function values, perk methods, operators and `Drop` bodies.
- **A view out of a `match` binder, a `foreach` item or a reference ends when the owner behind it
  changes (#1607, #1610).** With `let poke string w = h.s` and `let string v = w.trim()`, a change
  of `h.s` ended `w` but not `v`, and the program read or wrote freed memory. A later use of `v` is
  now CE2412, at any depth. A change of another field stays legal, except where it already ended
  the binder or the reference itself.
- **An operand that changes the owner of an earlier operand is CE2412.** In
  `h.s == change(poke h)` the program read freed memory, or stopped with the internal error CE0158.
  A `nom` of a whole local there is CE2401. A left operand of a plain type is a copy and stays
  legal.
- **A part of a matched tuple literal that changes the owner of an earlier part is CE2412.** With
  `match (h.s, change(poke h)):` the program read freed memory, or stopped with the internal error
  CE0158. A `nom` of a whole local there is CE2401. The rule is for an earlier part that owns
  memory or views it.
- **An index, a slice bound or a repeat count that changes the owner of the view that it reads is
  CE2412 (#1609).** `v[0..change(poke s)]`, with `v` a view of `s`, was the internal error CE0158.
- **The body of a `foreach` can change the owner of a view that only the range bound reads
  (#1604).** The bound is read one time, before the first round. `foreach(n in 0..v.len())` with a
  change of the owner of `v` in the body was the internal error CE0158.
- **A statement after an `if` or a `match` whose arms all jump is CE0140 (#1605).** The arms can
  mix `break`, `continue`, `return` and a call that never returns. It was the internal error CE0000.
- **A view in an argument is a use of the reference that it reads.** With `let peek string v = s`,
  `both(v.trim_chars(" "), poke s)` compiled and read freed memory. It is CE2412 now, as
  `both(v, poke s)` is. The same is true for each call with a `peek` return, for a `let poke`, a
  `let` view and a binder of a `match`, and for a hole, an index, a bound, the count of a
  repeat, an operand of an operator and a part of a tuple literal that a `match` reads. A plain
  base is no exception: `v.same()[0].cells[clear(poke rows)]` reads the array `cells` after the
  index, so it is CE2412.
- **BREAKING: some safe programs with a view of a view are CE2412 now.** A `let` view, a
  reference and a binder of a `match` freeze their whole owner, so a view that reads through
  one cannot stand beside a change of a sibling field. With `let peek In v = p.inn`, with
  `let string n = p.a.trim_chars("x")`, or with a binder `x` of `p.left.get(0)`, the calls
  `p.right.grow(v.a.trim_chars("x"))`, `p.right.grow(n.trim_chars("y"))` and
  `p.right.grow(x.trim_chars("y"))` were legal. The bare `p.right.grow(n)` was CE2412 before.
  Give the call a value of its own, `p.right.grow(n.trim_chars("y").clone())`, or name the
  place and not the view: `p.right.grow(p.inn.a.trim_chars("x"))`. Some other safe programs
  stay refused for the same reason (CE2412): `match (xs.iter(), change(poke xs))`,
  `.n.max(chb(poke xs))` and `v[0].g()[chx(poke b)]`. The repair is the same: `.clone()` on the
  view, or a `let` of the value before the call.
- **A lent iterator in a plain argument or a plain receiver borrows the places that it walks.**
  `walk(xs.iter(), nom xs)` and `xs.iter().spend_beside(nom xs)` compiled and read freed memory
  when the callee took `xs` before the walk. They are CE2401 now, also under `take`, `skip`,
  `chain` and `clone`, and for `split`, `lines` and `chars` of a text. A `poke` of the owner
  there is CE2407. A sibling field stays free: `walk(p.left.iter(), nom p.right.clone())` and
  `renew(p.left.iter().take(2), poke p.right)` are legal.
- **A call of a function value that a view gives reads the function after the arguments.** With
  `let peek Job v = job`, `v.same().run(renew(poke job))` compiled, and the call used a closure
  that the argument freed. It is CE2412 now.
- **A change of the owner of a lent iterator in an argument beside it is CE2412.**
  `xs.iter().take(change(poke xs))` and `xs.iter().zip(nom f(poke xs).iter())` compiled and
  read freed memory, and so did `walk(xs.iter(), change(poke xs))` for a parameter
  `Iterator@(T)` and `drain(nom v.iter(), poke xs)` with `let peek i64[] v = xs`.
- **A write through a `poke` reference after a change of its owner is CE2412.** With
  `let poke i32 x = xs[0]`, the value of `x := xs.pop().realise(0)` changes `xs` before the
  store. It was the internal error CE0158. The same is true for a field write, an index write,
  an index, a method argument and a `poke` argument. `xs[0] := size(nom xs)` was CE0158 too,
  and is now CE2405.
- **A `poke` pattern binder is a write of its owner (#1595).** `Maybe.Some(poke w)` on a
  by-value parameter compiled, and a `w.push(x)` then left the caller with freed memory. It is
  now CE2422, and it is CE2421 on a `self` with no `poke` and CE2414 on a bare binder. An
  earlier view of the same owner is dead after the binder, so a later use of it is CE2412. The
  parts of `match (m, m, 1):` name one owner, so a `poke` binder beside another binder of it is
  an error too.
- **A change of the owner of a view in a walk of the view is CE2412 (#1601).** With
  `let i32[] v = g[0]`, the body of `foreach(n in v.iter())` could take a `poke` reference into
  `g[0]` and free what the walk reads. `g[0].push(n)` in that body was the internal error CE0158.
  The view can be a `let`, a binder, a `peek` reference or the answer of a call with a `peek`
  return. A `let` view freezes its whole owner, as it does for each other use.
- **A plain part of a view is legal as an owned argument (#1599).** With `let i32[] y = xs[0]`,
  `z.push(y[0])` was the internal error CE0158. The same is true for `insert`, `get_or_insert`,
  `Own.alloc` and a `nom` argument, and for a plain field or tuple element of a view. The part
  can also go into the owner of the view, as in `xs[0].push(y[0])`. An owning part of a view
  is CE2411, as before.
- **A `poke` item of a `foreach` ends each earlier view of an element (#1598).** With
  `let i32[] v = xs[0]`, the body of `foreach(poke x in xs.iter())` could push to `x`, and a later
  use of `v` then read freed memory. That use is now CE2412. The same is true for a `List` and for
  `HashMap.values()`. A `poke` item over a slice of a view gives one CE2426, not two.
- **A change of an owner on one path does not hide the same change on another path.** With
  `let i32[] v = g[0]`, an `if` block that pushes to `g`, and an `else` block that pushes to `g`
  and then reads `v`, gave the internal error CE0158. It is now CE2412. The same is true for the
  arms of a `match`, and for the code after a block that returns.
- **A write through a `poke` reference ends each view of its owner (#1597).** With
  `let poke i32[] w = h.xs` and then `let i32[] v = h.xs`, a `w.push(2)` moved the buffer, and a
  later use of `v` read freed memory. That use is now CE2412. The same is true for a walk of
  `h.xs.iter()` that pushes to `w`, for a `poke` binder of a `match`, and for `put(poke w, h.xs)`.
  A view that the program reads before the write stays legal, and so does a view of another field.
- **A `let poke` into an `Own` field in a walk of a sibling field is legal.** In
  `foreach(name in self.names.iter())`, `let poke i32[] xs = self.cell.get()` was CE2412.
- **A change of the owner of a view before the exit of a walk of the view is legal (#1603).** In
  `foreach(n in v.iter())` over a view `v` of `g`, the body `g.push(..)` and then `break` or
  `return` was the internal error CE0158, although no path reads `v` again. The same is true for
  a `while` loop that reads the view, for a `peek` or `poke` reference, for a `let` that holds an
  iterator, and for an arm that calls a function that never returns. A change before a `break`
  in a walk of a slice (`foreach(n in a[1..3].iter())`), a `match` in such a walk, and a branch
  in an arm that leaves the scope of a view were internal errors too. A change that can reach
  the next round stays CE2412.
- **An unknown type name in an explicit type argument is CE2001 (#1582).** `any@(Nope)()`
  compiled, and `show@(Nope)()` with a constraint gave CE4006 for a type that does not exist.
  A written type argument now follows all the rules of a written type, so
  `any@(Result@(i32, i32))()`, which compiled before, is CE2084.
- **The import help of CE2102 names an unmet constraint (#1583).** `List.from_json(...)` for a
  `List@(Q)` suggests `use <encoding/json>`, and also says that `Q` must implement `FromJson`.
- **A construction that solves a refused type argument has no internal error (#1587).** For
  `struct Tight@(T: Named)`, `println(Tight(1).v)` gave CE4006 with no location and then CE0000.
  It is now one CE4006 at the construction. This is also true for an enum variant, a static call
  and a type argument in an error position (CE2084). `Box(w)` with a `w` of an unknown type gives
  CE2001, which CE0000 hid before. A generic body that no code calls is checked too, so a
  construction there that breaks a constraint is now an error.
- **A `poke` borrow of a string bound to a literal makes a later `let p = s` a move (#1594).**
  After `let string s = "ab"`, a `poke s` argument, a `poke self` call, a `let poke` or a `poke`
  binder can store an owned string in `s`. The compiler still copied `s` as a literal, so a
  rebind of `s` freed the memory that `p` reads. A use of `s` after the move is now CE2405.

## [0.20.2] - 2026-12-19

Faster reads and a safer hash. The reads and the receives of the standard library do not fill
their buffer with zeros, and a unit with an `unsafe external` block can do the same with
`u8[].set_len(n)`. The hash has a random seed for each process, so chosen keys cannot make a
`HashMap` slow. Some programs that compiled before need a change; the entries that start with
"BREAKING" and the entry on explicit type arguments tell you which.

### Added

- **`u8[].set_len(n)`, for a unit with an `unsafe external` block (#1357).** It sets the length
  after a C function filled a reserved buffer, and it writes no byte. A call in another unit is
  CE5021, and a count that is negative or above the capacity stops the program with RE2035.

### Changed

- **The reads, the receives and `run` do not fill their buffer with zeros (#1357).** This is
  `fd_read`, `fd_pread`, `sock_recv`, `sock_udp_recv_from`, the functions and the methods that
  call them, and the captured output of `<sys/process>`. A 64 KiB read from the page cache took
  about 30 % more time than the same loop in C, and takes the same time now. A read with a
  large count uses memory only for the bytes that arrive.
- **BREAKING: an extension `set_len` on an array is CE2097 (#1357).** `set_len` is the name of a
  built-in method now. Give the extension another name.
- **BREAKING: a hash has a random seed for each process (#1574).** `.hash()` of a number, a
  `bool`, a `char`, a `string`, and of each type that holds one, gives another value in each
  run, and the iteration order of a `HashMap` can change from run to run. Do not store a hash;
  sort the keys when the order is important. The environment variable `SUSHI_HASH_SEED=<n>`
  fixes the seed.

### Fixed

- **Chosen string keys cannot make a `HashMap` quadratic (#1574).** 40000 such keys took 1.3 s
  and take some milliseconds now.
- **Number keys that differ only in their high bits do not collide (#1574).** 40000 whole `f64`
  keys, or `i64` keys that are multiples of 2^20, took 0.4 s or more and take 1 ms now. A large
  map of sequential integer keys is slower than before: it loses the order in memory that the
  old hash kept by chance.
- **A generic type that only an explicit type argument names has its perks (#1573).**
  `show@(Box@(i32))()` gave a false CE4006 when no other place in the program named
  `Box@(i32)`. Such a type argument is also checked as a written type is, so some invalid
  programs that compiled before are refused: a wrong type-argument count is CE2062, and a
  broken constraint of the type is CE4006.
- **CE2102 suggests an import only when the import fixes the call (#1562).** `Q.default()` on
  your own struct gives the help to declare the static, and not `use <default>`.

## [0.20.1] - 2026-12-19

JSON and safer handles. `<encoding/json>` decodes and encodes JSON, and the perks `ToJson`
and `FromJson` convert your own types. `File` and the socket handles are opaque, and the
perk `Socket` lets one generic take each socket handle. `parse_url` refuses the URLs that
RFC 3986, 6455 and 8089 do not allow. Some programs that compiled before need a change; each
such entry starts with "BREAKING".

### Added

- **The perk `Socket` (`<net/handle>`).** `TcpStream`, `TcpListener` and `UdpSocket`
  implement it, so one generic takes each of them. An implementation writes `descriptor()`
  and the static `adopt(i32 fd)`; `is_open`, `local_port`, `set_timeouts` and `share` are
  default methods. New on the handles: `share()` on `TcpStream` and `UdpSocket`,
  `set_timeouts()` on `TcpListener` (the first value bounds `accept()`), and `is_open()` on
  `UdpSocket`.
- **`File.descriptor()` and `File.adopt(i32 fd)`.** `adopt` takes the ownership of an open
  descriptor.
- **`IpAddr.from_words(version, high, low)` (`<net/ip>`) and `sock_dns_addresses(host)`
  (`<net/socket>`).** They carry an address as numbers, with no text between.
- **`<encoding/json>`: a JSON decoder and encoder (RFC 8259), written in Sushi.**
  `decode(string)` and `decode_bytes(u8[])` give a `JsonValue`; a `JsonObject` keeps its keys
  in the text order. An integer is `Int(i64)`, else `UInt(u64)` when only `u64` holds it, else
  `Float(f64)`. The decoder is strict, nests 128 levels at most, and never traps on bad input.
  A decode error has the line and the column of the fault (`position()`; the column counts
  characters). The fixtures run the parsing cases of `JSONTestSuite`. `encode(JsonValue)`
  writes the compact form and `encode_pretty(JsonValue, i64)` writes one item on each line; a
  float reads back to the same bits, and a NaN or an infinity gives `NotFinite`.
- **The perks `ToJson` and `FromJson` of `<encoding/json>`.** They convert `bool`, the ten
  number types, `string`, `T[]`, `List@(T)`, `Maybe@(T)`, `HashMap@(string, V)` and `JsonValue`
  to JSON and back. `from_value@(T)(v)` reads a whole value, for example a root array. A struct
  implements the perks with `field@(T)(v, name)` and
  `optional_field@(T)(v, name)`. An error has the path of the value: `users[3].name`.
- **A JSON benchmark (`benchmark/28_json`).** It encodes and decodes the document of
  `26_toml` in Sushi, Go (`encoding/json`) and Python (`json`).

### Changed

- **BREAKING: `File`, `TcpStream`, `TcpListener` and `UdpSocket` are opaque structs.** A
  program cannot construct one with its fields or use `.fd` (CE3025). Read the descriptor
  with `descriptor()`, and make a handle from a descriptor with `adopt()`: `TcpStream(-1)`
  is now `TcpStream.adopt(-1)`. In place of `File(fd: STDOUT_FD, owned: false)`, take a
  second console handle with `stdout.share()`.
- **BREAKING: an extension named `descriptor`, `adopt`, `is_open`, `local_port`,
  `set_timeouts` or `share` on a socket handle is refused (CE4007),** because the perk
  `Socket` has these names. `<net/tcp>` and `<net/udp>` also bring the name `Socket`.
- **BREAKING: `Datagram` is a struct of `<net/udp>` with the fields `data`, `peer` (an
  `IpAddr`) and `port`.** It was a struct of the language. Replace `dg.peer_ip` and
  `dg.peer()??` with `dg.peer`, and `dg.peer_port` with `dg.port`. A sender that is not an
  IPv4 or an IPv6 address gives `NetError.InvalidAddress`. `sock_udp_recv_from` answers
  `(u8[], i32, u64, u64, i32)`: the bytes, then the version, the two words and the port of
  the sender. A receive makes no address text now.
- **`resolve` and `resolve_first` (`<net/dns>`) keep an IPv6 answer that has a zone**
  (`fe80::1%en0`), without the zone. Before, they dropped it. They make no address text, and
  `resolve_first` stops at the first answer of the family.
- **BREAKING: `parse_url` closes the RFC 3986, 6455 and 8089 gaps (#1542).** `UrlError`
  has four new variants, so an exhaustive `match` on it needs four new arms:
  - `BadCharacter`: a part holds a character that its RFC 3986 alphabet does not allow,
    or a `%` with no two hex digits after it (`http://h/a b<c>`). A byte of 0x80 or more
    is still accepted, as an IRI character (RFC 3987).
  - `BadAuthority`: an authority with more than one `@` (`http://a@b@h/`), or a `ws` or
    `wss` URL with a userinfo (`ws://u@h/`).
  - `BadHost`: the text in brackets is not an IPv6 address or an IPvFuture literal
    (`http://[zz]/`). Before, `[zz]` parsed and `text()` lost the brackets.
  - `Fragment`: a `ws` or `wss` URL with a fragment (`ws://h/#f`).

  The hex digits of a `%XX` triplet in the host are upper case (`http://%7ex.com/` has
  the host `%7Ex.com`). A `file` URL with an authority gets `/` for an empty path
  (`file://h` is `file://h/`). An IPvFuture host keeps its brackets.

### Fixed

- **A release pull request does not run the full suite.** The gate
  `.github/scripts/version_bump_only.py` refused a version bump that also edits the pages of
  `docs/` that name the version, and each release edits them. It accepts a Markdown page of
  `docs/` now. A change of a dependency or a setting still runs the suite.

## [0.20.0] - 2026-12-18

New codecs and a faster standard library. `<encoding/toml>` decodes and encodes TOML 1.1.0,
`<encoding/msgpack>` encodes and reads extensions and timestamps, and many integer methods
are built-in methods that load no stdlib module. The link removes the code that no call
reaches, and the stdlib keeps its parsed trees in the per-user cache. Some programs that
compiled before need a change; each such entry starts with "BREAKING".

### Added

- **TOML and MessagePack benchmarks (`benchmark/26_toml`, `benchmark/27_msgpack`).** Each
  program builds one document of 2000 records, encodes it and decodes it back in a loop, in
  Sushi, Go and Python. Go uses `go-toml/v2` and `vmihailenco/msgpack/v5`
  (`benchmark/go/go.mod`); Python uses `tomllib`, `tomli-w` and `msgpack`
  (`uv sync --extra bench`). `benchmark/run.py` and `benchmark/compare.py` now use the
  Python that runs them, and stop with a message when a module is missing.
- **CE5020: a wrong signature of an `llvm.*` extern (#1543).** An `unsafe external` row
  bound to an LLVM intrinsic with a signature that LLVM refuses gives CE5020 on the row,
  with the reason of LLVM. Before, it gave the internal error CE0015 with no location.
- **`wrapping_add`, `wrapping_sub` and `wrapping_mul` are built-in methods** on the eight
  integer types. Each call is one LLVM instruction with no overflow flag, in both overflow
  modes.
- **Runner directives `TEST_ENV_UNSET`, `EXPECT_IR_GLOBAL` and `EXPECT_IR_NO_GLOBAL`
  (#1507, #1513).** `TEST_ENV_UNSET: <NAME>` removes a variable from the environment of a
  fixture; the other two check the globals of the IR.

- **Zed editor support (`editor-support/zed/`) and a Tree-sitter grammar for Sushi
  (`editor-support/tree-sitter-sushi/`).** The grammar follows `sushi_lang/grammar.lark`. An
  external scanner gives the indentation tokens and reads a documentation block as one
  token. The Zed extension gives syntax highlighting, bracket matching, indentation, the
  outline and the Vim text objects. `scripts/check_corpus.py` parses every `.sushi` source
  in the repository and fails on a parse error.
- **The Sushi Lang icon.** A nigiri in the brand colours, drawn as an original SVG
  (`assets/icon/sushi.svg`, and a tile form `sushi-tile.svg`). `assets/icon/make_icons.py`
  makes each other file from the two masters: the logo (the tile) and the favicon of the manual, and the
  file icon and the extension icon of the VS Code extension. The manual shows it in place of
  the emoji.
- **`<encoding/toml>`: a TOML 1.1.0 decoder and encoder, written in Sushi.** `decode(string)` and
  `decode_bytes(u8[])` give the root `TomlTable`; a table keeps its keys in the file order.
  `TomlValue` has seven kinds (`Str`, `Int`, `Float`, `Bool`, `DateTime`, `Arr`, `Table`),
  and `TomlDateTime` has the four date and time forms. `TomlTable` has the readers `get`,
  `get_str`, `get_int`, `get_float`, `get_bool`, `get_arr`, `get_table`, `get_datetime`
  and `at(path)`, and `set` and `remove`. A `TomlError` carries the line and the column of
  the fault (the column counts characters); `position()` gives them. The decoder refuses a
  leap second, nests 128 levels at most, and never traps on bad input. It passes every
  TOML 1.1.0 case of `toml-test` v2.2.0, which the corpus fixtures run.
  `encode(TomlTable)` writes a document: the pairs of a table first, then each sub-table as
  a `[path]` section, then each array of tables as `[[path]]` sections; a table in a value
  array is an inline table. A float reads back to the same bits (`f64.to_str_exact()`), a
  string writes the TOML 1.1.0 escapes `\e` and `\xHH`, and a time always has its seconds.
  A key two times in one table gives `EncodeDuplicateKey`, and a date or a time out of its
  range gives `EncodeBadDateTime`. Every valid case of the corpus decodes, encodes and
  decodes again to the same tree. `Display` of a float uses the same exact text.
- **`f64.to_str_exact()` in `<collections/strings>`.** It writes a float as a text that
  `to_f64` reads back to the same bits: the first of the `%.15g`, `%.16g` and `%.17g` texts
  that reads back. An infinity gives `inf` or `-inf`, each NaN gives `nan`, and `-0.0` gives
  `-0`. A new fixture shows that `to_f64` is correctly rounded on hard values (halfway
  cases, subnormals, the limits).
- **`<encoding/msgpack>` encodes.** `encode(peek MsgValue v) u8[] | MpError` writes a value
  tree, and `encode_into(peek MsgValue v, poke u8[] out) ~ | MpError` appends it to a
  buffer; on an error the buffer gets back its length from before the call. Each value goes
  in its smallest wire form: a `UInt(5)` is one byte, as an `Int(5)` is. A float is always
  `float64`. A length or a count above `0xffffffff` gives `MpError.TooLarge`; the encoder
  does not stop the program. The bytes of each wire form are the same as the bytes of
  Python `msgpack`.
- **`<encoding/msgpack>` reads and writes extensions and timestamps.** `fixext`, `ext 8`,
  `ext 16` and `ext 32` decode to `MsgValue.Ext(i8, u8[])`. Extension type -1 decodes to
  `MsgValue.Timestamp(i64 secs, u32 nanos)` from its 32, 64 or 96 bit form. A timestamp
  with another length or with nanoseconds above 999999999 gives `MpError.BadTimestamp`, on
  decode and on encode.
- **`<encoding/msgpack>` has a depth limit.** `decode` and `decode_prefix` stop at
  `MAX_DEPTH` (128) nested arrays and maps with `MpError.TooDeep`, so hostile input cannot
  overflow the stack. `decode_with_depth(buf, max_depth)` takes the limit of the caller.
- **`<encoding/msgpack>`: `map_get_int`, `map_get_uint`, `map_get_float` and
  `map_get_bin`.** `map_get_int` also takes a `UInt` that fits in `i64`, and
  `map_get_uint` also takes an `Int` of 0 or more.
- **`Sha256`, `Sha512`, `Crc32` and `StringBuilder` implement `Writer`.** A generic over
  `Writer` can hash, check or collect what it writes. Each type writes only `write_bytes`:
  the hashers give the bytes to `update`, and every write gives `Ok`. The builder refuses
  bytes that are not UTF-8 with `IoError.InvalidUtf8`, and its `write` appends text with no
  check. `<crypto/sha2>` and `<encoding/crc32>` import `<io/contracts>` for this.
  `<io/contracts>` declares the builder's implementation and imports
  `<collections/string_builder>`, so each program that loads `<io/contracts>` also loads
  the builder module.
- **`reserve(i64 additional)` is a built-in method on `T[]`**, for every element type. It
  has the meaning of `List@(T).reserve`: the capacity becomes at least `len() + additional`,
  and the length and the elements do not change. A negative count counts as zero. A fixed
  array `T[N]` cannot take it (CE2023). `List@(T).reserve` and `T[].reserve` have one
  emitter.
- **`<collections/string_builder>`: `StringBuilder.with_capacity(i64)`.** It makes an empty
  builder with room for a count of bytes, so a builder of known size grows one time.
- **New `text()` methods** on `Base64Error`, `HexError`, `FileError`, `NetError`,
  `EnvError` and `ProcessError`. Each gives one stable line for each variant.
- **`clamp(lo, hi)` on `f32` and `f64`** is a built-in method. The bounds are put in order
  first, as on the integers. A NaN value or a NaN bound gives NaN; the program does not
  stop.
- **`saturating_neg()` and `saturating_abs()` are built-in methods** on `i8` to `i64`. The
  smallest value gives the largest value. An unsigned type has neither.
- **`T.min_value()` and `T.max_value()` are built-in statics** on the eight integer types.
  Each call is one constant, and it loads no unit. A `const` initializer and the size of a
  fixed array can use them. `<math>` and `<math/int>` use them, and
  their private copies of the limits (`I8_MIN` to `U64_MAX`) are removed.
- **`<io/files>`: `fd_read_all(fd)`.** It reads all the bytes from the file position to the
  end. A regular file gets one buffer of its size and about two reads; any other descriptor
  is read in parts of 64 KiB.
- **`div_floor(T d)` and `rem_floor(T d)` are built-in methods** on the eight integer
  types. The quotient rounds toward negative infinity, and the remainder has the sign of the
  divisor. A divisor of 0 and the smallest value over -1 follow the rules of `/` and `%`.
  `<time/date>` uses them, and its private `floor_divmod` is removed.
- **`checked_div_floor(T d)` and `checked_rem_floor(T d)`** on the eight integer types. They
  give the result of `div_floor` and `rem_floor` in `Maybe.Some`, and `Maybe.None()` for a
  divisor of 0 and for the smallest signed value over -1. They never stop the program.
- **`<net/udp>`: `UdpSocket.send_to_ip(data, addr, port)`.** It sends a datagram to an
  `IpAddr` with no name lookup. A v6 address goes with no zone. An address of the other
  family than the socket gives a `NetError`. The primitive under it is
  `sock_udp_send_to_ip` in `<net/socket>`.
- **`<encoding/hex>`: `encode_upper` has the `dont_panic` mark**, as `encode` has. It has no
  bounds checks, and it is as fast as `encode` (16 MiB: 6.45 ms to 5.35 ms).
- **`sushic --purge-old-cache` (#1336).** The flag deletes the entries of the per-user
  cache (`~/.sushi/cache/compiler/`) that this compiler cannot use: each `stdlib/<key>/`
  directory whose key no `--opt` and `--overflow` value of this compiler gives, and each
  grammar file of another grammar. It prints each deleted path. With no source file, it
  exits after the purge.
- **`EXPECT_BINARY_SYMBOL` and `EXPECT_BINARY_NO_SYMBOL`.** Two runner directives that read
  the symbols that the linked binary defines.
- **`sushic --cache-report`.** The flag prints the count of the stdlib modules that the
  build read from the stdlib AST cache.
- **`sushic --lto`.** The flag asks for the optimizer to see the whole program as one
  module. It is valid only with `--opt O1`, `O2` or `O3` (CE3027), and not with `--lib`
  (CE3028). The build caches the bitcode of each unit, links it with the bitcode of the
  standard library into one module, makes every definition but `main` internal, runs the
  optimizer over the whole program, and links one object.
- **`<collections/string_builder>`.** `StringBuilder` and its six methods have their own
  module, which imports no I/O module. `use <collections/strings>` still gives
  `StringBuilder`: the module re-exports the new one with `public use`.
- **`rotate_left(u32 n)` and `rotate_right(u32 n)` are built-in methods** on each integer
  type. Each call is one `llvm.fshl` or `llvm.fshr`, and the count is taken modulo the
  width. `crypto/sha2` and `random` use them in place of their own rotate helpers.
- **`<io/buf>`: the `BufRead` perk.** `public perk BufRead: Reader` has `fill()` and
  `read_line()`, and `BufReader@(R)` implements it. A generic written `@(B: BufRead)` can
  read lines from any buffered reader.
- **`<encoding/hex>`: `encode_upper`.** It writes two upper-case hex digits for each byte.
- **`<encoding/binary>`: `put_u16_le`, `put_u16_be`, `put_u32_le`, `put_u32_be`,
  `put_u64_le` and `put_u64_be` on `u8[]`.** Each one writes a value in place at an offset.
  It gives `false` and writes nothing when the value does not fit.
- **`<encoding/crc32>`: the opaque `Crc32` hasher** (`new`, `update`, `finish`). `finish`
  does not consume the hasher.
- **`<random/secure>`: `secure_range(min, max)`.** It gives a random `i64` in [min, max)
  from the operating system, with no modulo bias. An empty range gives `StdError.Error`.
- **`Duration.is_zero()` and `Duration.abs()`.** `abs` saturates: the most negative
  duration gives the most positive one.
- **`DateTime.civil_date()`.** It gives the year, the month and the day with one
  calculation. Its answers are the same as `year()`, `month()` and `day()`.
- **`Term.size()`.** It gives `(columns, rows)` of the terminal with one `ioctl`. It gives
  `None` in the cases where `width()` or `height()` gives `None`, and also when one of the
  two values is 0.
- **`Default` for `Duration`, `Style`, `StringBuilder`, `Sha256`, `Sha512`, `MsgValue` and
  `Crc32`.** Each default is the empty value: a zero duration, the empty style, an empty
  builder, a new computation, and `MsgValue.Nil()`. The implementation of `StringBuilder` is in `<default>`, which now
  imports `<collections/string_builder>`. Each other implementation is in the module of its
  type, which now imports `<default>`.

### Changed

- **BREAKING: `<encoding/msgpack>`: `MsgValue` has the variants `Ext` and `Timestamp`, and
  `MpError` has `BadTimestamp`, `TooLarge` and `TooDeep`.** An exhaustive `match` on one
  of them needs the new arms. The tags `0xd4` to `0xd8` and `0xc7` to `0xc9` decode now, so
  only `0xc1` gives `MpError.Unsupported`.
- **BREAKING: `MsgValue.text()` escapes a string.** A double quote, a backslash and a
  control character are written as `\"`, `\\`, `\n`, `\t`, `\r` or `\u00XX`. Before,
  `MsgValue.Str("a\"b").text()` gave `"a"b"`; now it gives `"a\"b"`. `Display` gives the
  same text.
- **BREAKING: `Display` gives the `text()` form for the stdlib error and value types.** An
  interpolation hole, `print` and `println` give the same text as `text()` for `IpAddr`,
  `Url`, `UrlError`, `MpError`, `MsgValue`, `ZError`, `Base64Error`, `HexError`,
  `FileError`, `NetError`, `EnvError` and `ProcessError`. Before, they gave the derived
  form: `IpAddr.V4(2130706433)` is now `127.0.0.1`, `Url(scheme: "http", ...)` is now
  `http://example.com/`, `MsgValue.Int(1)` is now `1`, `FileError.NotFound` is now
  `not found` and `NetError.ResolveFailed` is now `name lookup failed`. The text of an
  error has no payload: `FileError.InvalidUtf8(3)` is now `not UTF-8`. A struct or an enum
  that holds one of these types prints it in the new form too. To get the variant, use a
  `match`.
- **BREAKING: `<encoding/msgpack>`: the free function `show(MsgValue v)` is now the method
  `MsgValue.text()`, with no alias.** Replace `show(v)` with `v.text()`; the text does not
  change.
- **BREAKING: `BufWriter.write_line` is removed, with no alias.** `writeln` is the one name:
  it is a default method of `Writer` now, so a `File`, a `TcpStream`, a `BufWriter` and a
  user type that implements `Writer` all have it. Replace `w.write_line(s)` with
  `w.writeln(s)`; the bytes do not change.
- **BREAKING: the I/O contracts give default methods.** Each perk has ONE method that an
  implementation must write: `read_bytes` for `Reader`, `write_bytes` for `Writer` and
  `seek` for `Seek`. The other methods are default methods: `read`, `read_text`, `readch`,
  `read_all` and `read_all_bytes` of `Reader`; `write`, `writeln` and `flush` of `Writer`;
  `tell` of `Seek`. `readch` and `read_all_bytes` are new on each reader, `writeln` is new on
  `TcpStream`, and `tell` comes from the perk. The extensions `File.readch`, `File.writeln`
  and `File.tell` are removed: the defaults give the same methods. `File`, `TcpStream`,
  `BufReader` and `BufWriter` write only the primitive methods, with two exceptions: `File`
  writes its own `read_all_bytes` (see below), and `BufWriter` writes its own `flush`, which
  drains the buffer. A program that has an extension method of one of these names on a type
  that implements the perk now gets CE4007 (for example `extend File tell(...)`, or a user
  `writeln` beside its own `Writer`). A second perk of the type that declares one of the
  names gets CE4015. Write the method in the implementation, where it overrides the default,
  or rename it.
- **`File.read_all_bytes()` reads a file into one buffer** through `fd_read_all`, and the
  default `read_all()` calls it, so `File.read_all()` gets the one buffer too. A 10 MiB file,
  against the chunked default: the peak memory is 14.2 to 12.0 MB and the count of
  instructions is 25.5 to 21.2 million; the time does not change (about 11 ms, from the
  page cache).
- **An integer is written as text without `sprintf`.** A hole, `print`, `println`,
  `to_str()` and `debug()` write the eight integer types with one digit loop
  (`backend/int_text.py`): two digits for each step from a table of the pairs "00" to "99".
  The text does not change. 200 000 `"key{i}"` strings: 6.5 ms to 2.3 ms. A float still
  goes through `sprintf`.
- **A `HashMap` entry keeps the hash of its key** when the key is not a scalar built-in type
  (a `string`, a struct, an enum). A resize does not hash the keys again, and a lookup
  compares the hash before the key. 200 000 inserts of `string` keys: 13.0 ms to 10.5 ms.
  The entry is 8 bytes larger (`HashMap@(string, i32)`: 32 to 40 bytes). An integer, `bool`,
  `char` or float key keeps the old entry, as its hash and its compare cost a few
  instructions.
- **The `string` hash reads 8 bytes for each step**, not one. It has the shape of wyhash
  (seed 0, little-endian loads, the length and a final mix in the value), and a `char` still
  hashes as its one-character string. The `.hash()` value of a string, and of each struct,
  enum and array that holds one, changes; the order in which a `HashMap` with such keys
  iterates changes too. 2.2 million hashes of 50-byte keys: 47 ms to 6 ms; lookups of
  200 000 such keys: 15 ms to 5 ms.
- **`read_bytes(path)` of `<io/fs>` reads a regular file with one buffer**, not in parts of
  64 KiB (10 MiB, 20 times: 37.3 ms to 12.1 ms; peak memory 204 MiB to 12 MiB).
- **`<compression/zlib>` is faster.** Inflate reads the fixed Huffman codes from constant
  tables and does not build them for each fixed block (100 000 small inflates: 149 ms to
  36 ms). Deflate keeps the match links for one window of 32768 positions: on 32 MiB its
  peak memory goes from 324 MB to 56 MB, and it is about 40 % faster. The output bytes do
  not change.
- **`<io/glob>` matches an ASCII pattern and an ASCII name on their bytes**, with no
  character array: `matches` is about two times faster. `glob()` converts a non-ASCII
  pattern component one time for each directory, not one time for each entry.
- **`run` of `<sys/process>` builds the argument vector in one allocation.** Before, it made
  two allocations for each argument.
- **The link removes the code that no call reaches.** The link adds `-Wl,-dead_strip` on
  macOS and `-Wl,--gc-sections` on Linux. On Linux each function and each constant gets a
  section of its own. A program that imports a module for one function gets that function
  alone in its binary: the binaries of the stdlib fixtures are 27 % to 73 % smaller.
- **`min`, `max`, `clamp`, `swap_bytes` and the saturating methods are built-in methods.**
  Each call is one LLVM intrinsic at the call, and a program that calls only these methods
  loads no stdlib module. `min` and `max` are on the eight integer types, `f32` and `f64`;
  `clamp`, `swap_bytes` and `saturating_add`/`_sub`/`_mul` are on the eight integer types.
  Their results do not change. A program that imports `<net/tcp>`, `<encoding/binary>` or
  another module that used them no longer loads `<math>` or `<math/int>`.
- **`checked_add`, `checked_sub`, `checked_mul`, `checked_neg` and `abs` are built-in
  methods.** Each checked call is one LLVM `with.overflow` intrinsic at the call, on the
  eight integer types, and `checked_mul` does not divide. `abs` of a signed integer is the
  negation of the unary minus and a select, so the smallest value follows `--overflow` the
  same as `-x`; `abs` of a float is one `llvm.fabs`. Their results do not change.
  `checked_div`, `checked_rem` and `divmod` stay in `<math>`. A program that calls `abs`,
  `checked_lcm` or a checked `pow` of `<math/int>` no longer loads `<math>`.
- **The ten ASCII methods of `u8` are built-in methods.** `is_ascii_digit`,
  `is_ascii_upper`, `is_ascii_lower`, `is_ascii_alpha`, `is_ascii_alnum`, `is_ascii_hex`,
  `is_ascii_space`, `to_ascii_lower`, `to_ascii_upper` and `hex_value` are a few integer
  instructions at the call, with no branch. Their results do not change. A call loads no
  unit: `<text/ascii>` declares nothing now, and a program that imports `<net/url>` or
  calls `ieq` no longer loads it.
- **Breaking: `char.is_ascii_alphabetic()` is now `char.is_ascii_alpha()`.** The `char`
  method has the name of the `u8` method. The old name is an unknown method (CE2008). There
  is no alias: change each call to `is_ascii_alpha()`.
- **Breaking: `remove`, `rmdir`, `mkdir`, `rename` and `fd_close` of `<io/files>` and
  `chdir` of `<sys/process>` answer `~ | FileError`.** Each function answered
  `i32 | FileError`, and its Ok was always `0`. Now the Ok is `Result.Ok(~)`. A call that
  binds the value (`let i32 rc = chdir(p)??`) or gives a default (`remove(p).realise(-1)`)
  does not compile: write `chdir(p)??`, test the answer with `.is_ok()`, or `match` it.
- **The compiler keeps the parsed tree of each stdlib module in the per-user cache.** The
  first build that loads a stdlib module written in Sushi parses it and writes the tree to
  `~/.sushi/cache/compiler/ast/`. Each later build reads the tree and does not parse the
  module again: a warm build of a program that imports `<net/tcp>` takes about 15 % less
  time. `--purge-old-cache` deletes the trees of another compiler.
- **BREAKING: a `while (true)` with no `break` ends the path.** A function can end in such a
  loop with no `return` after it (before, CE0107). A statement after the loop is now dead
  code, so a `return` after it gives CE0140. Delete that statement. Only the literal `true`
  counts, and a `break` of a nested loop or of a lambda does not leave the loop.
- **BREAKING: `parse_url` follows RFC 3986 (#1540).** The new field `Url.authority` records
  whether the text has `//`, so an empty authority (`file:///x`, `foo://`) parses and gives
  the same text back. An empty port and a port with leading zeros parse. Only `http`,
  `https`, `ws` and `wss` need a host and get `/` for an empty path. A program that
  constructs a `Url` with all its fields must add `authority`.
- **The print flags write no binary with no `-o`.** `--dump-parse`, `--dump-ast`,
  `--dump-shir`, `--dump-slir` and `--dump-ll` check and compile the program and print,
  but write a binary only when `-o` gives its path. `--keep-object` and `-L` give CW0003
  when no binary is written.
- **A `const` gets no global (#1513).** The compiler still checks the type and the value of
  each `const`; the IR holds only the values that the program uses.
- **The compiler is faster on programs with many generic copies.** A growing copy chain
  (CE0151) is checked depth-first, so a program with several such calls is refused in
  less than a second, not in minutes (#1527). A method call finds its declaration through
  an index, not a scan of every method of the name (#1535, #1536).
- **The crypto, compression, encoding, collection, CLI, network, math and time modules are
  faster (#1546, #1547, #1549).** SHA-256 of 16 MiB: 89 ms to 46 ms (318 ms to 44 ms with
  `--overflow=trap`). SHA-512 halves too, HMAC no longer copies the message, CRC-32 uses
  slicing-by-8, Adler-32 does one `%` for each 5552 bytes, `sort` swaps its merge buffers,
  and `map`, `enumerate` and `zip` on `T[]` fill a list of the known size. `gcd` uses the
  binary algorithm and `saturating_mul` uses one intrinsic. The results do not change.
- **`unicode-tables` checks the version of its inputs (#1509).** It refuses a mismatch of
  the six Unicode files, or a file with no version line.
- **`STYLE.md` and the TextMate grammars of VS Code and JetBrains follow the current
  syntax.** They have the documentation blocks, char literals, the numeric literal forms,
  the opt-in error channel, the parameter modes and the perks.

### Fixed

- **A float `!=` with a NaN operand is `true` (#1539).** It was `false`. The constant fold
  already gave `true`.
- **`sort()` and `binary_search()` on floats use the total order of `compare`.** A NaN goes
  after every number, and `-0.0` is equal to `0.0`. Before, a NaN made the merge not
  transitive.
- **SHA-512 writes the high 64 bits of its 128-bit length field.**
- **`TcpStream.recv_exact` is linear in the count.** It reads at most 256 KiB in each turn.
  Before, its cost was quadratic.
- **`<net/url>`: `parse_url` lowercases a bracketed IPv6 host, and `Url.text()` writes `//`
  only when the URL has an authority** (`mailto:a@b` stays `mailto:a@b`).
- **`copy_tree` refuses a destination inside the source** also when the source is `/`.
- **`cut()` in `<cli/term>`** no longer cuts an `i64` offset to `i32`.
- **The receive timeout of a socket** converts to milliseconds with saturating arithmetic.
- **A bare literal argument of `resize` and `fill`** takes the element type, as it does for
  `push`.

## [0.19.1] - 2026-12-12

Fixes after the perk contracts. A perk method on a concrete type now follows the reach of
its implementation, as a public extension does, so a program that calls `i32.default()`
or a perk method of another unit with no import of that unit needs a change. Recursive
perk bounds compile, a refused perk implementation gives one diagnostic and not two, and
`--write-ll` works on a program of more than one unit.

### Changed

- **BREAKING: a perk method on a concrete type needs the implementing unit in reach
  (#1522).** A call of a method of a perk implementation on a concrete type, an instance
  method (`7.shout()`) or a static method (`i32.default()`), now follows the rule of a
  public extension (R8 of `docs/design/extension-visibility.md`). An implementation in the
  unit that declares the type travels with the type, so `f.read_all()` on a `File` needs
  no import. An implementation in another unit needs an import of that unit in the unit of
  the call, or a `public use` chain to it. Before, the call compiled when ANY unit of the
  build imported the implementing unit. Now it is CE3022, with a note at the
  implementation and a help that names the import: for example `i32.default()` needs
  `use <default>` in each unit that calls it. A call through a type parameter
  (`T.default()`), a bound, an operator and a `foreach` still use an implementation in
  every unit. The CE2102 help that names `use <default>` stays when another unit declares
  a private perk with `static fn default`.

### Fixed

- **`--write-ll` on a program of more than one unit (#1520).** The incremental build has no
  module for the whole program, so it wrote no `.ll` file. It gave CW0003 and the build
  exited 1. Now `--write-ll` selects the monolithic build, as `--dump-ll` does: the
  compiler writes `<output>.ll` and exits 0. The cache of the unit objects is not used for
  that build. `--keep-object` on the incremental build still gives CW0003.

## [0.19.0] - 2026-12-12

Perks are contracts. A perk can name the implementing type with `Self`, extend other perks,
hold a static method and hold a default body. The module `<default>` gives `Default`, and
`read_all()` and `read_text(max)` are default methods of `Reader`. Some programs that
compiled before need a change; the list is "BREAKING changes of the perk contracts" below.
The release also adds `<math/int>`, `<cli/term>`, `<cli/args>`, `Rng`, `<random/secure>`,
`<crypto/hmac>`, `<crypto/sha2>` and `<encoding/crc32>`.

### Perk contracts (#1473-#1477)

The rules are `docs/design/perk-contracts.md` (rulings PC1-PC23). A perk can now name the
implementing type, extend other perks, hold a static method and hold a method body. The
stdlib uses the rules in `<default>` and in `Reader`. Each BREAKING change is in the list at
the end of this section.

- **`Self` in a perk and in a perk implementation (#1473).** In a perk definition, `Self` is
  the type that implements the perk: `fn merge(Self other) Self`. It can be a part of a type
  too: `Maybe@(Self)`, `Self[]`, `List@(Self)`, `(Self, Self)`, a function type, `peek Self`
  and `poke Self`. In `extend T with P:`, `Self` is `T`, in the signatures and in the
  bodies, and the written `T` stays valid. With `extend@(T) Box@(T) with P`, `Self` is
  `Box@(T)`. Through a constraint `@(T: P)`, `Self` is `T`, so `a.merge(b)` answers `T`.
  The help of CE4004 prints the contract with the target in the place of `Self`. `Self` in
  any other place (a function, a plain extension, a struct field, the target of an
  implementation), `| Self` in the channel of a perk method and a declaration named `Self`
  are the new error CE4023. A `Self(...)` constructor call is not in the language.
  `substitute_receiver` and `contains_receiver` (`semantics/receiver.py`) are the one
  substitution and the one predicate.
- **Superperks and bundles (#1474).** A perk can name superperks after a colon:
  `perk Loud: Named:` (the second colon opens the body), and `perk A: B + p.C` with a
  qualified name. The relation is transitive. A constraint `T: Loud` promises the methods,
  the operators, the `Display` hole, `Clone` and `Hashable` of each superperk, and a call to
  a generic function that asks for a superperk. `extend X with Loud` requires that `X`
  satisfies each direct superperk, through a written implementation or a derived contract;
  the new error CE4022 reports a missing one, with a note at the superperk. CE4022 is the
  one diagnostic of that fault: a call or a type that passes such a type to `@(T: Loud)` is
  refused with no CE4006. An instance that no unit reaches is judged as if it were used. A
  bundle has superperks and no body (`perk Key: Hashable + Eq`); it is nominal, so a type
  writes the new header-only implementation `extend Point with Key`. A header-only
  implementation of a perk with a required method is CE4005. A cycle of superperks is the
  new error CE4021, and `Drop` as a superperk is the new error CE4024. CE4015 also reports a
  subperk that declares a method of a superperk, and two perks of one closure that declare
  one method name; a diamond is valid. A superperk follows the rules of a constraint
  (CE4003, CE4011, and CE3010, whose message says "extends" for a superperk). The predefined
  `Ord` has the superperk `Eq`: `@(T: Ord)` gives `==` and `!=`. `PerkTable.superperks_of`
  and `PerkTable.closure` are the one walk of the superperks.
- **A static method in a perk (#1475).** `static fn` in a perk declares a method with no
  receiver: `static fn default() Self`. The implementation writes `static fn` too, and a
  call names the type: `Point.default()`, `geo.Point.default()` through an alias, an enum,
  and a primitive. A static perk method is asked before the extension statics. CE4014 has a
  new meaning: the static marker of the contract and of the implementation do not agree, in
  either direction, with a note at the contract. A receiver mode or `self` in a static perk
  method is CE0134; a static perk method with the name of a variant is CE2103, and with the
  name of a built-in static of its type (`f64.from_bits`) CE2097. A static called on a value
  is CE2008 with the help `call it as 'T.name(...)'`. Each primitive type name can now stand
  before a dot (the ten number types, `bool`, `char`, `string`), so an extension static on
  any primitive can be called: `extend i32 static zero() i32` gives `i32.zero()`.
  `static fn new() Self` is writable in a perk and in an implementation.
- **A static perk method through a type parameter, `Self` and a generic base (#1475).** A
  generic body calls `T.default()` when a constraint of `T`, or a superperk of one, declares
  the static. Each copy calls the static of its type argument: a primitive, a struct, an
  enum, a type behind an alias, an instance of a generic type (`Box@(i32)`) and an array
  (`i32[]`, which has no spelling before a dot; an array target can implement a perk that
  has a static). `Self.make()` in a perk implementation is a static call on the implementing
  type (`Box@(T)` on a generic target); `Self.x()` in any other body is CE4023.
  `Box.default()` on a perk template takes its type arguments from the arguments, then from
  the declared type (CE2060 when neither gives one), and the bound of the implementation is
  checked (CE4006). `T.x()` that no constraint promises is CE2102, with a note at `T` and a
  help that names the perks that declare `static fn x` (before, CE1001 at `T`). A local
  named `T` hides the type parameter. A static method of a perk called on a value of a type
  parameter (CE2008) has the help `call it as 'T.default(...)'`. An instance method of an
  array perk template (`extend@(T: Eq) T[] with Sz`) is now found on an opaque `U[]` in a
  generic body (`a.sz()` with `U: Eq`); before, it was a false CE2008 "undefined function
  'U[].sz'".
- **A default body in a perk (#1476).** A perk method, instance or static, can end in `:`
  and a body. The compiler checks the body one time, at the perk, also when no type
  implements the perk. In the body `Self` is one opaque type that the perk and its
  superperks bound: the body calls `self.x()`, `Self.x()`, the methods and the operators of
  the superperks, and the private functions of the unit of the perk. A field of `self` is
  CE2106, `self.clone()` with no `Clone` in the closure CE4018, `return self` as an owning
  `Self` CE2411, `??` in a default with no channel CE0131, and `self` in a static default
  CE0134. Each fault is reported one time, at the perk; the copies give no second
  diagnostic. `dont_panic` stands on a perk method with a body. A doc block can stand first
  in a default body, and `--warn-unused` reads the names that a default body uses. An
  implementation that writes the method overrides the default. An implementation that omits
  the method gets a copy of the default, with `Self` replaced by its type, and the copy
  runs. The compiler makes the copy only when a call reaches the default: a method call, a
  call in a generic body through a constraint, a call in a method that an operator calls,
  or a call in another default. A default that no call reaches has no compiled copy
  (#1516). This is true for a concrete target, an instance of a generic type, a generic-target
  template (`extend@(T) Box@(T) with P`) and an array-target template
  (`extend@(T) T[] with P`). The copy lives in the unit of the perk, so it calls the private
  functions of that unit also for a private type of another unit. Dispatch is static: a
  default that calls another method of the perk calls the override of the implementation. A
  header-only implementation `extend Point with Tagged` is valid when each method of the perk
  has a default.
- **The module `<default>` (#1477).** `public perk Default: static fn default() Self`. The
  ten number types give zero, `bool` gives `false`, `char` gives `'\0'`, `string` gives
  `""`, and `T[]`, `Maybe@(T)` (`None`), `List@(T)` and `HashMap@(K, V)` give an empty
  value. Call it as `i32.default()`, `List.default()` or `T.default()` under the bound
  `T: Default`. There is no derive: a user type writes `extend Point with Default`.
- **`read_all()` and `read_text(max)` are default methods of `Reader` (#1477).** Each
  `Reader` gets `r.read_all()` and `r.read_text(max)`: `File`, `BufReader@(R)`, `TcpStream`
  and a user type that writes only `read` and `read_bytes`. A generic with the bound
  `R: Reader` calls them too. An implementation that writes its own `read_all` or
  `read_text` overrides the default. The extensions `File.read_all` and
  `BufReader.read_all` are gone; the default method takes their place.
- **The caret of CE4007 is at the program's declaration (#1477).** When the perk
  implementation is in a bundled stdlib module and the extension method is in the program
  (`extend File read_all`), the caret is at the extension method and a note is at the stdlib
  implementation.
- **CE2097 for a perk method and an extension static (#1489, #1504).** A perk method with
  the name of a built-in method that is chosen before a perk method (a method of a string, of
  an array or of a built-in container: `extend string with Sized: fn len() i64`) gave CE0007,
  an internal error at the stdlib link, or compiled and was never called. It is now CE2097 at
  the method name, for a concrete target, an array-target template and a generic-target
  template. A template is judged on its target over its type parameters (`List@(T)`,
  `T[]`), so it is refused with no instance of the target, and with an instance that a
  generic body makes late. A perk method that CE2097 refuses stops the analysis after the
  `shadowing` pass, so a generic function that calls it through a constraint gives no
  CE0149. A default body that the implementation does not write follows the same rule: the
  caret is at the perk of the implementation and a note is at the default. An extension
  static with the name of a built-in static of its type (`extend f64 static from_bits`)
  compiled and was never called; it is now CE2097, with the text of a static perk method.
  The collision of a static perk method with a built-in static moved from the `typecheck`
  pass to the `shadowing` pass. A perk method still replaces a built-in that yields to a
  perk (the derived `hash()` and `clone()`, `eq`, `compare`, `to_str`, the methods of a
  number).
- **A perk implementation names its target through a namespace alias (#1490).**
  `extend sh.Opt with P:` gave CE2001 "unknown type 'Opt'", with a help to add the import
  that was already there. The target is now checked as it is written, as the target of a
  plain extension is, so the program compiles. A target that the alias does not hold
  (`extend sh.Missing with P:`) is still CE2001, with the help of the namespace.
- **A type parameter with the name of a namespace alias is the new error CE3026 (#1494).**
  With `use "spots" as T`, a type parameter `T` (`fn f@(T)`, `struct Box@(T)`,
  `enum Opt@(T)`, `extend@(T) Box@(T)`, `extend@(T) Box@(T) with P`, `fn m@(T)` of an
  extension, a type pack `fn f@(...Ts: Display)`) made `T.` in the body name the type
  parameter in some positions (`T.x()`, `T.Spot(1)`) and the alias in others (`T.LIMIT`,
  `let T.Spot s`). The collision is now refused at the type parameter, with a note at the
  alias, and the analysis stops after the `entrypoint` pass, so the body gives no second
  diagnostic. An alias of another unit is no collision. CE3013 stays for an alias that
  collides with a declaration of the unit.
- **A refused perk implementation mutes the calls of its own instance only (#1492).** A
  refused implementation for a concrete instance (CE4003, CE4015, CE4017 on
  `extend Box@(i32) with P`) muted a call of its methods on every instance of `Box`. A call
  on `Box@(f64)`, which has no implementation, gave no diagnostic. It is now CE2008. A
  refused template (`extend@(T) Box@(T) with P`) still mutes the calls on every instance.
- **Each refused perk implementation mutes the calls of its methods (#1501).** Some refusal
  paths did not record the methods of the refused implementation, so a call of one gave a
  second diagnostic (CE2008) for the same fault. The paths were a concrete implementation
  that a template of another perk refuses with CE4015 or CE4002, a template that a concrete
  implementation of another perk refuses with CE4015, CE4016 for `Drop` on `T[]`
  (`extend@(T) T[] with Drop`, then `xs.drop()`), CE4012, the refusal of a private perk of
  another unit, a duplicate implementation (CE4002), a reference target (CE2420,
  `extend peek Point with P`, keyed by `Point`) and a method with type parameters of its own
  (CE4010). Each refusal now records the methods
  that the implementation writes and the defaults of its perk that it omits, by the key of
  #1492. A call of a method that the implementation does not declare is still CE2008, and a
  call of a method that another implementation gives is still checked.
- **A perk copy whose target grows without end is CE0151 (#1505).** A method of a
  generic-target or array-target perk implementation that calls a method of a larger
  instance of its target (`w.label()` with `let Wrap@(Wrap@(T)) w` in
  `extend@(T) Wrap@(T) with P`) made copies with no end. The compiler stopped with an
  internal error (CE0000) in the emitter, and an array target (`T[][]` in `extend@(T) T[]
  with P`) did not stop. It is now CE0151 at the call that asks for the larger copy, with a
  note at the first call of the chain, as for a generic function. Two perk templates that
  call each other on a larger instance are one chain and give one CE0151. A default
  body of the perk (`let Wrap@(Self) w`) and an operator (`==` through `Eq`) are in the rule
  too; an operator has its site at the method. A method that uses the larger instance and
  calls no method of it still compiles. A later refusal is silent only when it is at a
  growing call of a reported cycle: two chains through one call (`Wrap@(i32).a` and
  `Wrap@(string).a`) give one CE0151. A template that only started a reported chain, and
  grows through a call of its own, keeps a CE0151 of its own.
- **A growing perk chain names the same copy as a function chain.** The growth rule counts
  each copy of a perk template, also a copy cut for an instance that the program names.
  So CE0151 refuses the ninth copy of the chain, as for a generic function: the message
  names `Wrap@(...)` with nine levels, not about eighteen. In a chain of two templates, or
  of a template and a generic function, the CE0151 can now name the other template, at its
  own call.
- **Each growing call of a perk template gets its own CE0151 (#1518).** Two methods of one
  generic-target perk implementation that each call themselves on a larger instance gave one
  CE0151, and the second fault was not shown. The copy of the template is the same for the
  two methods, so the second chain met a copy that the first chain refused, and the growth
  rule said nothing. The rule now reads the chain of each method of a perk copy, as it reads
  the chain of a generic function, and a perk chain gives the CE0151 of its function twin.
  Two methods that each call themselves on a larger instance are two faults, also when one
  of them is a default of the perk. Two calls of one method (`w.deep() + w.deep()`) are one
  fault, and two methods that call each other (`w.b()` in `a`, `w.a()` in `b`) are one
  fault. A method that does not grow, beside a growing one (a method that rotates its type
  arguments), gets no CE0151; it got a false one before. A call that only reaches a growing
  method (`w.b()` in `a`, where `b` grows) gets no CE0151 of its own; it got one before. One
  difference from a function chain stays: when no method grows on its own and a method only
  calls another method on a larger instance, each copy (which holds every method) names a
  larger copy, and the chain of the copies is refused at its ninth copy with one CE0151 at
  that call, also when the type argument doubles at each step, when the method names two
  different larger copies, and when another method of the template calls itself on a
  rotated instance (`Two@(R, L)`).
- **The note of a perk chain that a function or another perk enters is at the call in
  main.** When main calls a generic function (`go(p)`) whose copy calls the perk method,
  or calls a method of another perk template that calls it, the CE0151 had no note, or a
  note at the call in the template. The copy that no call reaches now waits until the
  copies of the same round are checked, and a copy that only a type argument names gives
  its place in the chain to a call that main starts. The note is now at the call in main,
  as for a chain of generic functions.
- **The CE4022 of a refused derived `Ord` names the held type (#1491).** A struct `S` with a
  derived `Ord` that holds a type `X` with an explicit `Ord` and no `Eq` is refused at
  `@(T: Ord)`, and the CE4022 of `X` is the one diagnostic. The refusal was recorded against
  each type with an explicit `Ord` and no `Eq`, also a type that `S` does not hold. When the
  refusal stops the analysis (`Sorted@(S)`), a CE4022 came for each such type. The refusal is
  now recorded against the held type that the derived walk names, and only that type.
- **A call of a method that an implementation misses gives no second diagnostic.** An
  implementation that misses a method of its contract is CE4005. A call of that method
  (`p.name()`, or `Point.make()` for a static) also gave CE2008 or CE2102 for the same fault.
  The CE4005 is now the one diagnostic. A call of a method that no contract of the type
  declares, a call on a type that does not implement the perk, and a call on an instance
  that fails the target bound of a template implementation are still CE2008.
- **A bound that names no perk gives one CE4003.** With no `use <default>`,
  `fn mk@(T: Default)() T` gave CE4003 at the bound and then CE2102 for `T.default()` in the
  copy `mk@(i32)`. A bound such as `T: Nmd` gave CE4003 and then CE2008 for `x.name()`. A
  parameter with such a bound now promises every perk in the check of the template, so a
  call, a hole, `clone()` or an operator on it adds nothing, and the copies report nothing.
  The template is now checked, so a fault of its body that does not involve the bound
  (`let i32 y = "s"`) still shows.
- **A subperk that declares a method of its superperk gives one CE4015 (#1493).** With
  `perk Sub: Base` where both perks declare `name`, a type that implements both perks gave
  a second CE4015 at an implementation, and in one order of the `extend` blocks a CE4022
  too. The CE4015 at the perk definition is now the one diagnostic. A clash with a perk of
  another hierarchy is still CE4015 at the implementation.
- **No false CE4004 for a perk method name that the contract declares more than one time
  (#1495).** The second and each later declaration of one name is CE0101. An
  implementation that agreed with one of the dropped declarations was judged against
  another one and got a CE4004. Each declaration as written is now a candidate, so such an
  implementation adds nothing. An implementation that agrees with no declaration is still
  CE4004.
- **The help of CE4004 writes the contract method as the source must write it (#1496).**
  The help dropped the `static` marker and the receiver mode. It now says
  `'A' requires static fn make() Point` and `'A' requires fn join(poke self, Point other)
  Point`, and it writes `nom` before a parameter that the contract takes with `nom`.
- **CE2060 names a static as a static method (#1497).** The text said "generic function"
  for every callee. For a static perk method, an extension static and a built-in static
  (`Tag.default()`, `Tag.fresh()`, `List.new()`) it now says "cannot infer type arguments
  for static method 'Tag.default'". A generic free function keeps "generic function".
- **Libraries and the cache (#1474-#1477).** The interface digest of a perk holds its
  superperks, the static marker of each method and the digest of each default body, so an
  edit of a default body rebuilds the unit of the perk and each unit that depends on it. A
  copy of a default is not a part of the interface of the unit of the perk, and the record
  of a reused stdlib or library unit holds each default that its body calls, so the next
  build makes the copy again (#1516). The library manifest records the superperks as the
  library writes them (`"parents"`, with the qualifier of a perk of another unit:
  `p.Named`), the static marker (`"static"`) and the default marker (`"default"`) of a
  method. `--lib-info` prints `perk Loud: Named:`, `perk Source: io.Reader:`, `static fn`,
  `(default)` after a method with a default body, and a bundle and a header-only
  implementation with no last colon (`perk Key: Hashable + Eq`, `extend Point with Key`), in
  both halves. The fixtures of a library perk are `tests/libs/perks/`.

#### BREAKING changes of the perk contracts

Each of these compiled before, or gave another diagnostic:

- `Self` in a user perk was CE2001, and a declaration named `Self` was legal; both are now
  CE4023 (#1473).
- A type parameter named `Self` (`fn f@(Self)()`, `struct Box@(Self)`,
  `extend@(Self) Box@(Self)`) compiled; it is now CE4023 at the type parameter, with a help
  to rename it (#1475).
- A type with an explicit `Ord` and no `Eq`, written or derived, is now CE4022 (#1474).
- A constraint or a subperk that adds a perk with a method `eq` beside `Ord` is now CE4015,
  because `Eq` is in the closure of `Ord` and declares `eq` (#1474).
- A `static` in a perk implementation was always CE4014; CE4014 now means a disagreement of
  the static markers (#1475).
- A perk contract or a perk implementation with two methods of one name compiled; it is now
  CE0101 at the second one (#1475).
- A type parameter in a value position (`let i32 y = T`) was CE1001; it is now CE2105
  ("'T' is a type, not a value"). `Self.x` on a target that is no enum (a struct, an array, a
  primitive) is CE2105 too (#1475).
- The message of CE2097 is neutral for every collision with a built-in, an extension method
  included: "method 'hash()' collides with the built-in 'i32.hash()'" (before: "extension
  method 'hash()' conflicts with ...") (#1475).
- An extension static with the name of a built-in static of its type
  (`extend f64 static from_bits(u64 bits) f64`, also `f32.from_bits`, `char.from_u32`,
  `string.from_bytes`) compiled; it is now CE2097 (#1489).
- A perk method on an array target or a container target with the name of a built-in method
  (`extend i32[] with Counted: fn len() i32`, `extend@(T) List@(T) with P: fn len() i32`)
  compiled; it is now CE2097 (#1504). On a string target it gave CE0007.
- A type parameter with the name of a `use ... as` alias of its unit compiled on `main`
  (each `T.` in the body took the alias); it is now CE3026 at the type parameter (#1494).
- `Self.Some(1)` and `Self.Nothing` in an implementation on an enum were CE1001 at `Self`;
  they are now the variants of the enum, on a generic enum target too (#1475).
- A static perk method on a template target (`extend@(T) Opt@(T) with P`,
  `extend@(T) List@(T) with P`) with the name of a variant or of a built-in static
  (`List.new`) compiled; it is now CE2103 or CE2097 (#1475).
- A perk method with a body was CE6001 ("unexpected token ':'"); it is now a default body
  (#1476).
- The message of CE6111 for a perk method names "a perk method with no body" (before: "a
  perk contract method"), and the help also says to give the method a default body (#1476).
- An implementation that omits a method with a default body was CE4005; it now gets a copy
  of the default. A header-only implementation of a perk whose methods all have a default
  was CE4005 too; it is now valid (#1476).
- An extension method with the name of an omitted default on the same type was CE4005; it
  is now CE4007, with the caret at the perk name of the implementation (#1476).
- Two perks that each give a type one name through an omitted default were CE4005; it is
  now CE4015 at the perk name of the second implementation (#1476).
- The manifest METHOD record has a new optional key, `"default"` (#1476). The `"parents"`
  of a perk record holds the written spelling, so a superperk of another unit keeps its
  qualifier (#1477).
- The free functions `read_all@(R: Reader)(poke R r)` and
  `read_text@(R: Reader)(poke R r, i64 max)` of `<io/contracts>` are gone. Write
  `r.read_all()` and `r.read_text(max)`, the default methods of `Reader`. A free call is now
  CE2008 (#1477).
- An extension method `read_all` or `read_text` on a type that implements `Reader` is now
  CE4007: the two names are methods of `Reader`, so the extension gives the name a second
  home. Move the method into `extend T with Reader:`, where it overrides the default, or
  rename it (#1477).
- The mode of each parameter of a perk method is part of the contract, as the receiver mode
  is. An implementation that writes a parameter without `nom` where the contract writes
  `nom`, or with `nom` where the contract does not, compiled; it is now CE4004 at the
  implementation, and the help writes the contract with its modes (#1511).
- A call of a perk method that CE4004 refuses (a type, receiver or parameter-mode mismatch)
  or that CE0133 refuses (an error channel that the contract does not have, or that the
  implementation omits) gave a second diagnostic: CE2006, CE2427, CE2008 or CE2035 at a
  direct call, and the internal error CE0149 when a generic body called the method through a
  constraint. CE4004 or CE0133 is now the one diagnostic; the arguments of the call are still
  checked (#1511).
- A perk implementation on an iterator (`extend@(T) Iterator@(T) with P`,
  `extend Iterator@(i32) with P`) was CE2001 "unknown type 'Iterator'", also with
  `use <collections/iter>`. It is now CE4025 at the target: an iterator is a target of an
  extension method, but not of a perk implementation. The help writes the method as an
  extension method (#1515). A name in the item type that names no type
  (`Iterator@(Strnig)`) is CE2001 beside the CE4025.
- A call `i32.default()` with no `use <default>` is CE2102 as before, but the help now names
  the import (add `use <default>`) and not an `extend ... static` declaration. The rule
  applies to each static method of a perk that a source stdlib module declares and the unit
  does not import. CE4003 for a perk that no unit declares (`@(T: Default)`,
  `extend Point with Default`, `@(W: Writer)`) gets the same help when a source stdlib
  module declares the perk. The codes and the positions do not change (#1517).

### Added

- **The module `<math/int>`: integer helpers on the eight integer types.** `a.gcd(b)`,
  `a.lcm(b)` and `a.checked_lcm(b)` give a result in the unsigned twin of the type (`i32`
  gives `u32`), so the magnitude of the smallest signed value fits. `a.pow(e)` takes a
  `u32` exponent, with `checked_pow`, `saturating_pow` and `wrapping_pow`. `pow` and `lcm`
  follow the overflow mode of the build, as `*` does; the other methods never fail.
  `a.clamp(lo, hi)` puts the bounds in order first. `a.swap_bytes()` gives the bytes in the
  reverse order. The methods need no `use`, and a program loads the module only when it
  calls one of them. An extension on an integer type with one of these names is now
  CE2097, as an extension named `abs` already is.
- **The module `<cli/term>`.** `Term` is one output stream. `Term.stdout(choice)` and
  `Term.stderr(choice)` decide one time if colour is on. The choice is `always`, `never`
  or `auto`. With `auto`, they read `NO_COLOR`, `CLICOLOR_FORCE`, `TERM` and `isatty`.
  `width()` and `height()` give the size of the window now. `Term.plain()` and
  `Term.forced()` read no environment. `Style` and `Colour` describe the look of a text.
  `paint` writes the SGR codes. `graphemes` gives the grapheme clusters of a text
  (UAX #29). `width`, `width_cjk` and `visible_width` give the columns that a text takes.
  `truncate`, `truncate_with`, `pad_right` and `pad_left` cut and pad by columns. They keep
  the escape sequences of a painted text. `unicode_version` gives the version of the
  generated Unicode data (18.0.0).
- **The tool `unicode-tables`** (`toolchain/bin/unicode-tables`) and the module
  `<toolchain/unicode>`. The tool writes the Unicode table of `<cli/term>` and its
  conformance fixture from the Unicode Character Database files.
- **`TIOCGWINSZ` in `<sys/platform>`.** The `ioctl` request that reads the size of the
  terminal.
- **The module `<cli/args>`.** A command-line parser with the GNU rules. A program declares
  a `Command` table (flags, options, positionals, commands and subcommands). `parse` gives
  `Matches` or an `ArgsError`, and `parse_or_exit` prints the help or the usage error and
  stops. The help and the usage errors come from the table.
- **`slib-info` reads its command line with `<cli/args>`.** The help and the usage errors
  have the new form. `--color WHEN` (two words) is now correct, as is `--color=WHEN`. The
  exit codes and the report are the same.
- **The generator `Rng` in `<random>`.** `Rng.from_seed(u64 seed)`, `next_u64`, `next_f64`,
  `range(i64 min, i64 max)` and `fill(poke u8[] buf)`. The algorithm is xoshiro256** with a
  SplitMix64 seed. A seed gives the same sequence on every platform. `Rng` is not safe for
  cryptography. `rand` and `srand` do not change.
- **The module `<random/secure>`.** `fill_secure(poke u8[] buf)`, `secure_bytes(i64 n)` and
  `secure_u64()` give random bytes from the operating system (`getentropy()`), safe for
  cryptography. A negative count and a failure of `getentropy()` give `StdError.Error`.
- **The module `<crypto/hmac>`.** `hmac_sha256(u8[] key, u8[] message)` and
  `hmac_sha512(u8[] key, u8[] message)` give the HMAC tags of RFC 2104 as 32 and 64 bytes.
  `tags_equal(u8[] a, u8[] b)` checks two tags with no early exit.
- **The module `<crypto/sha2>`.** `sha256(u8[] data)` and `sha512(u8[] data)` give the
  SHA-256 and SHA-512 digests of FIPS 180-4 as 32 and 64 bytes. `Sha256` and `Sha512` take
  the bytes in pieces: `Sha256.new()` or `Sha512.new()`, `update`, and `finish`.
- **The module `<encoding/crc32>`.** `crc32(u8[] data) u32` gives the CRC-32 of gzip, zip
  and PNG. `crc32_update(u32 crc, u8[] data) u32` continues a CRC over more bytes, with
  the meaning of `crc32` in zlib: `crc32(d)` is `crc32_update(0, d)`.

### Fixed

- **A type parameter is not a private type of the program (#1510).** A program that
  declares a private struct `T` and imports a public generic `Box@(T)` got CE3009 in the
  imported unit: the leak rule read the type parameter `T` as the struct of the program.
  The leak rule (CE3009) now skips each type parameter of the declaration that it checks:
  a generic struct, enum, function, extension or implementation method. The same is true
  in one unit: a private struct `T` beside a public `Box@(T)` no longer gives CE3009.

- **The cache key of a perk holds the receiver mode of each contract method (#1498).** An
  edit of only `peek self`, `poke self` or `nom self` in a contract method did not rebuild
  a unit that uses the perk and implements nothing. The key of a function, of an
  implementation method, of an extension method and of a contract method now takes the
  receiver from one function.

- **A HashMap key with no hash is one diagnostic.** The key rule of a `HashMap@(K, V)` is
  judged one time, where the type is written. The copy of a generic function or of a
  generic implementation does not judge it again. Before, `use <default>` beside a
  `HashMap@(Bad, i32)` gave CE2054 and CE0149 in `<default>` before the CE2054 of the
  program, and `fn mk@(T)() List@(T)` called with such a type gave CE0149. A type argument
  written in a call (`mk@(HashMap@(Bad, i32))()`) is a written type, so its key rule is now
  judged at the call: one CE2054 there. BREAKING: such a call gave only CE0149 before.

- **CW3002 sees a stdlib export that a user unit re-exports.** A unit that imports a user
  unit or a library unit with `public use <collections/iter>`, and declares its own `filter`,
  now gets CW3002, as with a direct `use <collections/iter>`. The warning reads the same
  reach as name resolution: a chain of `public use` through user, library and stdlib units.
  BREAKING: a program that compiled with no warning can now get CW3002 and exit 1.

- **A read of a part of a constant no longer copies the constant (#1487).** `TABLE[i]` and
  `ORIGIN.x` copied the whole constant into a local at each read. They now read the
  constant in place, from one read-only global of the module.
- **`<cli/term>` no longer copies its Unicode table (#1508).** A call on a text with a
  non-ASCII character copied the whole table into dynamic arrays. The module now reads
  the constant arrays in place.

## [0.18.1] - 2026-12-10

Sushi has types for time and dates. `<time>` has `Duration`, a signed span in `i64`
nanoseconds, and `Instant`, a point on the monotonic clock. The new module `<time/date>`
has `DateTime`, an instant in UTC with its civil parts, and RFC 3339 text in both
directions. One `sleep(Duration)` replaces the four sleeps of `<time>`, so a program that
calls `sleep`, `msleep`, `usleep` or `nanosleep` needs a change.

### Added

- **`Duration`, `Instant` and `now_ns()` in `<time>`.** `Duration` is a signed span of
  time in `i64` nanoseconds (about 292 years in each direction). Make one with
  `Duration.zero()`, `from_secs`, `from_millis`, `from_micros` or `from_nanos`. `plus`,
  `minus`, `times` and the `from_*` statics saturate at the `i64` limits: they never wrap
  and never stop the program. `as_secs`, `as_millis`, `as_micros` and `subsec_nanos`
  truncate toward zero; `as_nanos`, `as_secs_f64` and `is_negative` complete the set. A
  `Duration` prints in seconds with the fraction (`1.5s`, `0s`, `-0.25s`), and `==` and
  `<` compare two durations. `Instant` is a point on the monotonic clock:
  `Instant.now()`, `elapsed()`, `since(earlier)` (it can be negative) and `plus(d)`.
  `now_ns()` reads the wall clock in nanoseconds. Both structs are opaque.
- **The module `<time/date>` with a UTC `DateTime`.** A `DateTime` is an instant: the unix
  seconds and the nanoseconds of the second, always UTC. Local time zones are not in this
  version. Make one with `DateTime.now()`, `from_unix(secs)`, `from_unix_nanos(nanos)`
  (the division rounds down, so `-1` is 1969-12-31 23:59:59.999999999) or
  `from_civil(year, month, day, hour, minute, second, nanosecond)`, which gives
  `DateError.OutOfRange` for a part out of its range (February 29 only in a leap year).
  `year()`, `month()`, `day()`, `hour()`, `minute()`, `second()`, `nanosecond()`,
  `weekday()` and `unix()` give the parts in the proleptic Gregorian calendar. `plus`,
  `minus` and `since` take or give a `Duration` and saturate. `==` and `<` compare two
  instants. `public enum Weekday` has `Monday` to `Sunday`. `to_rfc3339()` and `"{t}"`
  write RFC 3339 text in UTC with `Z` (`2026-12-09T20:55:00.5Z`; the fraction has no
  trailing zeros). `DateTime.parse_rfc3339(text)` reads `YYYY-MM-DDTHH:MM:SS`, an optional
  fraction of 1 to 9 digits, and `Z` or an offset `+HH:MM` / `-HH:MM`, and converts to UTC.
  It gives `DateError.Syntax(at)` with the byte offset of the first byte that does not fit,
  and `DateError.OutOfRange` for a part out of its range (second 60 included).

### Changed

- **The four sleeps of `<time>` are one `sleep(Duration)`.** `sleep(Duration d)` answers
  `Result@(Duration, StdError)`: `Duration.zero()` when the sleep is complete, the
  remaining time when a signal stops it, and `StdError.Error` for a negative duration.
  `nanosleep`, `msleep`, `usleep` and the old `sleep(i64)` are removed. To change old code:
  `sleep(n)` becomes `sleep(Duration.from_secs(n))`, `msleep(n)` becomes
  `sleep(Duration.from_millis(n))`, `usleep(n)` becomes `sleep(Duration.from_micros(n))`,
  and `nanosleep(s, ns)` becomes `sleep(Duration.from_secs(s).plus(Duration.from_nanos(ns)))`.
  The remaining time is a `Duration`: compare it with `Duration.zero()`, not with `0`. It
  no longer stops at the `i32` maximum of microseconds. BREAKING.

## [0.18.0] - 2026-12-09

Strings are UTF-8 values with views. Every `string` holds valid UTF-8. A slice `s[a..b]`
and each string method that answers a part of its receiver give a borrowed view with no
copy. The new `char` type is one Unicode scalar value: `s[i]` gives a `char`, and a
single-quoted literal writes a `char`. `split`, `lines`, `split_whitespace` and `chars`
answer lazy iterators. An iterator has `next()`, six new adapters and extension methods,
and a `List@(T)` takes a slice. Each length, count and index is an `i64`. The default
overflow mode is `wrap`, and `--overflow=trap` is a check mode. A program can link a C
library with a `link` clause, and `!` marks a function that never returns. Most of the
stdlib is now Sushi source, and `<io/fs>` has one-shot helpers, temporary files and
`copy_tree`, beside the new `<io/glob>`. A `.slib` is always a source library, and a
`.slib` of 0.17 needs a rebuild. Many of these changes are breaking: each such entry is
marked BREAKING.

### Added

- **The module `<io/glob>` with `matches(pattern, path)` and `glob(pattern)`.** The pattern is
  split at `/`. In a component, `*` matches zero or more characters, `?` matches one
  character, and a component that is exactly `**` matches zero or more whole components. A
  `*`, a `?` or a `**` does not match a name that starts with `.`. The time of `matches` is
  O(n * m) at most. `glob` walks the file system and gives the sorted matching paths with no
  duplicate. A `**` does not go through a symbolic link to a directory.
- **`copy_tree(src, dst)` in `<io/fs>`.** It copies a directory tree to a path that does not
  exist. A file keeps its permission bits, a directory gets the bits of its source, and a
  symbolic link is made again as a link. A source that is not a directory, a destination
  inside the source, and a destination that exists are refused before any copy.
- **Temporary files in `<io/fs>` and `<io/files>`.** `temp_dir()` gives `$TMPDIR` or `/tmp`.
  `create_temp(prefix)` makes a file with the bits 0o600 and gives the open `File` and its
  path; the caller removes it. `create_temp_dir(prefix)` gives a `TempDir`, an opaque struct
  that removes its tree when it is dropped, or at once with `remove()`. The primitives are
  `fd_mkstemp` and `mkdtemp` in `<io/files>`. A prefix with a `/` is refused.
- **One-shot file helpers in `<io/fs>`.** `read_to_string`, `read_bytes`, `write_string`,
  `write_bytes` and `append_string` take a path, do one job, and close the file. All of
  them answer `IoError`, and a close that fails is an error. `read_to_string` gives
  `IoError.InvalidUtf8` with the offset of the first bad byte.
- **`symlink`, `readlink`, `readlink_bytes` and `chmod` in `<io/files>`.** `symlink` makes a
  link, `readlink` gives its target with each bad byte sequence repaired to U+FFFD,
  `readlink_bytes` gives the exact bytes, and `chmod` sets the permission bits. All of them
  answer `FileError`.
- **The test runner can find a read or a write outside a heap block (#1399).** The new
  fixture directive `EXPECT_NO_OVERREAD` runs the interposer run of the leak gate in a
  guard mode (`SUSHI_LEAKCHECK_GUARD=1`). In that mode each block that the program
  allocates comes from `mmap`, ends exactly at the end of its last page, and the next page
  is `PROT_NONE`. A read or a write one byte past the end stops the program, and the runner
  reports a failure that names the guard mode. The leak count and the double-free report
  do not change in the mode. The mode costs one `mmap` for each allocation, so a fixture
  opts in: the fixture of #1396 and 17 fixtures that index, slice or grow strings and
  dynamic arrays. If the fix of #1396 is reverted, its fixture fails in the guard mode.
- **The test runner can run the corpus at one optimization level (#1403).** `python tests/run_tests.py --opt O2` builds each fixture at `O2`, unless the fixture spells `--opt` or has the new directive `NO_OPT_FLAG`. At a level other than the compiler default, a fixture with `EXPECT_IR_HOLDS`, `EXPECT_IR_LACKS` or `EXPECT_IR_FUNCTION` is not applicable. A nightly workflow runs the corpus at `O2` on Linux.
- **`fd_write_parts`, `fd_pwrite_parts` (`<io/files>`) and `sock_send_part` (`<net/socket>`) take the part size as an argument (#1386).** `fd_write`, `fd_pwrite` and `sock_send` call them with the 1 GiB limit of one system call. A fixture calls them with a part of a few bytes, so the suite now tests the loop over the parts. A part less than 1 stops the program with RE2026.
- **Checked, saturating and wrapping methods on each integer type (#1449).**
  `checked_add`, `checked_sub`, `checked_mul`, `checked_div`, `checked_rem` and `checked_neg`
  give `Maybe@(T)`: `Maybe.None()` on an overflow, on a division by zero and on the smallest
  signed value over -1. `saturating_add`, `saturating_sub` and `saturating_mul` clamp the
  result to the range of the type. `wrapping_add`, `wrapping_sub`, `wrapping_mul` and
  `wrapping_neg` lose the bits that leave the type. Each method gives the same result in
  `--overflow=trap` and in `--overflow=wrap`, and no method stops the program. They need no
  `use`.
- **`s.is_ascii()` of a `string`.** It answers `true` when every byte of the string is below
  0x80, and `true` for the empty string. When the ASCII bit of the string is set, the answer
  comes with no scan. Else the method reads 8 bytes at a time and stops at the first byte
  at or above 0x80. It needs no `use`.
- **`StringBuilder.push_char(c)`** appends one `char` as its 1 to 4 UTF-8 bytes. See the
  `StringBuilder` entry under Changed.
- **The error codes CE3024, CE3025 and CE0165.** CE3024: an `opaque` marker on a struct
  outside a bundled stdlib module. CE3025: a construction with fields, or a field read,
  write or destructure, of an `opaque` struct outside its unit. CE0165: a call of a
  stdlib-only intrinsic (`__sushi_string_repaired`, `__sushi_string_from_valid_bytes`)
  outside a bundled stdlib module.
- **`it.next()` reads one item of an `Iterator@(T)`.** It answers `Maybe@(T)`: the next
  item, or `None` at the end and at each call after the end. It moves the cursor, so the
  receiver is a `let` or a `poke` parameter. A plain parameter is CE2422 and a `peek`
  parameter is CE2408, because each is read-only. A call on a temporary
  (`a.iter().next()`) is CE2429; before, it was CE2008. Over a `peek` item the answer is a
  borrow, as the item of a walk is.
  - Over an iterator that borrows a container (`xs.iter()`), the answer borrows the
    container. A change of the container while the answer lives is CE2412. Two calls in
    one statement are legal.
  - Over an iterator that owns what it walks (for example, the iterator that a function
    answers), the answer borrows the iterator. A second `next()` while the first answer
    lives is CE2412, and two calls in one statement are CE2403.
  - When a `foreach` walks a `let` or a `poke` parameter that holds an iterator, the body
    can call `next()` on that iterator, and the walk and the body take turns. The call
    ends the item of the round: a use of the item after the call is CE2412.
  - An item that lends one part and owns a resource in another part (a `zip` of
    `xs.iter()` and a `map`) is CE2419. Call `.clone_each()` first, and call `next()` on
    that iterator.
- **`extend Iterator@(T)` is a legal extension target.** After `use <collections/iter>`, a
  program can write an extension method on an iterator: `extend Iterator@(i64) sum(nom
  self) i64:`. Before, the target was CE2001. A bare or a bounded name as the item
  (`Iterator@(T)`, `Iterator@(T: Display)`) is a template: it applies to every iterator,
  in each item mode, and `T` is the value type of the item. A call makes the copy of the
  template. Any other item names one iterator type, its item mode included:
  `extend Iterator@(peek string)` does not apply to `Iterator@(string)`. A template and a
  concrete target of one name in one unit are CE0101.
  - A `nom self` receiver takes a lent iterator, as a `nom Iterator@(T)` parameter does.
    The call holds the owners of the iterator, so an argument of the same call that
    changes an owner is CE2407. The body can walk `self`, adapt it and give it on. Every
    other escape of `self` (a store, an owned return, a push, a capture) is CE2411.
  - A `poke self` receiver can call `self.next()`, and the caller walks on from where the
    method stopped.
  - A static method on an iterator target is CE2104: `Iterator.name()` reaches only the
    built-in statics, so no call can reach it.
  - A built-in method is always chosen first, so an extension of an iterator named
    `next`, `clone` or the name of an adapter (the six new adapters below included) is
    CE2097.
- **Six lazy adapters: `take`, `skip`, `step_by`, `chain`, `take_while` and `flat_map`.**
  An iterator now has fourteen built-in adapters, and they need no import. Each new
  adapter answers a new iterator and does no work until a walk asks for an item.
  - `it.take(n)` gives the first `n` items, and `it.skip(n)` gives the items after the
    first `n`. `it.step_by(n)` gives the first item, then each n-th item. The count takes
    each integer type. No adapter stops the program: `take(n)` with `n` of 0 or less
    gives no item, and `skip(n)` with `n` of 0 or less skips none. A step of `step_by`
    that the compiler can read (a literal, a constant, or an expression of them) and that
    is 0 or less is the new CE2131. A step below one that the compiler cannot read takes
    a step of 1.
  - `it.chain(nom other)` gives the items of `it`, then the items of `other`. The two
    iterators give items in one mode: `Iterator@(peek string)` chained with
    `Iterator@(string)` is CE2006. A `chain` of two borrowed iterators borrows the owners
    of both.
  - `it.take_while(nom pred)` gives the items up to the first item for which `pred`
    answers `false`.
  - `it.flat_map(nom f)` gives the items of each iterator that `f` answers, one iterator
    after the other. The items are owned, because `flat_map` drops each inner iterator
    when it ends. `f` must answer an owned iterator: an iterator that borrows (`xs.iter()`
    of a captured list) is CE2411. An inner iterator with `peek` items of an owning type
    is CE2129: write `.clone_each()` at the end of the function.
  - `take`, `skip`, `step_by`, `chain` and `take_while` keep the item mode of the
    receiver. An adapter over a borrowed iterator borrows the same owners.

- **The `char` type.** A `char` is one Unicode scalar value, written in single quotes:
  `'a'`, `'é'`, `'\n'`, `'\u00e9'`. A char literal takes the escapes of a string. An empty
  literal and a literal of two or more characters are CE6018. A char compares by code
  point (`== != < > <= >=`), is a `match` scrutinee with char arms and ranges
  (`'a'..='z'`), is a HashMap key, and prints as the character. A char in a struct or a
  container prints in single quotes. It is no number: `c + 1` is CE2518. `c as u32` gives
  the code point, and `char.from_u32(v)` answers a `Maybe@(char)`: `None` for a surrogate
  and for a value above `0x10FFFF`. The methods are `is_ascii`, `is_whitespace`,
  `is_digit(base)`, `is_ascii_alphabetic`, `to_ascii_lower`, `to_ascii_upper`, `utf8_len` and
  `to_str`. A char does not cross the C boundary (CE5003), and the help gives `c as u32`
  and `char.from_u32(v)`. `char` is now a type name, so a function or a local with the name
  `char` is CE6001. BREAKING.

- **The escapes `\{` and `\}` give a literal brace.** `"\{x\}"` is the text `{x}`, and a
  `\{` never opens a hole. A match arm takes them too (`"\{x\}" ->`), and the help of
  CE2123 now gives this form.

- **A string literal can stand in an interpolation hole.** `"{parts.join(", ")}"` is
  legal. The lexer reads each hole, so the quote that opens a string in a hole does not end
  the outer literal, and a brace or a quote in that string does not close the hole.
  Strings in holes go three deep. A fourth string is a parse error, and the help says
  that strings in holes go only three deep. When a string in a hole has no closing quote,
  the help says that the hole has no closing `}`. A diagnostic in a hole points at its own
  line and column in the file. Before, a double-quoted string in a hole ended the outer
  literal, and the help said to use single quotes in the hole.

- **`s.get(i)` reads the char at character index `i` and never stops the program.** It
  answers a `Maybe@(char)`: `Some` of the char, or `None` when `i` is outside
  `0 <= i < len()`. It is the twin of `s[i]`, and its index takes each integer type, as
  the index of `s[i]` does.

- **`s.get(a, b)` reads the characters `a..b` of a string and never stops the program.**
  It answers a `Maybe@(string)`: `Some` of a view of the string, or `None` when
  `0 <= a <= b <= len()` is false. `a == b` gives an empty view. The bounds are character
  indexes, and each takes each integer type. The payload follows the rules of the other
  string views (under Changed), and `.realise("")` gives an owned copy. It is the twin of
  the slice `s[a..b]`. The count of the arguments selects `get(i)` or `get(a, b)`, and
  CE2009 gives both counts.

- **The open slice `x[a..]`.** `x[a..]` is a view of the elements from `a` to the end, on
  an array, a `List@(T)` and a `string`. The end is `len()`, and only the start is checked:
  a start outside `0 <= a <= len()` stops the program with RE2028. On a string the start
  is a character index, and the end is the end of the bytes, so no scan finds the end.
  `rest := rest[n..]` replaces `rest := rest[n..rest.len()]`. A range with no end is legal
  only in the index of `[]`: `x[a..=]` and `foreach(i in 5..)` are CE6001.
- **A slice of a `List@(T)`, and the lend of a `List@(T)` as a `T[]`.** `xs[a..b]` on a
  `List@(T)` gives a borrowed `T[]`, as on an array. A whole `List@(T)` is lent as a `T[]`
  at a plain or a `peek` parameter of the type `T[]`, and at the plain or `peek` receiver of
  a `T[]` method when no method of the `List` has the name (`xs.min()`). The lend copies
  nothing and is a borrow, as a slice is. It is never at a `nom` or a `poke` position
  (CE2006 at a parameter, CE2008 at a receiver, each with the lend rule as help), and never
  across element types. Each combinator of `<collections/iter>` now has one body, on `T[]`:
  the free functions take a `T[]` (and `zip` a `U[]`, `unzip` a `(T, U)[]`), so they take
  a list and an array alike (`zip(xs, arr)`). A function value of the type
  `fn(List@(T), ...)` no longer takes them: `let fn(List@(i32)) -> i32 g = total` is now
  CE2002. BREAKING.

- **A `nom Iterator@(T)` parameter of a user function takes a borrowed iterator.** The
  caller gives it with `nom`: `count(nom names.iter())`, and a `let` that held it is spent.
  An owned iterator (`nom 0..3`) is legal too. The callee can walk the parameter, adapt it,
  give it on and drop it. A store in a field, a return as an owned value, a returned clone,
  a push into a container and a capture are CE2411, with a help that names the parameter.
  A `peek` return can give back the parameter or a lazy adapter over it, and the answer
  borrows the owner of the caller's argument (`evens(nom xs.iter())` freezes `xs`); an owned
  argument gives no owner. The call holds the owners of the argument, because the callee
  walks their storage: an argument of the same call that changes an owner is CE2407
  (`sum_into(nom xs.iter(), poke xs)`). Only a `nom` parameter whose WRITTEN type is
  `Iterator@(...)` takes a borrowed iterator: a generic `nom T` does not, also at
  `T = Iterator@(...)` (CE2411 at the call), and such a generic cannot become a function
  value of type `fn(nom Iterator@(...)) -> ...` (CE2093). Before, every user function
  refused a borrowed iterator with CE2411.

- **A program can link a C library.** A `link` clause on an `unsafe external` block names
  the C libraries that the block needs: `unsafe external "C" link "z" as zlib because
  "...":`. The compiler collects the clauses of every block of the program and gives each
  library to the linker one time (`-lz`). The new flag `sushic -L <dir>` adds a search
  directory. A name is the name for `-l`: CE5017 refuses an empty name, a `/`, white space
  and a leading `-`, CE5018 refuses a file name (`libz.so`), and CE5019 refuses a name two
  times in one clause. When the linker cannot find a library, CE3008 has a note at each
  clause that asked for it. `link` stays an identifier everywhere else. The
  `-lm` of the driver is now a library of the C runtime in the link plan (`m` on Linux), and
  `<math>` writes `link "m"`.

- **`!` marks a function that never returns.** `fn fail(string msg) !:` and the extern
  `fn exit(i32 code) ! = "exit"`. A statement that calls a `!` function ends the path: the
  function needs no `return` after it (no CE0107), a statement after it is CE0140, and no
  drop runs after it. A `!` body that can reach its end is CE0159, and a `return` in it is
  CE0160. `!` is a return marker and not a type: every other position is CE0161, and
  `! | E` is CE0162. A `!` call is legal only as a statement (CE0164), and a `!` function
  is not a value (CE0163). In an expression, `!` is still the NOT operator. The design record is
  `docs/design/never-return.md` (#1325).
- **`exit` of `<sys/process>` is Sushi source**, declared `public fn exit(i32 code) !`. A
  function that ends with `exit(...)` needs no `return` after it. A statement after
  `exit(...)` in its block is now CE0140, and a call of `exit` in a value position is
  CE0164. BREAKING. The compiler keeps no list of the functions that never return. An own
  `exit` in a unit with a flat `use <sys/process>` now gets the warning CW3002; that is not
  a breaking change.
- **`FileError.from_errno(i32 code) FileError`** in `<io/error>`: the one map from an
  errno number to a `FileError` variant in Sushi source, for a wrapper of the C library.
- **`--overflow=trap|wrap`.** In the mode `trap`, at run time, an integer `+`, `-`, `*` or
  unary minus whose result the type cannot hold stops the program with `RE2032`, which names the operator and the type (`integer overflow: '+' on i32`).
  `.add_up()` on an integer array follows the same rule. `--overflow=wrap` is the default (see
  #1450 under Changed), and keeps the behaviour of 0.17: the bits that leave the type are lost, and the smallest signed value over -1
  gives that value for `/` and 0 for `%`. A division by zero stops the program in both
  modes. The arithmetic that the compiler makes (the count of a range) is not checked. The
  mode is part of the cache key. See `docs/adr/0002-overflow-mode.md` (#1299).

### Changed

- **A nested tuple literal in a `match` scrutinee builds no tuple either (#1470).** Ruling 3
  of the tuple design applies at each depth: in `match ((a, b), c):`, each leaf (`a`, `b`,
  `c`) is a root of its own. A `poke` binder of a named leaf now writes through to it, and
  a change of the leaf while a `peek` or `poke` binder of it is live is CE2412; before, the
  binder bound into a hidden temporary tuple, with no diagnostic. A named owning leaf is
  now borrowed, not moved, so a later use of it is legal; a `nom` binder of it without
  `match nom` is CE2432, and a `poke` binder of a constant leaf is CE2400, as at the top
  level. A binder of a whole nested position (`(t, 3)` against `((a, b), c)`, in any mode)
  is the new error CE2445: no tuple exists there. Before, the match built a hidden
  temporary tuple for it. `_` at that position stays legal. To get the tuple, bind it with
  `let` first. The typecheck pass, the borrow pass, the ownership check and SLIR read one
  rule (`in_place_parts`, `leaf_items`, `whole_binders`). BREAKING.

- **A tuple literal as a `match` scrutinee builds no tuple, also for Copy parts (#1457).**
  Each part that is a name or a place is borrowed, as a named scrutinee is (ruling 3 of the
  tuple design). In `match (x0, y0): (poke x, 5) -> x0 := 3`, the change of `x0` while `x`
  is live is now CE2412; before, the compiler stopped with the internal error CE0158. A
  `peek` binder takes the same rule. A `nom` binder of a named Copy part without
  `match nom` is now CE2432 (`match (x0, y0): (x, nom y)`), as for a named Copy scrutinee;
  `match nom (x0, y0):` stays legal. A bare binder of a Copy part stays a copy, and a `poke`
  binder of a temporary part (`(x0 + 1, y0)`) writes the temporary. The borrow pass and SLIR
  read one rule for this (`in_place_parts`). BREAKING.
- **An extension declares the type parameters of its target (#1442).** Write
  `extend@(T) Box@(T) f()`, `extend@(T: Clone) T[] g()`, `extend@(T) Iterator@(peek T) h()`
  and `extend@(K, V) HashMap@(K, V) with P:`. Before, a bare name that the program did not
  declare was a type parameter, so a misspelled type name (`extend Iterator@(peek Strnig)`)
  made a template over every iterator. Now a bare name in a target is a type or a parameter
  of the list, and any other name is CE2001. A bound goes in the list: a bound in the target
  (`extend List@(T: Clone)`, `extend (T: Clone)[]`) is CE6110. A declared parameter that the
  target does not hold is the new CE2132, a name written twice in the list is the new
  CE2133, and a declared parameter that names a type is CE2124. A misspelled name inside an
  argument of a concrete target (`extend Box@(Strnig[])`) is CE2001 too. A conversion (`extend A as B:`) takes no list. BREAKING.
- **`--overflow=wrap` is the default (#1450).** An integer `+`, `-`, `*` or unary minus
  whose result its type cannot hold now loses the bits that leave the type, as in Java, Go
  and a Rust release build. `--overflow=trap` stays as a check mode: it stops the program
  with RE2032 (RE2031, RE2034). A division or remainder by zero stops the program in both
  modes, and CE2077 does not change. The checked, saturating and wrapping methods
  (`a.checked_add(b)`) give the same result in both modes. The test corpus runs in `trap`
  mode; the fixture directive `NO_OVERFLOW_FLAG` builds with no flag. `to_fixed` with a
  very large count of places calculates the size of its buffer in `i64`. See
  `docs/adr/0004-overflow-wrap-default.md`. BREAKING.
- **`char.is_alphabetic()` is now `char.is_ascii_alphabetic()` (#1414).** The method reads
  ASCII only, and the name now says so, as `to_ascii_lower` and `to_ascii_upper` do. The old
  name is CE2008. The new section "Two Sets of White Space" of the string docs puts the
  ASCII set of `trim()` and `split_whitespace()` next to the Unicode set of
  `char.is_whitespace()`. BREAKING.
- **A later part of a call or an interpolation cannot change or move a place that an
  earlier part reads (#1408).** `"{x} {modify(poke x)}"`, `s := s.concat(swap_in(poke s))`,
  `a.contains(grow(poke a))` and `xs[reset(poke xs)]` are CE2412; a move of that place is
  CE2401. Each error has a note at the earlier read. Before, the interpolation printed the
  new value, and the built-in receiver of a call read the new value (the D6 rule, now
  retired). A plain operand that is copied at its position stays legal:
  `add(x, bump(poke x))`. Read the old value first, or put the change on its own line.
  BREAKING.
- **An argument cannot change or move the owner of an element or field receiver (#1406).**
  `rows[0].push(wipe(poke rows))` is CE2412, and `rows[0].push(give(nom rows))` is CE2401.
  Before, the first program read freed memory and the second stopped the compiler with
  CE0158. A change of a bare receiver (`xs.push(wipe(poke xs))`) stays legal. BREAKING.
- **RE2028 gives the bounds of a slice as written.** `data[1..=3]` on a length of 3 prints
  `slice 1..=3 is out of bounds for a length of 3`; before, it printed `1..4`.

- **`--opt O2` and `--opt O3` run the LLVM default pipeline.** `O2` runs `default<O2>` and
  `O3` runs `default<O3>`, the pipelines of `clang -O2` and `clang -O3`. Before, each ran a
  pass list of its own, with no inliner. The default pipeline adds the inliner, loop
  vectorization and loop invariant code motion (LICM). The inliner also inlines a call
  through a function pointer when the optimizer can find the function, so a walk of an
  iterator through `map` and `filter` becomes one loop with no call. On the new benchmark
  `25_iterator_walks` at `--opt O2`, the walk through `map` and `filter` took 8.3 times the
  time of the direct walk; now it takes 1.27 times. `O1` and the default `mem2reg` do not
  change.
  - At `O2` and `O3`, the optimizer can remove an allocation that the program never reads
    or writes, and it removes the failure path of that allocation too. Then a request that
    is too large does not stop the program with RE2021. C and Rust have the same rule. An
    allocation that the program uses keeps its RE2021, and the optimizer keeps each bounds
    check and each overflow check.
- **CE2104 now says `a static method cannot be declared on an array or an iterator
  target`.** A static on an `Iterator@(...)` target is CE2104 too (see `extend
  Iterator@(T)` under Added). For an iterator target, the help names a struct that holds
  the iterator.
- **Every `string` holds valid UTF-8.** A program cannot make a string that is not UTF-8,
  and the rule is the same for each source of text. BREAKING.
  - **Bytes from outside the program are repaired.** The arguments of `main`, `getenv` of
    `<sys/env>`, the names that `read_dir` of `<io/files>` gives, and each answer of an
    extern that answers `string` (or `Maybe@(string)`) now replace each maximal bad byte
    sequence with one U+FFFD, as Rust `from_utf8_lossy` does. Valid text does not change.
    Each has a twin that gives the exact bytes: `args_bytes() List@(u8[])` and
    `getenv_bytes(string key) Maybe@(u8[])` of `<sys/env>`, and
    `read_dir_bytes(string path) List@(u8[]) | FileError` of `<io/files>`.
  - **`u8[].to_string()` and `u8[].to_string_checked()` are removed** (CE2008). Use
    `string.from_bytes(nom b)`, which checks the bytes and answers `string | Utf8Error`.
    Take its value with `??`, `.realise(default)` or a `match`.
  - **`ptr.to_string(offset)` checks the bytes and answers `string | Utf8Error`.** The new
    `ptr.to_bytes(offset)` gives the exact bytes of the C string as a `u8[]`.
  - **`read()` of a `Reader` never cuts a character.** When a read ends inside a character,
    `read()` of `File`, `TcpStream` and `BufReader` reads the missing bytes too, so the text
    can be up to 3 bytes longer than the bound. Bytes that are not UTF-8 give the new
    `IoError.InvalidUtf8(i64)`, with the byte offset of the first bad byte. The variant is
    the last of `IoError`, and a `match` that names each variant must add the arm.
    `read_all()` gives the same error. `<io/contracts>` has the new public function
    `read_text(poke R r, i64 max) string | IoError`, which each stdlib `read()` calls, and
    `<io/error>` has the new conversion `Utf8Error as IoError`. `FileError.InvalidUtf8`
    becomes `IoError.InvalidUtf8` with the same offset (before, `IoError.Other`).
    `read_bytes()` gives the exact bytes, and it can cut a character.
  - **CE6016 refuses a `\x` escape above `\x7f` and a surrogate `\u` escape in a string
    literal.** Before, `"\xe9"` was the character U+00E9 (two bytes), but `a'\xe9'` is the
    one byte 233: one spelling had two meanings. Write `"é"` for the character, or use
    a `u8[]` for the byte. A `\u` escape from `\ud800` to `\udfff` has no UTF-8 form; before,
    it stopped the compiler with an internal error. A byte literal keeps `\x80` to `\xff`.
  - **The C `main` always keeps `argc` and `argv`** in two globals, for `args_bytes()`.
    CE5013 refuses the names `sushi_saved_argc` and `sushi_saved_argv` in an extern of a
    program; only a bundled stdlib unit may name them.
- **Every string literal is written with double quotes.** Single quotes no longer write a
  string: `'x'` is now the char literal (the `char` type, under Added). An empty
  single-quoted literal and a single-quoted literal of two or more characters are CE6018,
  and the help gives the string: `'ab'` gives `write "ab" for a string`. A char arm on a
  `string` scrutinee is CE2076, and the help gives the arm in double quotes. A string in
  an interpolation hole is written with double quotes too (under Added). To migrate, write
  `"a"` for a string and `'a'` for a char. BREAKING.
- **CE6017 refuses an unknown escape in a string literal.** Before, `"\q"` was the two
  characters `\q`, so a typo in an escape gave wrong text with no signal. A `\x` without
  two hex digits and a `\u` without four are CE6017 too. The help lists the escapes; write
  `\\` for a backslash. A byte literal already refused them (CE6014). BREAKING.
- **The test runner can give a fixture bytes that are not UTF-8, and can run a fixture on
  one platform only.** In a `CMD_ARGS` argument and a `TEST_ENV` value, `\xNN` is the byte
  NN and `\\` is one backslash; a bad `\x` and `\x00` fail the fixture. The new directive
  `ONLY_ON: linux|macos` reports the fixture as not applicable on the other platform. A run
  that selects only such fixtures fails, as a run that selects no fixture does.
- **A string slice is a borrowed `string`, and a view local can take a smaller view.**
  `s[a..b]` on a `string` gives a borrowed `string` view with no copy, under the rules of an
  array slice: it is read-only, it does not escape, and a `let` of a slice of a temporary
  is CE2437 (a slice of a literal is legal). The bounds are character indexes, and a slice
  always cuts at a character boundary. `.clone()` gives a copy that owns. The descriptor of
  a string has an ASCII bit: a literal sets it, an operation that keeps ASCII keeps it, and
  a view keeps it. With the bit set, a character index is a byte offset; without it,
  `len()` and the bounds count the characters a word at a time (8 bytes in each step). A
  `let` of a slice, of a string slice or of an `as_bytes()` view can now be rebound to a
  view whose owners are the same owners or a part of them: `rest := rest[1..rest.len()]`.
  The owners stay frozen while the view lives (CE2412), and a view of another owner or a
  value that is no view stays CE2426. RE2028 now says
  `slice %lld..%lld is out of bounds for a length of %lld`, also for a string, where the
  bounds and the length are character counts.
- **`s[i]` on a string gives the `char` at character index `i`, and the byte is
  `s.as_bytes()[i]`.** The index counts characters, as `len()` and `s[a..b]` do. An index
  at or past `len()` stops the program with RE2020, and the numbers in the message are
  characters. A `char` is a plain value, so a function can return `s[i]`, and
  `let char c = make()[0]` is legal. Before, `s[i]` gave the `u8` at byte offset `i`. To
  migrate, write `let char c = s[i]` and compare with a char literal: `s[i] == 'a'`. Write
  `s[i].to_str()` where a string is necessary, and `s.as_bytes()[i]` for the byte. A
  compare of `s[i]` with a string literal or a byte literal is CE2513, and
  `let string t = s[i]` is CE2002. The stdlib byte reads in `<collections/strings>`,
  `<encoding/hex>`, `<encoding/base64>` and `<net/url>` use `as_bytes()`. BREAKING.
- **`string.from_bytes(nom b)` checks that the bytes are UTF-8, and answers
  `string | Utf8Error`.** `Utf8Error` is a new predefined error enum with one variant,
  `Invalid(i64)`: the byte offset where the first bad sequence starts. It needs no `use`,
  as `StdError` does. Bad bytes are freed. The same scan sets the ASCII bit of a good
  string. A call site must now take
  the value with `??`, `.realise(default)` or a `match`. In the stdlib:
  `StringBuilder.finish` answers `string` (see the `StringBuilder` entry); the line reads
  of `<io/files>` give
  the new `FileError.InvalidUtf8(i64)` (through the new conversion
  `Utf8Error as FileError`); `run` of `<sys/process>` gives the new
  `ProcessError.InvalidUtf8(i64)` when the output is not UTF-8. A `match` that names each
  variant of `FileError` or `ProcessError` must add the new arm. BREAKING.
- **`<net/socket>` is Sushi source, and the stdlib has no registry of free functions.**
  The 17 functions of `<net/socket>` are now in `src_sushi/net/socket.sushi`, as wrappers
  over the C library in an `unsafe external` block. The module reads the layout of
  `sockaddr`, `addrinfo` and `struct timeval` from `<sys/platform>`, and it gives its errors
  through `NetError.from_errno` of `<net/error>`, the one map from an `errno` to a
  `NetError`. The names, the parameters and the answers do not change, except as this
  entry says. The Python stdlib goes from 6,449 to 4,330 lines. BREAKING.
  - `sock_udp_send_to` (and `UdpSocket.send_to`) tries each answer of `getaddrinfo()` until
    one `sendto()` works, and the error of the last answer wins. Before, it tried only the
    first answer, so a v4 socket could not send to `localhost` when `::1` was the first
    answer.
  - A negative count of `sock_recv` or `sock_udp_recv_from` stops the program with RE2026
    (before, RE2021). A count above 2147483647 (the largest length of an array) receives
    at most 2147483647 bytes. The receive buffer is filled with zeros, as the buffer of
    `fd_read` is, so a large receive is slower than before. This cost is accepted (#1357).
  - `sock_tcp_connect`, `sock_tcp_listen` and `sock_udp_bind` call `getaddrinfo()` with no
    family hint and try each answer in turn; the error of the last answer wins.
    `EAI_SYSTEM` gives the `NetError` of `errno`, and each other `EAI_*` code gives
    `ResolveFailed`. An empty host still gives `ResolveFailed`: it is not the wildcard
    address, and the docs that said so are corrected. Give `"0.0.0.0"` or `"::"` to listen
    on all addresses.
  - `sock_tcp_accept` sets `SO_NOSIGPIPE` on the accepted socket where the platform has
    it (macOS), because an accepted socket does not get the option from the listener.
  - `sock_set_recv_timeout` and `sock_set_send_timeout` write a `struct timeval` of the
    platform layout. 0 removes the timeout. A negative timeout gives an error, except a
    negative multiple of 1000 on Linux, which gives `Ok(0)` and removes the timeout.
  - `sock_dns_resolve` renders each answer with `getnameinfo()` and `NI_NUMERICHOST`, and
    grows its list with `push` (before, an unchecked `realloc`).
  - An own function with the name of a function of `<net/socket>`, in a unit with a flat
    `use <net/socket>`, now gets CW3002.
  - `<sys/platform>` has new constants for the socket layer, among them
    `SOCKADDR_IN_ADDR_OFFSET` and `SOCKADDR_IN6_ADDR_OFFSET`.
  - `<net/socket>` and `<net/error>` now compile only on macOS arm64 and Linux x86_64, the
    hosts of `<sys/platform>`. On macOS x86_64 and Linux aarch64, a program that uses
    `<net/socket>`, `<net/error>`, `<net/tcp>`, `<net/udp>`, `<net/dns>`, `<net/ip>` or
    `<net/handle>` gets CE3021. `<net/url>` uses no platform value and is not affected.
  - `socket.sushi` declares these C symbols in its `unsafe external` block: `malloc`,
    `free`, `calloc`, `dup`, `close`, `send`, `recv`, `setsockopt`, `getsockname`,
    `getpeername`, `socket`, `connect`, `bind`, `listen`, `getaddrinfo`, `freeaddrinfo`,
    `getnameinfo`, `accept`, `sendto` and `recvfrom`. A user `unsafe external` block that
    declares one of them, in a program that loads `<net/socket>` (also through `<net/tcp>`,
    `<net/udp>`, `<net/dns>` or `<net/handle>`), must agree with it for CE5001. A pointer
    shape agrees (a `string` against a `ptr`). An integer width or a count of parameters
    does not: `fn connect(i32 fd, ptr addr, i32 length) i32` is now CE5001, because
    `socket.sushi` declares the length as `u32` (`socklen_t`). Before, it compiled.
  - Known fault, also before this change: on macOS, `sock_tcp_accept` (and
    `TcpListener.accept()`) on a listener with a receive timeout does not time out. It
    waits until a connection arrives. On Linux the timeout applies. The docs state it.

- **`FileError`, `NetError` and `EnvError` are `error` declarations.** Each is a public
  `error` declaration of its home module in Sushi source: `FileError` of `<io/error>`,
  `NetError` of `<net/error>`, `EnvError` of `<sys/env>`. The imports that bring each
  name do not change. `StdError` and `IoError` stay predefined error types, and `FileMode`
  and `SeekFrom` stay predefined enums.
  - A program that loads no unit that declares one of the three names can declare its own
    type of that name. In a program that loads the module, the declaration is CE2046, and
    the note points at the declaration in the stdlib module.
  - A conversion into one of the three outside its module is CE2519, and the note points
    at the declaration of the target.
  - `Drop` on one of the three is CE4012, because a unit declares it (before, CE4016).

- **A diagnostic names the file of a bundled stdlib module as `<m>`.** A position in a
  stdlib source module prints as `<io/error>:35:14`, as an `assert` prints it at run time.
  Before, it printed the path of the bundled file.

- **CE5001 compares the C ABI of an external.** Each Sushi type that crosses as a C
  pointer (`string`, `u8[]`, `ptr`, `Maybe@(string)`, `Maybe@(ptr)`) is one C type for
  CE5001. A user `fn stat(string path, ptr buf) i32 = STAT_SYMBOL` now compiles beside
  `use <io/files>`, whose `stat` takes a `poke u8[]`, and `write(i32, string, i64)` agrees
  with `write(i32, u8[], i64)`, also in two blocks of one unit. An `i32` against an `i64`, a
  pointer against an integer, an other count of parameters and a fixed list against
  `var_arg` are still CE5001. Each call marshals by the types of its own declaration:
  before, a call of a link name that two blocks declare with two Sushi types (for example a
  `Maybe@(string)` and a `string` return) used the first declaration and stopped with an
  internal error.

- **`<io/files>` is Sushi source, except `fd_write_str`.** Every function but one is now in
  `src_sushi/io/files.sushi`. It calls the C library through an `unsafe external` block,
  reads the platform values from `<sys/platform>` and gives its errors through
  `FileError.from_errno`. `fd_write_str` stays in the `.bc` unit, because it writes the
  bytes of the string with no copy (#1359). A `use <io/files>` gives both halves. The
  signatures do not change, and the answers do not change, except as this entry says.
  BREAKING.
  - An own function with the name of a Sushi function of `<io/files>`, in a unit with a
    flat `use <io/files>`, now gets CW3002.
  - `<io/files>` now compiles only on macOS arm64 and Linux x86_64, the hosts of
    `<sys/platform>`. On macOS x86_64 and Linux aarch64, a program that uses `<io/files>`
    (or `<io/fs>`, which uses it) gets CE3021.
  - A negative `max` of `fd_read` or `count` of `fd_pread` stops the program with RE2026
    (before, RE2021). A count above 2147483647 reads at most 2147483647 bytes. The new
    read buffer is filled with zeros, so a large read is slower than before: from the page
    cache, a 64 KiB read is about 40 percent slower, and an 8 KiB read about 10 percent
    (#1357). `fd_read` calls `read()` again after `EINTR`, as before; `fd_pread` does not.
  - `fd_write` calls `write()` until all the bytes are written, calls it again after
    `EINTR`, and gives a `FileError` for a call that writes zero bytes, as before.
    `fd_write` and `fd_pwrite` borrow the array and do not copy it.
  - `copy` gives the destination the permission bits of the source (`mode & 0o777`);
    before, it was always `0o644` less the umask. It opens the destination with these bits
    and then sets them with `fchmod()`, so the umask does not remove bits, and an existing
    destination also gets them. A failed `fchmod()` is an error. A short write does not
    stop the copy now, and `read()` and `write()` are called again after `EINTR`. A chunk is
    now 64 KiB (before, 4 KiB). A source that is a directory still gives
    `FileError.IsDirectory`, but `copy` now finds it before it opens the destination, so it
    does not make an empty destination file.
  - `read_dir` gives `Result.Err` for a failed `readdir()`. Before, a NULL from `readdir()`
    was always the end, so an error gave a short list in `Result.Ok`. Now `read_dir` sets
    `errno` to 0 before each `readdir()` call, and a NULL with an `errno` that is not 0 is
    `Result.Err(FileError.from_errno(errno))`. The list grows with `push`, so an allocation
    failure stops the program with RE2021 (before, an unchecked `realloc` grew it).
  - The new public function `path_stat(path, follow)` gives the size, the two times and the
    mode from one `stat()` (`follow` is `true`) or `lstat()` call. `stat` of `<io/fs>` uses
    it and now makes two system calls (one `stat()` and one `lstat()`); before, it made five.
    `walk` of `<io/fs>` now makes one `lstat()` for each entry, and one `stat()` more for a
    symbolic link; before, it made one `stat()` for each entry and one `lstat()` more for a
    directory. The answers of `stat` and `walk` do not change.
  - `<sys/platform>` has a new constant, `ERRNO_LOCATION_SYMBOL`: the link name of the C
    function that gives the address of `errno`, so that Sushi source can set `errno`.
  - A program with `use <io/files>` now links at `--opt O1` and `--opt O2` (#1358, for
    `<io/files>`).

- **The `templates` index of a `.slib` lists only what a consumer can see.** The rules
  that chose what a binary library shipped are removed, and one visibility rule replaces
  them. `perks` has each public perk. `perk_impls` and `generic_perk_impls` have each
  implementation of a public or predefined perk on a public type, also when a method
  exposes a foreign `ptr`. `generic_structs` and `generic_enums` have the public types
  only. `extensions` has each public extension on a public type, and the methods of an
  implementation of a private perk are not in it now. `generic_extensions` has each
  public template on a public type, so a private template does not print. `--lib-info`
  prints the same records. The manifest keys
  and the record shapes do not change.

- **A source library can have a public native variadic function.** A public `...T` function
  in a source library was CE0116. Now the library can export one. The consumer compiles
  the unit of a source library as its own, so it calls the function with any count of
  trailing arguments or with a bloom `arr...`. The index marks the parameter with the new field `variadic`, and its `type` is the element
  type as written. Both halves of `--lib-info` print the parameter as `...T name`. The
  manifest protocol is `2.10`.

- **A `.slib` loads only under its own name.** The consumer refuses a library whose
  `library_name` (the stem of the output file of its build) is not the name of the `use`
  that loaded it (the last part of the `use` path), with the new code CE3521. A copied or
  renamed `.slib` loaded under the name of the `use`, its units had the stamped name, and
  a copy beside its original met the one-version rule (CE3519) with confusing text. The
  check covers each load of the graph: the consumer's `use`, and the `use` and
  `public use` of a source library. The message names the two names and the file. Build
  the library again with the name of the `use`, or write the `use` with the library's
  own name.

- **A unit of a source library is checked one time, not on each build.** When the project
  cache holds the object of a source library unit (`lib/<name>/<unit>`) and the unit holds
  no template copy, a later build skips its body passes (scope, typecheck, lift, borrow,
  the SLIR stage), as for a bundled stdlib module. The object and the record of the unit
  are in `__sushi_cache__/reuse/<global_key>/`. The key of a library unit now holds the
  digest of its `.slib` and the label `lib/<name>/<unit>.sushi`, not the path of the
  materialized file, so a build from another directory reuses the unit, and a new version
  of the library checks it again. An `assert` in library code prints that label
  (`lib/geo/geo.sushi:9:5`). The build line is now `Front end: N stdlib units reused, L
  library units reused, M checked again`. `--lib` builds do not reuse. The test runner has a new
  directive, `EXPECT_COMPILER_STDOUT_CONTAINS`.

- **The compiler-source digest hashes the `*.sushi` files of the compiler too.** The
  Sushi stdlib is included, so a change to a stdlib module alone changes the object-cache
  key.

- **A `.slib` is reproducible.** The manifest has no `compiled_at` field now, so two builds
  of one source give a byte-equal file (checked with two `PYTHONHASHSEED` values).
  `--lib-info` prints no `Compiled:` line. The manifest protocol is `2.6`.

- **The test runner has a new directive, `LIB_MANIFEST_SET`.** It sets one string field
  of the manifest of a built library.

- **A bundled stdlib module is checked one time, not on each build.** The object of a
  Sushi-source stdlib module that holds no template copy goes to the per-user cache,
  `~/.sushi/cache/compiler/stdlib/<global_key>/<module>.<key>.o`, with a record of the
  generic instances that its body calls. A later build, from any project or directory, skips
  the body passes of that module (scope, typecheck, lift, borrow, the SLIR stage) and asks
  again for the instances of the record. A module that gets a template copy during the
  build is checked as before, and its object stays in the project cache. The
  code-generation report shows a reused module as `[cached]`. The objects of the Python
  stdlib generators move to the same directory. An `assert` or a trap in a stdlib module
  names the module (`<random>:61:5`), not a path relative to the working directory.
  `--clean-cache` removes the project cache only; delete `~/.sushi/cache/compiler/` to clear
  the per-user cache. The test runner gives each run a `SUSHI_HOME` of its own, and two
  directives come with it: `FIXTURE_SUSHI_HOME` and `SECOND_BUILD_IN`.

- **The per-user cache of the compiler is `~/.sushi/cache/compiler/`.** The grammar tables
  move from the operating-system cache directory (`~/Library/Caches/sushi`,
  `$XDG_CACHE_HOME/sushi` or `~/.cache/sushi`) to `~/.sushi/cache/compiler/grammar/`. One
  helper, `internals/user_cache.py`, gives the root and makes each directory with mode
  `0700`; a directory that another user can write is not used. `SUSHI_HOME` (an absolute
  path) moves the full `~/.sushi` tree, for the compiler and for Nori.
  `SUSHI_GRAMMAR_CACHE_DIR` still overrides the grammar directory. `--clean-cache` removes
  the project cache only; to clear the per-user cache, delete the directory. The old
  directory is not read and not removed: delete it by hand.
- **`ProcessError.ExitFailure` is deleted.** `run` never gave it: a non-zero exit is data in
  `Ok`, in `ProcessOutput.exit_code`. `ProcessError` has two variants, `SpawnFailed` and
  `SignalReceived`, so a match on the two is complete, and a `_` arm after them is now
  CE2118. A program that names `ExitFailure` gets CE2045. BREAKING.
- **`run` of `<sys/process>` is Sushi source, and `<sys/process>` has no Python generator.**
  `run(string cmd, ...string args) ProcessOutput | ProcessError` is in
  `src_sushi/sys/process.sushi`, over `posix_spawnp`, `waitpid` and two `tmpfile()` streams
  of the C library. `ProcessError` (an `error` enum) and `ProcessOutput` (a
  `public struct`) are declarations of the module; before, they were a predefined enum and a
  predefined struct. So a unit with no `use <sys/process>` cannot name `ProcessOutput`
  (CE2001), and it can declare its own type of that name. Two fixes come with the move:
  `waitpid` waits again when a signal stops it (`EINTR`), and a failure of `fseek`, `ftell`
  or `fread` on a capture stream stops the program with RE2026 (before, an `ftell` of -1
  wrote before the buffer). A failure of `tmpfile()` stays `SpawnFailed`. The `.bc` unit
  `sys/process`, the stdlib variadic row (`_VARIADIC_STDLIB`) and the platform files
  `_platform/*/process.py` are deleted.
- **A bloom lends its source.** For every `...T` parameter, of a Sushi function and of a
  stdlib function alike, `f(xs...)` lends `xs` to the callee. The caller keeps the array, can
  read it after the call, and drops it at its scope exit. The call makes no copy of the
  array. So a parameter with no `nom` and the `args` of `main` can be bloomed. Before, a
  bloom into a Sushi `...T` moved the source: a later use was CE2405, a bloom of a borrowed
  parameter was CE2411, and a bloom of `args` was CE2410. A consuming use of the `...T`
  parameter in the callee stays CE2411. This is the rule of Go (`f(s...)` passes the slice,
  and the caller keeps it).
- **A `ptr` offset takes any integer type, as an index does.** The byte offset of
  `load_*`, `store_*`, `load_ptr`, `store_ptr`, `offset` and `to_string` follows the index
  rule of ADR 0001: any integer type, a literal takes `i64`, and the value becomes an `i64`
  before the access (sign extension for a signed type, zero extension for an unsigned
  type). There is no bounds check. Before, the offset was an `i32`, so an offset above
  2 GiB was not possible (#1317).

- **`chdir` and `getcwd` of `<sys/process>` answer `FileError`, and a failed `chdir` is an
  `Err`.** The signatures are `chdir(string path) i32 | FileError` and
  `getcwd() string | FileError` (before, `ProcessError`). The variant comes from `errno`
  through `FileError.from_errno` of `<io/error>`: `FileError.NotFound` for a path that does
  not exist, `FileError.InvalidPath` for a path through a file. Before, a failed `chdir`
  gave `Result.Ok(-1)`; now it gives `Result.Err`, and `Result.Ok` is always 0.
  `<sys/process>` re-exports `<io/error>`, so `use <sys/process>` alone names `FileError`.
  `ProcessError` keeps its variants for `run`. BREAKING.
- **`getpid`, `getuid`, `chdir` and `getcwd` of `<sys/process>` are Sushi source.** The
  module has two halves, as `<collections/strings>` has: `src_sushi/sys/process.sushi`
  calls the C library through an `unsafe external` block, and `run` and `exit` stay in the
  generated bitcode. `getcwd` uses a buffer of `PATH_MAX` bytes, a new constant of
  `<sys/platform>` (1024 on darwin_arm64, 4096 on linux_x86_64; before, 4096 on both). An
  own `getpid`, `getuid`, `chdir` or `getcwd` in a unit with a flat `use <sys/process>` now
  gets `CW3002`, as for every Sushi source module.
- **`<sys/env>` is Sushi source, and an out-of-memory `setenv` stops the program.** The
  module calls `getenv()` and `setenv()` of the C library through an `unsafe external`
  block. When `setenv()` fails with `ENOMEM`, the program stops with `RE2026` (before, it
  gave `EnvError.InvalidValue`). Any other failure gives `EnvError.InvalidValue`, as before.
  The signatures do not change. `<sys/platform>` has a new constant, `ENOMEM`. An own
  `getenv` or `setenv` in a unit with a flat `use <sys/env>` now gets `CW3002`, as for
  every Sushi source module. The status path of the registry rows, which made a `Result`
  from a bare status at the call, is removed: `setenv` was its last user. BREAKING.
- **`<time>` is Sushi source, and a clock failure stops the program.** The module calls
  `nanosleep()` and `clock_gettime()` of the C library through an `unsafe external` block,
  and reads the clock ids and `EINTR` from `<sys/platform>`. When `clock_gettime()` fails,
  `now()` and `monotonic_ns()` stop the program with `RE2026` (before, they gave -1). The
  signatures and the sleep results do not change. An own `now`, `sleep` or other function
  with the name of a `<time>` export, in a unit with a flat `use <time>`, now gets `CW3002`,
  as for every Sushi source module. BREAKING.
- **`<random>` is Sushi source, and three of its results are correct.** `rand()` gives 64
  random bits (before, 62). `rand_f64()` gives a value in `[0, 1)` with 53 random bits
  (before, the value was always less than 0.25). `rand_range(min, max)` gives each value of
  `[min, max)` with the same probability (rejection sampling removes the modulo bias). When
  `min >= max`, `rand_range` stops the program with `RE2026` (before, `min == max` divided by
  zero). The signatures do not change. One seed gives a different sequence than before.
  BREAKING.
- **`<math>` is Sushi source, and `abs`, `min` and `max` are methods.** Write `x.abs()`,
  `a.min(b)` and `a.max(b)`. `abs` is a method of `i8`, `i16`, `i32`, `i64`, `f32` and `f64`.
  `min` and `max` are methods of the eight integer types, `f32` and `f64`. The argument has
  the type of the receiver. The methods need no import. The free functions `abs`, `min` and
  `max` are removed, with no alias. `abs` of the smallest signed value follows `--overflow`:
  `trap` stops the program with `RE2032`, and the default `wrap` keeps the value. A float
  `min` or `max` ignores a NaN on one side. The free functions `sqrt`, `pow` and the others,
  and the constants `PI`, `E` and `TAU`, still need `use <math>`. BREAKING.
- **`len()`, `size()`, `capacity()`, `index_of`, `find` and the counts answer `i64`.** The
  `len()` and `capacity()` of `T[N]`, `T[]` and `List@(T)`, the `len()` and
  `tombstone_count()` of `HashMap@(K, V)`, and the `len()`, `size()` and `count()` of a
  string are `i64`. `index_of` and `index_of_from` of an array and a `List@(T)`, and `find`
  and `find_last` of a string, answer `Maybe@(i64)`. A bare literal stays `i32`, so
  `let i32 n = xs.len()` needs `as i32` (docs/adr/0001-index-width-i64.md). BREAKING
  (#1306).
- **A shift count at or above the width follows the overflow mode.** In the mode
  `trap`, a computed count of `<<` or `>>` that is equal to or larger than the width of the
  value, or a negative count, stops the program with `RE2034`, which names the count, the
  operator and the type. In the default mode `wrap`, the count is masked to the width
  (`x << (n & (W - 1))`), as Rust does. This replaces the Go rule, which gave 0 or the sign
  fill. A count that the compiler can read is still `CE2512`. BREAKING (#1304).
- **`divmod` is a method of each integer type, and it answers a bare `(T, T)`.** Write
  `a.divmod(b)`. The method needs no import. A divisor of 0 stops the program with
  `RE2030`, and a signed `MIN.divmod(-1)` stops it with `RE2031`, the same as `/`. The
  free function `divmod(a, b)` and its `| MathError` channel are removed. BREAKING
  (#1300).
- **`MathError` is removed.** No stdlib function answered it after the change to
  `divmod`. A program that names it declares its own error type with `error`. BREAKING
  (#1300).
- **An index position takes any integer type.** `arr[i]`, `s[i]`, a slice bound, a repeat
  count and the position or count argument of a built-in method of `T[]`, `List@(T)` and
  `string` take a value of any integer type, so a `u8` or an `i64` needs no `as i32`. A
  bare literal there is an `i64`. The bounds check compares the index and the length at 64
  bits, so a negative index and an index of 2^32 both stop the program with `RE2020`, which
  prints the 64-bit index. A range takes the type of its bounds
  (docs/adr/0001-index-width-i64.md, #1298).
- **`trim()`, `tleft()` and `tright()` also remove `\v` (11) and `\f` (12).** White space
  is now the bytes 9 to 13 and 32, the same set as `split_whitespace()` (the C `isspace`
  set). A byte of 0x80 or more is never white space, so the non-breaking space U+00A0
  stays. Before, these methods removed only 9, 10, 13 and 32.
- **The string engine is faster, and each string keeps its ASCII bit.** The answers do not
  change. On the benchmark `24_string_utf8` (64 KiB of text that is not ASCII, `--opt O2`)
  the time went from 2429 ms to 262 ms, with the program of the benchmark unchanged. The
  program changed after that measurement: it now collects the parts of `split` and parses
  with an open-ended slice. The current program takes about 175 ms.
  - `s[a..b]` and `s[i]` find the two byte offsets in ONE forward scan that stops at the
    end character. With the ASCII bit set, no scan runs. The count of characters for the
    RE2028 or RE2020 message is made only when the check fails.
  - The scan for a byte offset steps 8 bytes at a time.
  - `reverse()` reads the receiver one time. Before, it scanned from the start for each
    character, so on text that is not ASCII it took quadratic time.
  - `contains`, `find`, `find_last`, `find_from`, `count`, `split`, `split_once`,
    `rsplit_once` and `replace` find a match with `memchr` and `memcmp`. `starts_with` and
    `ends_with` are one `memcmp`.
  - `upper()`, `lower()`, `cap()`, `trim()`, `tleft()` and `tright()` test each byte inline,
    with no call of the C `toupper`, `tolower` or `isspace`.
  - An empty answer of a string method is one static empty string, with no allocation.
  - Each method that makes a string sets its ASCII bit: a copy of a part of one string keeps
    the bit of that string, `upper()`, `lower()` and `cap()` keep it, and `replace`,
    `pad_left`, `pad_right` and `join` set it only when all their inputs have it. So a
    later `len()`, slice or index of the answer needs no scan.
- **A string method that answers a part of its receiver answers a view.** `split_once`,
  `rsplit_once`, `trim`, `tleft`, `tright`, `strip_prefix`, `strip_suffix`, `sleft` and
  `sright` answer a borrowed `string` view of the receiver, with no copy and no allocation.
  Each part of the answer of `split_once` and `rsplit_once` is a view. A view follows the
  rules of a string slice: it does not escape (a return as an owned `string`, a store and a
  `nom` argument are CE2411), the receiver cannot change while the view lives (CE2412), and
  a `let` of a view of a temporary string is CE2437. `.clone()` of a view gives a string
  that owns a copy, and `.realise(default)` of the answer of `split_once` gives two owned
  parts. A view keeps the ASCII bit of the receiver. A miss of `strip_prefix` or
  `strip_suffix` answers a view of all of the receiver, and `sleft(n)` and `sright(n)`
  clamp `n` to `0..len()`. The six trims of `<collections/strings>` (`trim_matches`,
  `trim_start_matches`, `trim_end_matches`, `trim_chars`, `trim_start_chars` and
  `trim_end_chars`) answer `peek string`, a view of the receiver. Their answer also
  borrows the `t` or the `set` argument, so neither can change while the answer lives. To
  migrate, write `.clone()` where the program returns, stores or gives the answer with
  `nom`. BREAKING.
- **`chars()`, `split(d)`, `lines()` and `split_whitespace()` answer lazy iterators.**
  Before, each answered a `string[]` of new strings. Now `split`, `lines` and
  `split_whitespace` answer an `Iterator@(peek string)`, and each item is a view of the
  text. `chars()` answers an `Iterator@(char)`. The methods copy nothing and need no
  import. Walk the iterator with `foreach`, read one item with `next()`, or use an
  adapter.
  - Over a place (a `let`, a parameter, a field), the iterator borrows the text, and
    `split` also borrows a delimiter that is a place. A change of the text or of the
    delimiter while the iterator lives is CE2412, and an item cannot leave the function as
    an owned string (CE2411): return `part.clone()`.
  - Over a temporary string, the iterator takes the text and frees it when the iterator
    ends, so the iterator can leave its function. A lazy iterator over a view of a
    temporary string (`make().trim_chars("x").lines()`) is CE2411, and the help gives the
    `.clone()`.
  - `lines()` cuts the text as in 0.17.0: at each `\n`, with one `\r` immediately before
    the `\n` removed. A `\r` at a different position stays, and a final `\n` does not
    start an empty last line.
  - To migrate, write `s.split(",").clone_each().collect()` where the program needs a list
    of owned copies (a `List@(string)`), and count the parts with a `foreach`. BREAKING.
- **`<net/url>`, `<net/ip>` and `<io/path>` parse with views.** The answers do not change,
  and a public answer is still an owned string. The parsers cut the text with the views of
  the string methods and walk the lazy `split`, so they make fewer copies. The count of
  allocations for one parse: `parse_url` goes from 14 to 6, `parse_ip` of an IPv4 address
  from 7 to 0, and of an IPv6 address from 28 to 8.
- **`StringBuilder` builds only valid UTF-8.** The builder takes only text: a `string`
  with `push(s)` or a `char` with the new `push_char(c)`. So its bytes are always valid
  UTF-8, and it knows if every byte is ASCII. `finish()` answers `string` again, as in
  0.17.0. It gives the buffer to the string in O(1), with no copy and no UTF-8 scan, and
  the string keeps the ASCII bit.
  - `push_byte(b)` is removed (CE2008), because a byte can make bytes that are not UTF-8.
    To migrate, write `sb.push_char(c)` (a `char` literal such as `'!'` for a byte literal
    such as `a'!'`). To build bytes that are not text, use a `u8[]` and
    `string.from_bytes(nom b)`. BREAKING.
  - `StringBuilder` is `opaque`: outside `<collections/strings>`, a program cannot
    construct it with its fields (`StringBuilder(bytes)`), and cannot read, write or
    destructure a field (`sb.bytes`). Each is CE3025. Use `StringBuilder.new()` and the
    methods. `==`, `hash`, `Display`, `clone` and the drop still work. BREAKING.
  - `opaque` is a contextual word: it is a marker only in `public opaque struct`, and a
    plain name in every other position. Only a bundled stdlib module may mark a struct
    `opaque` (CE3024).
  - A call of `__sushi_string_repaired` in user code is now CE0165, not CE2008. CE0165
    refuses each intrinsic that only the stdlib may call.
  - Code written for the unreleased `string | Utf8Error` form of `finish()` writes
    `sb.finish()` for `sb.finish()??` or `sb.finish().realise(...)`.
- **An interpolated string is built in one buffer, and keeps the ASCII bit.** The
  compiler adds the most bytes that each hole can write (the size of a string, 4 for a
  `char` and a fixed bound for a number or a `bool`), allocates the buffer one time before
  the first hole, and copies each hole into it. A hole through `Display` (a struct, an
  enum, a container) has no bound, so then the buffer can grow.
  The answer has the ASCII bit when each hole has it. A hole through `Display` gives no
  ASCII bit, so then the answer has none. When the answer has the bit, a later `len()`,
  slice or index of the answer needs no scan. The text of the answer does not change.

### Removed

- **`s()`, `ss()` and `char_at()` of a string are removed** (CE2008). Use `s.get(a, b)`
  (under Added) when the range can go out of range, `sleft(n)` or `sright(n)` when one end
  can go out of range (they clamp), and the slice `s[a..b]` when the range is always
  valid (a range out of range stops the program with RE2028). `s(a, b)` with a start of 0
  or less is `s.sleft(b)`, `s(a, s.len())` is `s.sright(s.len() - a)`, and `char_at(i)` is
  `s.get(i, i + 1).realise("")`. An array keeps its `s()` and `ss()`. BREAKING.

- **The binary `.slib` kind and `--lib-kind`.** A `.slib` is now always a source library:
  it holds the source text of the library and a manifest index, and the consumer compiles
  the text. `--lib` builds a source library, and `--lib-kind` is an unknown flag. The
  container (version 6) has no bitcode section and no kind field now, so a `.slib` of an
  older compiler gives CE3509: build the library again. The `libraries` semantic pass, the bitcode link of a library, the export
  closure and the `libs/` part of the object cache are removed. The manifest (protocol
  3.0) has no `kind`, `platform`, `compiler_digest`, `data_layout`, `link_libraries`,
  `overflow`, `not_exported` and `templates.version` fields now, and no record carries a
  `source` slice. `--lib-info` prints no `Kind`, `Platform`, `Overflow`, `Compiler digest`,
  `Data layout`, `Links` and `Bitcode` lines. The codes CE0116, CE3504, CE3507, CE3520,
  CE3511, CE5006, CE5007 and CW3506 are deleted. `<toolchain/slib>` has no
  `bitcode_size`, no `SlibSection.Bitcode` and no `library_kind` now, and `SlibSizes` has
  only the `source` field. The test runner has no `BUILD_LIB_BINARY`
  directive now. A source library with unit reuse builds as fast as a binary library did.
  BREAKING.

- **The `core/primitives` bitcode unit.** No call reached its `to_str` functions: the
  backend emits `to_str()` of a primitive at the call, with no import. `use
  <core/primitives>` is now `CE3006`, an unknown stdlib module. BREAKING.

- **The runtime function `utf8_char_count` (#1415).** The backend put it into each module
  and no code called it. It counted the characters of a NUL-terminated text, a second
  count rule next to the one count of a string value. An `unsafe external` that names it
  is no longer CE5013.
- **The name `llvm_strcmp` in the inline runtime symbols (#1446).** No code emits a
  function with that name. An `unsafe external` that names it is no longer CE5013. A unit
  test now finds each name of `INLINE_RUNTIME_SYMBOLS` in the source of a generator.

### Fixed

- **A literal-bound `string` that a loop moves and reassigns on some paths gives CE2405
  (#1479).** The borrow pass found the facts of a loop body in one discovery round. A
  `string` bound from a literal is a copy until a reassignment gives it heap; when that
  happened on one path only, the move that it caused in the next round did not come round
  the back edge, and the compiler stopped with the internal error CE0000. Discovery now
  runs again while the literal-bound facts change.

- **`match nom` copies a `string` part that is bound from a literal (#1471).** Such a
  binding owns no heap, so the borrow pass does not move it, and it stays usable after the
  match, as after `take(nom s)`. In `match nom (s, n): (nom x, 2) -> println(x)` followed
  by `println(s)`, SLIR moved `s` by its type, and the compiler stopped with the internal
  error CE0158. Now SLIR reads the `adopt` row of the part, which the borrow pass writes,
  and copies the part into a temporary of the match. This is also correct for a leaf of a
  nested tuple literal. A `string` that owns heap (`"{base}b"`) is still moved, and a later
  use of it is still CE2405.

- **A CE2401 or a CE2412 keeps its note at an interpolation when another hole has an error
  (#1463).** In `show(s, "{s} {take_s(nom s)} {nope}")`, the CE2401 for the move has the
  note "'s' is read here, when the interpolation joins its holes, after the move" beside the
  CE1001 for `nope`. Before, the interpolation did not record the reads of its holes.
- **The concept section of the iteration design gives the correct shape of an iterator
  (#1448).** An `Iterator@(T)` is the value `{next_fn, state, drop_fn, clone_fn}` (ruling 10).
  The cursor `{i64 index, i64 length, T* data}` is the state of a lent iterator over
  contiguous storage. Before, the section gave the cursor as the iterator.
- **An unknown static method on `Iterator` is CE2102 (#1405).** `Iterator.make()` gives
  "'Iterator@(T)' has no static method 'make'", as an unknown static method on another type
  does. Without `use <collections/iter>`, it is CE2001, as `Iterator.new` is. Before, the
  call stopped the compiler with an internal error (CE0000).
- **An explicit `peek` or `poke` marker and a lent iterator borrow their field place (#1461).**
  `p.left.take_from(poke p.right)` and `swap(poke p.x, poke p.y)` compile, and a call that
  takes `nom p.right.iter()` beside a `poke self` receiver `p.left` compiles. In
  `foreach(s in p.right.iter())`, a `poke self` call on `p.left` does not invalidate `s`.
  A same field, a field and a field inside it, and the whole owner still conflict (CE2403,
  CE2407, CE2412). Before, each of these borrowed the whole owner.
- **`BufWriter.flush` writes its buffer with no copy (#1462).** The flush passes the buffer
  to the `write_bytes` of the handle and clears it after the write. Before, each flush made
  a copy of the whole buffer, because the borrow rule of a `poke self` receiver (now
  retired, #1456) refused the sibling field.
- **A refused lend at a receiver is the new CE2134 (#1391).** `xs.fill(0)` on a
  `List@(i32)` gave CE2008 "undefined function", but the method exists: `i32[].fill`
  writes its receiver, and a `List@(T)` is lent as a `T[]` only to read it. The new text
  says that, and the help gives the lend rule.
- **A literal at a parameter that is not generic does not stop the inference (#1401).**
  `twice(true, 3)` over `fn twice@(T)(T x, i64 n)` solves `T` from `true` and gives the
  literal the type `i64`. Before, the call was CE2060. `File.readch` no longer writes its
  type argument. A literal at a type parameter (`same(big, 1)`) is still CE2060.
- **A `bool` from C is 0 or 1 (#1402).** The answer of a C function and the read of an
  external variable of type `bool` are the C byte `!= 0`. Before, a C byte of 2 printed
  `true` but was not `== true`.
- **A refused construction of an opaque struct is CE3025 alone (#1446).**
  `StringBuilder(bytes: [], is_ascii: true)` outside `collections/strings`, in a `let` or a
  `const`, no longer gives CE2111 for the empty `[]` after the CE3025. The arguments of a
  refused construction are not checked.
- **`find_last` and `rsplit_once` read the text eight bytes at a time (#1446).** A word
  with no first byte of the needle is skipped with one load. Before, the scan read one
  byte at a time from the end: with the only match at byte 0 of a 200 KB text, 2000 calls
  took 0.10 s, and now they take 0.02 s. The answers do not change.
- **An empty string never has a NULL data pointer (#1428).** `StringBuilder.finish()`,
  `string.from_bytes`, `ptr.to_string`, an interpolation and the UTF-8 repair give the static
  empty string for an empty answer, and `==`, `starts_with`, `ends_with` and a copy skip
  `memcmp`/`memcpy` for size 0. Before, a C library function got a NULL pointer with size 0.
- **CE6016 and CE6017 name the kind of the literal (#1413).** `'\xe9'` says "in a char
  literal". A short `\x` or `\u` escape shows only the digits that are there, the CE2123
  help escapes the quotes of a nested string, and an error on a later line of a hole has the
  correct column (#1433).
- **Four places obey the `opaque` seal (#1430).** A call of a field of an opaque struct
  outside its unit is CE3025; a constant that constructs an opaque struct gives CE3025, not
  CE0108; the cache fingerprint includes the marker. A template in a bundled stdlib unit gets
  the marker gate of its unit (#1436).
- **`sleft`, a negative character index and `find_last` scan the text one time (#1412,
  #1435).** `find_last` and `rsplit_once` search from the end.
- **The optimizer gets the target machine of the module triple and the level (#1434).**

- **Five shapes that stopped the compiler with CE0158 (#1426).** A change by a call that
  reads its receiver is CE2412; a move before an argument that borrows the same value is
  CE2401 in both orders; a destructure of a borrowed return over a temporary is CE2444; a
  concat of a borrowed return over its receiver and a view of a view local
  (`v := w[0..7][1..5]`) compile and run. `step(poke it, wipe(poke xs))` read freed memory
  and is now CE2412.
- **A view of a temporary under a slice or a part compiles (#1407).** `s.trim()[1..]`,
  `s.trim().as_bytes()`, `first(peek s)[0..6]` and `xs.get(0).or_err(..)??.trim()` gave a
  false CE2437.
- **The binders of a `match` over a view keep the owner borrowed in the arm (#1437).**
  `match s.split_once(":")` kept only the temporary view borrowed, so a part of the payload
  could live after a change of `s`.
- **A read of a disjoint part in the statement of a part move compiles (#1409).**
  `take(nom x.bytes, x.n)` stopped the compiler with CE0158 in the SLIR verifier.
- **`x[a..=-1]` and `x[a..=i64 max]` stop the program with RE2028 (#1427).** Before, the
  first gave an empty view and the second printed a wrong bound.
- **A concrete iterator extension target settles its item mode (#1431).**
  `extend Iterator@(peek i32)` takes `xs.iter()`, as do tuple and `Maybe` items; the two
  spellings of a plain item are one key (CE0101 for a second method of the same name). A
  method-generic extension that hides a built-in method on a concrete target is CE2097.
- **`char` in `match` and constants (#1432).** A dead arm in the surrogate gap is CE2118; a
  string bound of a `char` range arm asks for a char literal; `const char C = 'a' as char`
  compiles; a character above U+FFFF that does not print is written `U+10FFFF` in a
  diagnostic.

- **A binding through `or_err` and `??` borrows the owners of its value (#1416).**
  `let string s = it.next().or_err(nom E.Fail())??` and the same form over a user `peek`
  function now borrow the iterator or the source. A move or a change of that owner while
  `s` lives is CE2412, and a view of a temporary is CE2444. Before, these programs
  compiled and read freed memory. The borrow pass and SLIR use one owner walk.
- **A refill from a string view of its own slot is CE2430 (#1418).** `xs.fill(xs[0].trim())`
  and the same form with `.sleft(2)` or a slice compiled and read freed memory.
- **An item of an iterator that owns storage borrows the iterator (#1417).** An item of
  `next()` on a `chain` or a `zip` of a lent and an owned iterator now keeps the iterator
  borrowed. A move of the iterator, or a second `next()`, while the item lives is CE2412.
- **A `peek` function cannot answer an iterator that owns storage (#1439).** A `peek`
  return of `xs.iter().chain(nom ys.iter())` with an owned `ys` is now CE2443. Before,
  an item of that iterator could live after its storage was freed. Answer an owned
  iterator without `peek`.
- **A `peek` or `poke` binder from a let-borrow borrows its real owners (#1424).** A
  change of the owner of a let-borrow while its binder lives is CE2412, and a `poke`
  binder of a read-only borrow is CE2426.
- **A temporary view as an index, slice or repeat base checks the change log (#1425).**
  `s[0..5][i]`, `s.trim()[0..2]` and `[s.trim(); n]` with a change of `s` in the same
  statement are CE2412. Before, the slice forms read freed memory and the `trim()` forms
  stopped the compiler with CE0158.
- **`read_text` reads at most 3 more bytes to complete a character (#1419).** Before, a
  stream of lead bytes made it read to the end of the stream.
- **The scanner of string holes runs in linear time (#1420).** A string with many unclosed
  nested holes took exponential time before the CE6002 error.
- **`extend Iterator@(peek T)` keeps the item mode (#1421).** The extension takes only an
  iterator that lends its items; on owned items the call is CE2008.

- **A view that a statement reads after a change of its owner is CE2412 (#1404).** An
  interpolation reads each hole when it joins the holes, after every hole ran. A view that
  no `let` names (an element `ys[0]`, a field, the answer of a get-out) lives until the end
  of the call or the join that consumes it. A change of an owner of the view before that
  end is now CE2412, with a note at the read. Before, `"{v} {bump(poke ys)}"` with
  `let string v = ys[0]` stopped the compiler with the internal error CE0158, and
  `"{ys[0]} {wipe(poke ys)}"` compiled and read freed memory. A statement that consumes
  the view before the change compiles and runs: `xs.push(xs.get(0).realise("-"))` and
  `names.push("{names[0]}!")`.
- **A borrowed destructure of a call or of a `??` compiles.**
  `let (string k, string v) = xs.get(0).or_err(nom StdError.Error)??` over a
  `List@((string, string))` stopped the compiler with the internal error CE0000. Now each
  binder is a view of the list, under the rules of CE2411 and CE2412.
- **A program that cuts no string does not link the UTF-8 scans (#1395).** The scans of
  `s[a..b]` and `s[i]` are in the stdlib unit `collections/strings`. Before, the compiler
  linked that unit for each index and each slice, also of an array, because it made the
  choice before the typecheck. A program that indexed only an array linked
  `collections/strings`: about 40 ms more compile time and about 2.2 KB more binary. Now
  the choice reads the types: only a slice or an index of a `string`, or a `len()` that
  counts characters, links the unit.
- **`trim()`, `tleft()` and `tright()` read only inside the string (#1396).** The loop of each
  method loaded the next byte before it tested the bounds. On an empty string or a string of
  whitespace only, it read one byte after the end (or before the start) of the buffer, and a
  program could crash when the buffer ended at the end of a page. Now the bounds test comes
  first. The answers do not change.
- **The stdlib doc-block gate and the dead-code gate see a diagnostic in a stdlib module
  (#1400).** The compiler prints the location of a bundled stdlib module as `<name>`, so
  the two gates of the test runner found no diagnostic there and passed with a fault. The
  gates now read the `<name>` location. The two external variables of `<sys/env>` that the
  gates did not see get a doc block.

- **`accept` on a listener with a receive timeout gives `NetError.TimedOut` on macOS.**
  `sock_tcp_accept` of `<net/socket>` (and so `TcpListener.accept()` of `<net/tcp>`) reads
  the receive timeout of the listener with `getsockopt()`. When there is a timeout, it waits
  for a connection with `poll()` before it calls `accept()`, on each platform. Before, on
  macOS, `accept()` waited until a connection arrived, because macOS does not apply
  `SO_RCVTIMEO` to `accept()`. `<sys/platform>` has new constants for `poll()`: `POLLIN`,
  `POLLFD_SIZE`, `POLLFD_FD_OFFSET`, `POLLFD_EVENTS_OFFSET` and `POLLFD_REVENTS_OFFSET`
  (#1368).
- **Inline runtime functions link in incremental builds at `--opt O1`, `O2`, and `O3`.**
  Each unit now gives `INLINE_RUNTIME_SYMBOLS` (`llvm_strlen`, `llvm_strcmp`,
  `utf8_char_count`) `weak_odr` linkage instead of `linkonce_odr`. Before, GlobalDCE
  removed unreferenced `linkonce_odr` bodies from each unit, so a precompiled stdlib
  bitcode unit such as `<net/socket>` failed to link with undefined `llvm_strlen` (#1358).
- **A read of an external variable converts the loaded value with its own declared type.**
  Two declarations of one C global as `ptr` and `Maybe@(ptr)` (in two blocks, in one block
  under two names, or across two units) now compile and convert each read by the type of
  its own `Global` place. Before, every read used the first declaration's type and stopped
  with an internal error `CE0000` (#1360).
- **A bare `[]` takes the `T[]` of its position.** `let string[] names = []` and
  `walk(".").realise([])` gave the internal error CE0000. Now a bare `[]` is an empty
  dynamic array, as `from([])` and `new()` are: in a `let`, an argument, a return or a
  `.realise()` default. A `T[N]` position refuses it with CE2011, because a fixed array
  holds at least one element. A position with no type gives CE2111.
- **`--lib-info` lists a perk implementation on a concrete instance of a generic type.**
  `extend Box@(string) with Describe:` was in no list of the `templates` index, so the
  report did not show it. Now `perk_impls` has it, with the instance as its target, when
  the perk, the generic type and each type argument are public. A built-in type argument
  is public. The record shape does not change.
- **A `break` or a `continue` in a lambda that stands inside a loop is refused.** It is
  now `CE1003` at the `break` or the `continue`, as in a lambda with no loop around it. A
  lambda body starts with no loop, as a function body does. Before, the compiler stopped
  with an internal error (#1272).
- **A `nom` move in the condition of a `while` loop is `CE2405`.** The condition runs
  before the body on every iteration, so the borrow pass now checks it in each round of
  the loop. Before, the compiler stopped with an internal error `CE0000` (#1271).
- **A `nom` move in the right operand of `and` or `or` is a move on some paths.** The right
  operand runs only when the left operand does not decide the result, so the borrow pass
  now joins the path that skips it with the path through it, as for the two blocks of an
  `if`. The local is freed one time on each path. Before, a program such as
  `if (n < 3 and take(nom s)):` stopped with an internal error `CE0000`.

## [0.17.0] - 2026-11-11

The compiler has a new pipeline. The semantic passes and the backend now work on two
typed intermediate representations, SHIR (high level, after name and type resolution)
and SLIR (low level, where the control flow, each move and each drop are explicit),
where they worked on the syntax tree before. A language rule did not change, and every
program of the test corpus compiles to the same result, with the exceptions that the lists
below name. Most of these exceptions are faults of the old pipeline that the new one does
not have. A program does not need a change. A `.slib` built by 0.16 needs a rebuild: it
requires the compiler minor version that built it, so 0.17 refuses it with `CE3503`
(`--ignore-compiler-version` skips the check).

### Added

- **`--dump-shir PATH` and `--dump-slir PATH`.** Write the SHIR or the SLIR of each body
  to `PATH` (`-` prints it). The text is the same on every run, and the compile goes on
  as usual. With `--lib-info` the flags have no effect (`CW0003`), and a dump that cannot
  be written is `CW0005`. See `docs/compiler-reference.md`.
- **A SLIR verifier.** Each SLIR function is checked on every compile: types of places,
  no read after a move, one terminator for each block, one move or one drop of each owning
  value on each path, the convention of each argument of a call. A rule that the compiler
  breaks is the internal error `CE0158`, with the function and the rule. A compiler fault
  is now an internal error with a code and a message, and no wrong program is written.
  The internal errors `CE0156` and `CE0157` name a type, a callee or an ownership fact that
  the compiler did not record for a node of a body.

### Changed

- **The text of a failed `expect`** is `Runtime Error RE2029: expect failed at
  <file:line:col>: <msg>`. The program stops with exit code 1.
- **A temporary drops at the end of its statement.** This holds for each temporary: a
  discarded call result and a method receiver in an interpolation hole too. A program
  sees it only through a `drop()` that prints. For example, in
  `println("{mk().is_some()}")` the value of `mk()` now drops after the print. A discarded
  `pop` result now drops at the end of its statement, where it dropped at the end of the
  scope.
- **Written type arguments on a struct construction are `CE6102`**, with no alias
  (`Pair@(i32, i32)(1, 2)`) and behind an alias (`geo.Box@(i32)(1)`). The old compiler
  accepted them. Write the type in the `let`, or let the arguments solve it.
- **A bare variant at a position of a different declared type is a type error.** At an
  `i32` position, `let i32 y = Maybe.None` and `y := Maybe.None` are `CE2002`,
  `id(Maybe.None)` is `CE2006`, and `return Maybe.None` is `CE2003`. The old compiler gave
  the internal error `CE0056` ("cannot determine type for variable"), or no diagnostic when
  the body had another error.
- **A constraint that a generic template breaks is `CE4006` at the template.** The text
  names the type parameter (`type T`) with a note at its declaration and a help. The old
  text named the type of the instance and the note "this instance is required by the call
  here". The warning `CW1001` for an unused parameter of a template can come beside the
  error.
- **The caret of `CE4006` at a generic call that only its arguments solve** covers the whole
  call.
- **A lambda with the wrong number of parameters for a function-typed parameter of a
  generic** is `CE2006` with the two function types, where it was `CE2060`.
- **A call with no `nom` marker at a `nom` parameter** (`eat(s)`) is `CE2427`, and the
  argument stays alive. A later `eat(nom s)` is no `CE2405`, and the note of the next
  `CE2405` is at the first `nom` use.
- **The expression in `CE2411` and `CE2412`** (an adapter chain, the receiver of a `nom self`
  call) is the text as the source writes it. The old text was `<expression>` for each form
  outside a closed set.
- **`CE0052` for an array of `ptr`** names `ptr[]` as the type that cannot hash, where it
  named `ptr`. The code is the same.
- **A closure rule is stricter, where the old compiler built a program that crashed.** A use
  of a closure after `let g = f`, a second capture of one owning local, and a rebind to a
  capturing lambda in a branch that may not run are `CE2405`. A store into one capture slot
  (`n := n + 1` in a lambda) stays legal.
- **A range given to the `zip` adapter** (`xs.iter().zip(0..3)`) is `CE2122`, where it was
  `CE2427`. The free `zip` of `<collections/iter>` adds `CE2060`, because no argument solves
  its type argument.
- **A repeat count of a fixed literal that the compiler cannot read, in an argument position,
  is `CE2017`**, where it was the internal error `CE0042`. A static that the type does not
  have is `CE2102`, where it was an internal error or no diagnostic.
- **A chain of perk copies that grows without end** is `CE0151`, where it was `CE0149`
  at the template. A wrong count of a static adds no `CE2427` for a parameter that does not
  exist.

### Documentation

- **Reference pages for the two intermediate representations**: `docs/internals/shir.md`
  and `docs/internals/slir.md` list each node, each table and each verifier rule, and show
  how to read a dump. `docs/design/ir.md` is the design.

### Fixed

- **A function value of a variadic function is refused.** `let fn(i32[]) -> i32 f = sum`,
  where `sum` takes `...i32`, is now `CE2093` at the name. Before, it compiled to a binary
  that freed the array two times or read two integers as an array.
- **A call that gives one owning local to two positions of a variadic tail** (`tot2(w, w)`
  with an owning `w`) is `CE2405` at the second `w`. Before, it compiled to a binary that
  freed the string two times (exit 133).
- **A change of the owner of a view on a path that leaves the loop of the view** is `CE2412`.
  So is a change of the owner in a walk in place through a `poke` reference
  (`let poke Words r = w`, then `foreach(s in r):` with `w.items.clear()` in the body).
  Before, the program compiled and read freed storage.
- **`let b = a` of an iterator that borrows its source (from `.iter()`) moves it.**
  `return b` from a `peek` function works, and a later use of `a` is `CE2405`. Before, the
  copy compiled and crashed at run time.
- **A perk method on an instance that only the return type of a generic call names**
  (`extend Box@(Pt) with Named`) compiles. Before, it was `CE2008`, or the internal error
  `CE0024`.
- **An override of `Display`, `Eq` or `Hashable` runs on such an instance.** Before, the
  compiler used the derived form with no diagnostic, so the output was wrong.
- **The receiver of a perk method with `peek self` or `poke self` is evaluated one time.**
  Before, it was evaluated two times, and its side effects ran two times.
- **Two perk implementations on a generic target that give one method to one type** give
  `CE4015` at the second implementation and no false `CE2008` at the call.
- **A `bool` that the program reads through a `peek` reference** prints `true` or `false`,
  where it printed `1` or `0` (#1275).
- **A method call on a `var` of type `T[]` behind a `use ... as` alias** (`st.names.len()`)
  compiles. Before, it was the internal error `CE0042`.
- **A `var` of a function type given as an argument** compiles and runs. Before, it was an
  internal error.
- **An interpolation that reads an owning `var` that a call in the same string rebinds**
  (`"{text}{bump()}"`) reads `text` when it is printed and shows the new value. Before, it
  showed the old value.
- **A public constant of a binary or hybrid library that names a private function** compiles
  and runs in a consumer. Before, each consumer got `CE1001`. A consumer of a private `var`
  of such a library gets `CE3005` alone, where it also got `CE1001`.
- **A valid program that the old compiler stopped with an internal error now compiles:**
  a function value in a constant, in a payload or a field of a constant; `.clone()` of a
  named function; `alloc` called on an `Own` value; `destroy` of an `Own` field;
  `starts_with` and `eq_range` with a `T[N]` or an empty `new()`; a `Box@(peek i32)` instance.
- **A private constant of another unit behind an alias** is `CE3005` one time, where it was
  reported three times. A constant of a wrong type in a `let` is `CE2002`, where it was the
  internal error `CE0000`.
- **`poke from([0; 4])` into a `poke u8[]` parameter** is `CE2404` alone, with no false
  `CE2006`.
- **A `let peek` of a value that is no place** is `CE2404` alone, with no `CE2412` at a later
  change of the owner.
- **A `foreach` binder of type `ptr` in a unit with no `unsafe external` block** is `CE5009`
  alone, with no `CE2034` beside it.
- **A constant holds the value of a literal that spells bits**, as a body does:
  `const i8 A = 0xFF` holds -1, and `const i8 B = A + 1` is 0. The constant evaluator
  kept the written value (255), so an operator on it was a false `CE2077`, and SLIR
  lowering stopped with the internal error `CE0000` "a constant value that its type cannot
  hold" (#1274).

### Known issues

- A static with a method-level type parameter on a generic target
  (`extend Box@(T) static make@(U)(nom T a, U seed)`) is the internal error `CE0000`
  "no copy of 'make' applies" (#1276).

## [0.16.0] - 2026-10-11

Sushi has iterators as values. An `Iterator@(T)` is a type a program can write, with lazy
adapters, and a `peek T` return lends a borrow out of a function. A slice `data[a..b]`
views an array with no copy. A `match` takes string arms, `|` alternatives and integer
ranges, and a byte literal `a'x'` writes one byte. The predefined perk `Clone` joins the
generic constraints. These are breaking changes: a method of a unit is private unless it
is `public`, a generic body is checked where it is written, a range always goes up (use
`.rev()` to count down), and every `.slib` built by 0.15 needs a rebuild.

### Added

- **The predefined perk `Clone`.** `fn clone() Self`, structural: every type that holds no
  resource satisfies it, and a handle (`File`, `TcpStream`, a struct that holds one) does
  not. A generic body that calls `.clone()` on a `T` writes `@(T: Clone)`. The built-in
  `.clone()` is the contract, so `extend X with Clone` is the new `CE4017`. `.share()`
  stays the way to get a second owner of a handle.
- **Bounds in an `extend` target.** `extend List@(T: Clone) filter(...)`,
  `extend (T: Clone)[] second()` and `extend Box@(T: Display) with Show:` put a bound on a
  type parameter of the target. A receiver whose type argument does not satisfy it is
  `CE4006` at the call, and the compiler makes no copy of the method for it. An extension
  and a perk implementation also inherit every bound that their type declares, and
  `extend HashMap@(K, V)` gets `K: Hashable + Eq`. A bound outside the top level of an
  `extend` target is the new `CE6110`, a bound on a name that is a type is the new
  `CE2124`, and a bound in the target of `Drop` is the new `CE4019`.
- **`expand(_ in args)`.** The binder of an `expand` takes the lints of a `foreach` item:
  `CW1001` when nothing reads it, `CW1002` for a shadow, and `_` discards the element.
- **`<encoding/binary>`.** Fixed-width unsigned integers in a `u8[]` and back, as bare
  extension methods on `u8[]`. `buf.read_u16_le(at)`, `read_u16_be`, `read_u32_le`,
  `read_u32_be`, `read_u64_le`, `read_u64_be` answer `Maybe@(T)`: the bytes at `at`, `le`
  with the least significant byte first, `be` with the most significant byte first, and
  `Maybe.None()` when `at` is negative or the value does not fit. `buf.push_u16_le(v)` to
  `push_u64_be(v)` append the bytes of `v` in that order. No alignment and no padding; a
  signed value or a float goes through its bits (`v as u32`, `f.to_bits()`).
- **`index_of_from(v, start)` on `T[]`, `T[N]` and `List@(T)`.** The first index at or
  after `start` where the element equals `v`, or `Maybe.None()`. A negative `start` is 0;
  a `start` at or past the end gives `Maybe.None()`. `List@(T)` also gets `contains(v)`
  and `index_of(v)`, with the rule of the array methods, so the three search methods are
  on every container. An element with no equality is CE2100.
- **`starts_with(prefix)` and `eq_range(start, other)` on `T[]` and `T[N]`.** True when
  the first elements, or the elements from `start`, equal the elements of the other
  array (fixed or dynamic, of the same element type). An empty prefix gives true; a range
  that is not inside the receiver gives false; nothing traps.
- **`first()` and `last()` on `List@(T)`.** The rule of the array methods: a borrowed view
  of the element, or `Maybe.None()` on an empty list.
- **`extend_back(dist, count)` on `T[]`.** Appends `count` copies of the elements that
  start `dist` back from the end, read after the earlier appends, so a `count` larger than
  `dist` repeats the last `dist` elements (the LZ77 back reference). The array grows one
  time. A `dist` outside `1..len()`, or a `count` of 0 or less, appends nothing.
- **`reverse_bits()`, `leading_zeros()` and `trailing_zeros()` on `u8`, `u16`, `u32` and
  `u64`.** `reverse_bits` reverses all the bits of the width. The two counts answer
  `i32`, and the width for 0. A signed value goes through its unsigned twin
  (`(x as u32).leading_zeros()`).

- **The Sushi half of `<collections/strings>`.** The module now has two halves: the
  built-in methods stay in the stdlib bitcode, and new methods are written in Sushi
  (`src_sushi/collections/strings.sushi`). A method of either half needs no import.
  The new methods are bare and total:
  - `s.parse_u8(base)`, `parse_u16`, `parse_u32`, `parse_u64`, `parse_i32`, `parse_i64`:
    a strict parse in a base from 2 to 36. The text holds the digits of the base and
    nothing else: no space, no `+`, no `0x` prefix, no `_`, not empty. A signed form
    takes one leading `-`. An overflow, a bad base and every other fault give
    `Maybe.None()`. `to_i32()` stays the lenient decimal parse.
  - `s.trim_start_matches(t)`, `s.trim_end_matches(t)`: remove every repeat of `t` at
    that end.
  - `s.lines()`: splits at `\n` and removes a `\r` immediately before it; a final `\n`
    does not start an empty line. `s.split_whitespace()`: splits at each run of the
    bytes 9 to 13 and 32, with no empty token. `s.chars()`: one string for each UTF-8
    character, by the rule of `len()`. Each answers a `string[]`.
  - `n.to_hex()`, `n.to_hex_width(w)`, `n.to_bin()`, `n.to_bin_width(w)` on the eight
    integer types: lower case, no leading zero, or zero padding to `w` digits. A signed
    value gives the two's complement bits of its own width (`(-1 as i8).to_hex()` is
    `"ff"`).
  - `x.to_fixed(p)` on `f64` and `f32`: exactly `p` digits after the point, rounded as C
    `printf("%.*f")` rounds.
  - `StringBuilder`: `StringBuilder.new()`, `push(s)`, `push_byte(b)`, `size()`,
    `is_empty()` and `finish()`, which takes the buffer with no copy.
- **`<encoding/hex>` and `<encoding/base64>`.** `encode(u8[] data) string` and
  `decode(string text) u8[] | E` in each module. Hex writes lower case and reads either
  case; `HexError` is `OddLength` or `BadDigit(at)`. Base64 is RFC 4648 section 4, the
  standard alphabet with `=` padding; `Base64Error` is `BadLength`, `BadChar(at)` or
  `BadPadding`. Both modules export `encode` and `decode`, so a program that imports two
  of them writes `use <encoding/base64> as b64`.
- **`buf.extend_str(s)` on `u8[]`.** Appends the bytes of a string with one copy. Core,
  no import. `buf.extend(s.to_bytes())` copied each string two times.
- **String arms in a `match`.** A string literal (`"get"` or `'get'`) is a pattern in
  every position where an integer literal is one: the top of an arm, an enum payload
  (`Maybe.Some("--help") ->`), a tuple element (`("go", dir) ->`) and an `Own(...)`
  pattern. The scrutinee can be any `string`: a local, a parameter (`peek` too), a field,
  an element, a `var`, a literal or a temporary, which the match owns and frees on every
  path; `match nom s:` hands a local to the match. The match compares bytes, by the rule of
  `==`: the size, then the content. There is no case folding, no collation and no Unicode
  normalization, and a prefix does not match. The value is read after escape processing,
  so `"a"` and `'a'` are one value. The arms are tested in source order. A string match
  must end with `_` (`CE2074`), and two arms with one value are `CE2075`. A string arm on
  a scrutinee that is not a `string`, an integer or an enum arm on a `string` scrutinee,
  and a string arm beside an integer arm are `CE2076`. A nested string literal over a
  value that is not a `string` is `CE2119`. A double-quoted pattern with an interpolation
  hole (`"{x}" ->`) is the new `CE2123`; `'{x}'` matches the braces as text. A named
  constant as a pattern (`GET ->`) and several literals in one arm (`"a" | "b" ->`) are
  not part of this change.
- **Byte literals.** `a'x'` is the ASCII code of `x`: one byte, 0 to 255. It holds exactly
  one character or exactly one escape. A character from 0 to 127 is written as itself
  (`a'/'`) or as an escape. A byte from 128 to 255 is written as an escape only
  (`a'\xe9'`). The escapes are `\n`, `\t`, `\r`, `\0`, `\\`, `\'`, `\"` and `\xNN` with
  two hex digits, and `\xNN` is legal below 128 too. A character above 127 written as
  itself (`a'é'`) is an error, because a Sushi string is UTF-8 and the character is more
  than one byte. The literal takes its type from the position, as a number literal does,
  and the default is `u8`. A value that does not fit is `CE2073`, by the decimal rule:
  `a'\xc8'` does not fit an `i8`. Beside a bare number literal in one operation, the
  number literal takes `u8` (`a'a' + 1` is `u8` in either order). A byte literal is legal
  in an expression, in a `const` initializer and as a `match` arm, nested too
  (`Maybe.Some(a'/') ->`). Two new codes: `CE6014` for a malformed byte literal (empty,
  more than one character, an unknown escape, a `\x` without two hex digits) and `CE6015`
  for a character above 127; its help gives the UTF-8 bytes. `CE2076` has two new helps
  for the wrong quote form of an arm: `'/'` on an integer scrutinee suggests `a'/'`, and
  `a'/'` on a `string` scrutinee suggests `'/'`.
- **The `<text/ascii>` module.** Ten methods on `u8`, for a parser that reads bytes:
  `is_ascii_digit`, `is_ascii_upper`, `is_ascii_lower`, `is_ascii_alpha`,
  `is_ascii_alnum`, `is_ascii_hex` and `is_ascii_space` answer `bool`; `to_ascii_lower`
  and `to_ascii_upper` answer `u8`; `hex_value` answers `Maybe@(u8)`, the value 0 to 15
  of a hex digit. Each method tests the byte value only. No locale is read, a byte from
  128 to 255 is never in a class, and the two case maps return it unchanged.
  `is_ascii_space` is true for the six bytes of C `isspace`: 9, 10, 11 (VT), 12 (FF), 13
  and 32. Every method is bare: a call gives the value, with no `??`.
- **`.rev()` on a range.** `(a..b).rev()` yields the values of `a..b`, last first:
  `(0..n).rev()` counts from `n - 1` down to 0 and is empty when `n` is 0. It is legal in
  a `foreach` and as an element of an array literal (`[(0..5).rev()]` is
  `[4, 3, 2, 1, 0]`), and on a range only. A `rev` with an argument is CE2009.
- **`|` alternatives in a `match` pattern.** One arm takes several patterns, at the top
  level and nested: `"http" | "ws" -> 80`, `Maybe.Some(1 | 2 | 3)`. Each alternative binds
  the same names, with the same types and the same mode (`Shape.Circle(r) | Shape.Ring(r)`);
  a difference is CE2126. An alternative that can never match is CE2118, and a value
  repeated in one arm or across arms is CE2075. `1||2` with no space is a parse error, with
  a help.
- **Integer ranges in a `match` arm.** `0x80..=0x8f ->`, `a'0'..=a'9' ->` and `0..10 ->`,
  at the top level, nested and as an alternative, on an integer scrutinee. A bound is an
  integer literal in any form. A bound outside the type is CE2073, a range whose bounds go
  down is CE2125, an empty range is CE2118, and two arms that share a value are CE2075.
- **`Iterator@(T)` is a type a program can write.** After `use <collections/iter>`, a
  signature names `Iterator@(T)` (owned items) or `Iterator@(peek T)` (borrowed items), and
  a tuple item takes `peek` on an element: `Iterator@((i32, peek string))`. With no import
  the name is CE2001, and behind `use <collections/iter> as it` it is `it.Iterator`. For an
  item that holds no resource, `Iterator@(peek T)` and `Iterator@(T)` are one type, also
  inside a generic instance (`Maybe@(Iterator@(peek i32))` is `Maybe@(Iterator@(i32))`).
  A user struct or enum named `Iterator` is CE0004 or CE0006, as for `HashMap`. `poke`
  is not an item mode, and `peek` in every other type position keeps its error (CE2419,
  CE2415, CE6107). A binary library's manifest carries the mode, and `--lib-info` prints it
  (`docs/design/iteration.md`, ruling 9).
- **An `Iterator@(T)` is a value.** It can be stored, passed, returned and walked. `.iter()`
  on `T[]`, `T[N]` and `List@(T)`, and the four HashMap iterators, answer
  `Iterator@(peek T)` and copy nothing. An iterator over a place borrows the owner of the
  place: the owner is frozen until its last use (CE2412), and it cannot be given with
  `nom`, returned, stored or captured (CE2411). An iterator over a temporary, a range and
  `Iterator.new(nom x)` own what they walk. A range is a value where `Iterator@(i32)` is
  expected; CE2122 holds in every other position. `Iterator.new(nom x)` makes an iterator
  of any value with `next()` answering `Maybe@(T)`. `it.clone()` copies the cursor; the
  clone of an iterator over a value that holds a resource stops with the new RE2027. A
  `foreach` over `xs.iter()`, `m.keys()` or a range stays a direct walk with no
  allocation (`docs/design/iteration.md`, ruling 10).
- **Lazy adapters on `Iterator@(T)`.** `it.map(nom f)`, `it.filter(nom pred)`,
  `it.enumerate()`, `it.zip(nom other)` and `it.clone_each()` answer a new iterator and do
  no work until a `foreach` or a consumer asks for an item; `it.fold(nom init, nom f)`,
  `it.partition(nom pred)` and `it.collect()` walk the iterator to its end. A chain walks
  its source one time and allocates one result:
  `xs.iter().filter(nom p).map(nom f).collect()`. The adapters need no import. `filter`
  keeps the item mode, `map` answers the owned result of its function, `enumerate` and
  `zip` keep the mode of each side (`Iterator@((i32, peek string))`), and `clone_each`
  makes each item owned. An adapter over a borrowed iterator borrows the same owners, and
  `zip` of two borrowed iterators borrows both. `collect` and `partition` over a `peek` item
  of an owning type are the new CE2129, with the help `.clone_each().collect()`
  (`docs/design/iteration.md`, ruling 11).
- **A slice: `data[a..b]` and `data[a..=b]`.** A range in an index position is a borrowed
  `T[]` view of a part of a `T[]` or a `T[N]`, and nothing is copied. The range must hold
  `0 <= a <= b <= len()`, else the program stops with the new RE2028; readable bounds that
  go down are CE2125. The `dont_panic` marker keeps this check. A `let` of a slice borrows
  the array, which is frozen while the slice lives (CE2412). A write through a slice is
  CE2426, and a slice cannot be returned, stored, captured or given with `nom` (CE2411).
  A slice of a temporary is legal in one statement, and a `let` of one is the new CE2437.
  A string has no slice, and neither has a reversed range (CE2122). `send_all` and the
  zlib decoder now give a slice where they copied a part of an array
  (`docs/design/slices.md`).
- **A borrowed return: `peek T`.** A named function or method returns a view of one of
  its arguments, with no copy: `fn head(i32[] xs, i32 n) peek i32[]: return xs[0..n]`, and
  `peek T | E` with a channel. The answer may borrow `self` (when the receiver borrows) and
  each borrowed parameter whose type owns a resource; in a generic template a type
  parameter counts as owning. The caller's answer borrows the owners of every source
  argument: each one is frozen while it lives (CE2412), and the answer cannot be stored,
  returned or given with `nom` (CE2411). New errors: no source (CE2438), a lambda or a perk
  method (CE2439), a `nom self` method (CE2440), a function value of such a function
  (CE2441), an `E` that owns (CE2442), a body that returns no borrow of a source (CE2443),
  and a `let` of an answer over a temporary argument (CE2444). `peek Iterator@(T)` returns
  a borrowed iterator; its state moves to the heap at the return. A binary library records
  the mode (templates schema 11), and `--lib-info` prints it. `<encoding/msgpack>` reads a
  string payload with no copy (`docs/design/borrow-model.md`, section 10h).

### Changed

- **The eager combinators are forwarders over the adapters.** `xs.map(f)`, `xs.filter(p)`,
  `xs.fold(init, f)`, `xs.enumerate()`, `xs.zip(ys)` and `xs.partition(p)` on `List@(T)`
  and `T[]` keep their signatures and their answers; each body is one call of the built-in
  adapters. An import of `<collections/iter>` that a unit uses only for a method call
  gets CW3006 under `--warn-unused`, also when the import has a free function of the same
  name.
- **A `foreach` over a borrowed iterator value freezes its owners for the loop.** A change
  of the container in the body of `foreach(x in xs.iter().clone())` or of a loop over an
  adapter chain is CE2412, as for `foreach(x in xs.iter())`.
- **CE2127 is retired.** A HashMap iterator is a value with its own `next_fn`, so it is
  legal outside the iterable of a `foreach`. A borrowed HashMap iterator given to a `nom`
  parameter, a constructor or a payload is CE2411, as every borrowed iterator is. An
  iterator over a place given to a user function with `nom` (`h(nom xs.iter())`) is CE2411
  too; an iterator over a temporary (`h(nom make().iter())`) is legal.
- **A `foreach` over a `poke` value walks it in place.** When the iterable is reached
  through a `poke` reference (a `poke` parameter, a `poke self` receiver, a `let poke`
  binding, or a field or an element of one), `next()` runs on the caller's value and the
  loop does not take it. After the loop, a `break` or a `return`, the caller continues
  where the walk stopped. Before, an owning value was `CE2411`, and a plain value was
  copied, so the walk did not change the caller's value. A plain or a `peek` borrow keeps
  the old rule (`docs/design/iteration.md`, ruling 6).
- **Breaking: the visibility of a method changed.** A method that comes with a type needs
  no import, and an extension method is a name of its unit. The rules
  (`docs/design/extension-visibility.md`):
  - R1: every stdlib method on a built-in type (a primitive, `string`, `T[]`, `T[N]`,
    `List@(T)`, `Own@(T)`, `Maybe@(T)`, `Result@(T, E)`) is available in every unit with
    no import: `s.len()`, `s.lines()`, `n.to_hex()`, `xs.map(f)`, `xs.sort()`,
    `buf.read_u16_le(0)`, `b.is_ascii_digit()`.
  - R2: a stdlib import brings names (functions, constants, types, perks) and never a
    method. Under `--warn-unused`, an import that only a method call reads is now `CW3006`.
  - R3: a type that a stdlib module declares (`HashMap@(K, V)`, `File`, `BufReader@(R)`)
    needs the import for its name and its static methods; its public methods travel with
    it. `SeekFrom.whence()` moved from `<io/fs>` to `<io/contracts>`, the home of
    `SeekFrom`, so it travels with the type.
  - R4: a user extension with no marker is private to its unit. A call from another unit is
    `CE3005`.
  - R5: `public extend T name(...)` in the unit that declares `T` travels with the type:
    any unit that holds a `T` calls it with no import.
  - R6: a public extension on a type that its unit does not declare (a built-in type, an
    array, the type of another unit) is visible in its unit and in each unit that imports
    it, with `use`, `use ... as` or a `public use` chain. A call elsewhere is the new
    `CE3022`, and the help names the import.
  - R7: a static method follows R4 to R6.
  - R8: a perk implementation and a conversion do not change. `public` before
    `extend T with P:` or `extend A as B:` is a parse error (`CE6001`).
  - R9: the syntax is `public extend T name(...)` and `public extend T static name(...)`.

  Collisions: two extensions of one name on one type in one unit are `CE0101`. Two private
  ones in two units are legal, and each unit calls its own. A unit's own extension wins
  over an imported public one, with the new warning `CW3007`. Two imported public ones and
  no own one are the new `CE3023` at the call. An extension with the name of a method that
  is visible everywhere is refused at its declaration: a stdlib method on a built-in type
  is `CE2097`, a public method of the home unit of the type is `CE0101`, and a method of a
  perk implementation on the type is `CE4007`. So a new stdlib method on a built-in type
  can refuse a user extension of the same name that compiled before. Under
  `--warn-unused`, a private extension that nothing in its unit calls is `CW1004`. The
  error `CE3015` (a missing stdlib import for a method) and the warning `CW3003` (a library
  extends a type that it does not declare) are retired. A library records the marker and
  the unit of each extension: the templates schema is 10, and a binary or hybrid library of
  an older schema is refused (`CE3512`) and must be rebuilt. To migrate, write `public`
  before each extension that another unit calls, and a `use` of its unit where R6 asks for
  one.
- **Breaking: a generic body is checked where it is written.** The compiler checks each
  template one time, also when no code calls it: a generic function, a generic or array
  extension, an extension with a method-level type parameter, a perk implementation on a
  generic or array target, and a pack template with its `expand` body. In that check a type
  parameter is opaque, and the body can do with a `T` only what a constraint promises:
  `==` and `!=` need `Eq`, `<` and the other order operators need `Ord`, a hole, `print`
  and `println` need `Display`, `.hash()` needs `Hashable`, and `.clone()` needs `Clone`.
  Arithmetic, a field and a cast on a `T` are refused. A template with an unconstrained
  `T` that calls `.hash()`, `.clone()`, `==`, `<` or `{x}` on it stops compiling; the fix
  is the constraint that the help names. A fault is reported one time, at the template,
  with a note at the type parameter, and the copies of that template report nothing more.
  A call, a written type or a constructor that passes `T` to another generic needs the
  constraints of the callee among the constraints of `T` (`CE4006`). A `??` from a
  type-parameter error type `E` into another error type is `CE2511`: a template cannot
  name a conversion for it. A `--lib` build checks every template of the library, so the
  author sees the fault and not the consumer. Whether a value moves or copies, its
  `drop()`, its derived methods, E3 and the ownership of a lambda parameter of type `T`
  stay facts of each instance, and a copy of a clean template reports only those (any
  other error of a copy is the internal `CE0149`). The design is
  `docs/design/checked-generics.md`.
- **Breaking: a value of a type parameter always moves.** A type argument can own, so the
  borrow check of the template treats a `T` as an owning value. A generic that returns,
  stores or passes on a BORROWED `T` (a plain parameter, a field of `self`, an element) is
  `CE2411` at the template, and a `T` used after it moved is `CE2405`, also when every call
  uses an `i32`. A pass-through generic takes `nom T` (and the call writes `nom`), a method
  that gives away a field of its receiver takes `nom self`, or the template adds `Clone`
  and hands on `x.clone()`. The help names these fixes.
- **Breaking: an `expand` may run zero times.** A `return` inside an `expand` does not end
  the path, as a `return` inside a `foreach` does not, so a pack template that returns only
  inside its `expand` is `CE0107` at the template. The copy for an empty pack decided it
  before, and named the copy. A misplaced `expand` is `CE0119` on the written body, also in
  a template that no code calls.
- **The `<collections/iter>` combinators state `Clone`.** `filter`, `enumerate`, `zip`,
  `partition` and `unzip` (the free functions and the methods) clone their elements, and
  `fold` clones its `init`, so each one writes the bound. A `List` or an array of a handle
  gets no copy of them: a call is `CE4006`. A program that holds a `List@(File)` and
  imports `<collections/iter>` compiles now; it gave a `CE2431` for each copy before.
- **Breaking: a range always goes up.** `a..b` is empty when `a >= b`, and `a..=b` is
  empty when `a > b`. A range used to take its direction from its values, so `10..0`
  counted down. A countdown is `(1..=10).rev()` now. A range whose two bounds the compiler
  can read and that goes down is the new error CE2125, with a help that gives the
  `.rev()` form. A range with a computed bound gets no diagnostic: where it counted down
  before, it is now empty. This holds in a `foreach` and in an array literal.
- **An integer `match` that covers every value of its type needs no `_`.** The checker
  counts the cover of literal arms and range arms (a `u8` covered by `0x00..=0x7f` and
  `0x80..=0xff`). A gap is CE2074, and its text names the first value that no arm matches.
  A `_` after a complete cover is CE2118. A string `match` still needs its `_`.
- **The needle of `contains` and `index_of` on an array takes the element type.** A bare
  literal or a bare `Maybe.None()` is typed by the position, as a `push` element is:
  `u8[].contains(2)` was CE2006 and now compiles.
- **New built-in names.** A program that declares its own extension method named
  `index_of_from`, `starts_with` or `eq_range` on an array, `extend_back` on an array,
  `first`, `last`, `contains`, `index_of` or `index_of_from` on a `List`, or
  `reverse_bits`, `leading_zeros` or `trailing_zeros` on an unsigned integer, now gets
  CE2097: a built-in method wins. On a `List` the check is made for each instance the
  program uses, as for the other `List` methods.
- **`sep.join(parts)` takes a `List@(string)`** as well as a `string[]`, with the same
  answer. A `List` of another element type is still `CE2006`.
- **A bulk array append grows geometrically.** `extend`, `extend_range` and `extend_str`
  grow the capacity to at least two times its size when the elements do not fit, so a
  sequence of appends takes linear time. They grew to the exact length before.
- **A generic-target extension method gets its copy at the call.** `extend Box@(T) m()`, a
  static and `extend Box@(i32) m()` are cut for an instance only when a call reaches the
  method, as the copies of `T[]` and of a method-generic already were. A method that no
  call reaches is not checked as a copy and is not emitted. `use <collections/iter>` with
  one `List@(i32)` and no call made 51 copies and now makes none; six `List` element types
  and one `partition` call made 306 copies and now make one. **Code generation changes**:
  the object of a unit is smaller, the set of symbols is different, and the symbols and
  the cache key of the home unit depend on the calls, not on the instances that exist.
  An own template wins when its target bound fails for the instance: the call is `CE4006`.
  A template that grows its own target (`wrap(nom self) Box@(Box@(T))`) and that nothing
  calls no longer stops with `CE0149`. The "required by" note of `CE2084` for an instance
  named in a copy body points at the call that cut the copy, not at the written type.
- The test runner has two directives: `EXPECT_IR_FUNCTION: <pattern>` and
  `EXPECT_IR_NO_FUNCTION: <pattern>` assert that the emitted IR defines, or does not
  define, a function whose symbol matches a glob pattern.

### Fixed

- **A perk implementation from a binary or hybrid library meets `CE4007`.** A consumer
  extension method with the name of a method of that implementation, on the same type,
  compiled, and every call ran the method of the library. It is now `CE4007` at the
  extension method, as for a source library. A generic-target implementation
  (`extend Box@(T) with Show`) is included.
- The `CE4007` note at the extension method named the file of the perk implementation.
  It now names the file of the extension method.
- A copy that names an instance that `CE2084` refuses gave `CE0149` after the `CE2084`. The
  copy is now dropped, so the program gets `CE2084` alone (`T[]` and method-generic copies
  too).
- **A constraint on a method-level type parameter is checked.** In
  `extend Box@(T) pair_with@(U: Weigh)(U other)`, the compiler dropped the constraint of
  `U`: the call compiled, or the fault appeared inside the body of the copy. A call whose
  argument does not satisfy it is now `CE4006` at the call, as for a free function.
- **Two integer arms with one value after the wrap are CE2075.** On an `i8`, `0xff ->`
  beside `-1 ->` stopped the compiler with an internal error (a switch with two equal
  cases). Every literal is now read at the type of the scrutinee.
- **The unary minus on a float flips the sign bit.** `-x` gave `+0.0` for `x` = `0.0`,
  and the literal `-0.0` was positive zero. It is negative zero now, for `f64` and `f32`.


## [0.15.0] - 2026-10-05

Sushi has error types. An `error` declaration is an enum that may be the `E` of a
`Result@(T, E)`, and only an error type may be. A conversion `extend FileError as AppError:`
joins two error types, and `??` and `as` call it, so a function that calls two modules
needs no `match` to change one error into another. `??` takes a `Result` only: a `Maybe`
writes its error value with `or_err`. These are breaking changes: every enum that a
program uses as an error type is declared with `error`, every `??` on a `Maybe` becomes
`.or_err(nom e)??`, and every `.slib` built by 0.14 needs a rebuild.

`map_err(f)` converts an error at one site with no declaration. Several ownership
faults are fixed: a `nom self` method on a call temporary, an identity cast of an owning
value, `??` on a borrowed `Result`, and `.realise` on a temporary each freed or leaked a
value.

### Added

- **The `error` declaration.** `error ParseError:` takes the body of an `enum`: variants,
  payloads, type parameters, doc blocks and `public`. An error type is an enum with a flag,
  so every enum rule applies to it, and it is ordinary data in every position. The seven
  predefined error types are `StdError`, `IoError`, `FileError`, `NetError`,
  `ProcessError`, `EnvError` and `MathError`; `FileMode` and `SeekFrom` stay plain enums.
  `error` is a reserved word in every position except an import path (`<io/error>`,
  `<net/error>`). `--lib-info` prints `error` for such a type, a generic one too.
- **Conversions between error types.** `extend <Source> as <Target>:` declares one, with a
  bare body that consumes `self` and returns the target. `??` calls it when the error type
  of its operand differs from the channel of the body, and `e as Target` calls it on one
  value; `as` consumes its operand by position. A conversion is one step, never a chain.
  Only the unit that declares the target type may declare it (`CE2519`): for a predefined
  type that unit is its home module, and no unit may declare a conversion into `StdError`.
  The source and the target are two non-generic error types (`CE2520`), and a conversion
  into the same type is `CE2521`. A conversion body that casts a value of its own source
  into its own target calls itself and is `CE2523`. A conversion needs no import, and it
  has no leak check.
  An `as` into an error type in a `const` is `CE0108`.
- **`m.or_err(nom e)`** on a `Maybe@(T)` answers `Result@(T, E)`: `Some(v)` is `Ok(v)` and
  `None` is `Err(e)`. It is a built-in method and needs no import. The receiver is
  `nom self`: a named `Maybe` that owns something is spent. A borrowed `Maybe` (a get-out,
  a parameter, a binding) is read through, so `xs.get(0).or_err(nom e)??` binds a borrow;
  when its payload owns a resource, the call is legal only as the operand of `??`
  (`CE2522`).
- **`r.map_err(f)`** on a `Result@(T, E)` answers `Result@(T, F)`, and `f` takes the error
  `nom` (`fn(nom E) -> F`). It converts at one site with no declaration. A named `Result`
  that owns something is spent, and a borrowed one is `CE2411` with the help
  `r.clone().map_err(f)`. `F` must be an error type.
- **A library carries its conversions.** A binary or hybrid manifest has a `conversions`
  key (a `conversion` record: source, target, link symbol), and the `enum` and generic
  enum records carry `is_error`. `--lib-info` and `slib-info` print a `Conversions`
  section, one line per pair: `  extend LowError as LibError`.

### Changed

- **The `E` of every `Result@(T, E)` is an error type.** The rule covers both spellings
  (`T | E` and `Result@(T, E)`) and every position: a signature, a perk contract, a lambda,
  a function type, a `let`, a field, a payload, a parameter and a generic argument. A type
  parameter in the `E` position is judged at each instance, with a note at the template.
  Any other type is `CE2084`, and its message says what the type is; for a plain enum the
  help says to declare it with `error`. `CE2086` (a `Maybe` or a `Result` as the `E`) is
  retired, and `CE2084` covers both. **Breaking:** an enum used as an error type is
  declared with `error`.
- **`??` takes a `Result@(T, E)` and nothing else.** It reads the type, not the names of
  its variants, so a user enum with `Ok`/`Err` variants is refused too. On a `Maybe`, `??`
  is `CE2507`, and the help names `or_err`. **Breaking:** `m??` becomes
  `m.or_err(nom e)??`, with an error value that the program writes.
- **`??` with two error types** is `CE2511` only when no conversion is declared, and the
  help names the declaration to write. `CE2014` for `e as T` between two error types has
  the same help.
- **The stdlib converts with declared conversions.** `FileError.to_io()` and
  `NetError.to_io()` are removed. `<io/error>` declares `FileError as IoError` and
  `NetError as IoError`, and the stdlib calls them with `??`. A program calls them the same
  way: a body that answers `IoError` can `??` a call that answers `FileError` or
  `NetError`. `<io/error>` imports `<net/error>` now, and `<net/error>` no longer imports
  `<io/error>`, so a program that uses `<io/fs>` also loads the `<net/error>` unit.
- **The `.slib` format.** The templates schema is version 9: the `is_error` field and the
  `conversions` key. A binary or hybrid library built before is refused (`CE3512`) and must
  be rebuilt. A source library carries the keyword as text.
- The editor grammars (VS Code, JetBrains) and the Pygments lexer know the `error` keyword.

### Fixed

- `??` on a `Maybe` that holds `None` returned an `Err` built from an undefined value, so
  the caller read an error that the program never made, and the answer changed with
  `--opt` (#1168). `??` now refuses a `Maybe`, and `or_err` writes the error value.
- A `nom self` method called on a function-call temporary that owns heap memory (a struct,
  an enum or a `Result`, generic or not) freed the value two times (#1169).
- An identity cast `x as T` on a value of type `T` that owns heap memory (a string, a
  struct, an error type) gave the value two owners, and both freed it. `as` now consumes
  its operand by position, so a later use of `x` is the use-after-move error.
- `??` on a borrowed `Result` (a parameter, a binding, a field read) whose error type owns
  heap memory freed the error two times on the `Err` path. It is now CE2411, the consuming
  use of a borrow, with the help `r.clone()??`; a plain error type stays legal (#1171).
- `.realise(default)` on a temporary `Result` (a call result) that holds an `Err` whose
  error type owns heap memory did not free the error (#1172).
- A `nom` marker on an argument of a built-in method (`m.realise(nom 3)`, `xs.get(nom i)`)
  was not checked. Every built-in method family now has a table of parameter modes, and a
  `nom` on a parameter that borrows is CE2427, as for a user method (#1173).
- A `??` binder of a `foreach` (`foreach(n?? in it)`) in a bare body gave CE0131 two
  times for one `??`. The node walk visited the hidden `let` through the loop body and
  through the loop's alias of it (#1174).
- The borrow pass did not walk the initializer of a `let ptr`, so a consuming use there
  (`let ptr p = libc.strdup(s as string)`) had no ownership decision: a double free on
  0.14.0, and an internal error (CE0129) after the cast fix. The initializer is now walked
  like every other one; the `ptr` value stays outside the aliasing analysis (#1175).

## [0.14.0] - 2026-10-03

Sushi has tuples now. `(i32, string)` is an anonymous product type in every type position,
with a destructuring `let`, `foreach` and rebind, and tuple patterns in a `match`. An array
element can be an array at any depth. `Eq`, `Ord` and `Display` are predefined perks: every
struct and enum compares, orders and prints, and an implementation replaces the derived
form. A perk can be implemented once for every array
(`extend T[] with P:`), and `assert` stops a program on a false condition.

The FFI reads and writes C memory: a nullable C pointer is a `Maybe`, a `ptr` loads and
stores at an offset, `errno()` and `<sys/platform>` give the C values, and a `u8[]` crosses
as its data pointer.

The error channel is now opt-in. A callable has a channel only when it writes `| E`, and
`main` returns its exit code. This is a breaking change: a function that relied on the
implicit `Result@(T, StdError)` must write `| StdError`, and every `??` or `.realise` on a
bare call goes. `TcpListener.accept()` answers a tuple, `MsgValue.Map` holds pairs, and
several stdlib functions that could never fail are bare now. The `.slib` format changed: a
`.slib` built by 0.13 needs a rebuild.

Many generic-inference faults are fixed: a generic call that the early passes missed, a
generic constructor, a call behind a unit alias, and a call inside a generic body.

### Added

- **A perk on every array: `extend T[] with P:`.** One implementation covers every dynamic
  array, and `T` is the element type (an `i32[][]` receiver has `T = i32[]`). The compiler
  makes the copy for an array type when the program uses that type with the perk, and it
  checks the body for each element type. The predefined perks are legal: `Display` gives
  `println(xs)` its string form, and `Eq`, `Ord` and `Hashable` are read by a direct call
  and by an array that a struct holds. A library of each kind ships an array template, and
  `--lib-info` prints it as `extend T[] with P`. `extend T[][] with P` is `CE2101`, as for
  an extension (#699).
- **`assert(cond)` and `assert(cond, message)`** stop the program with `RE2026` and exit
  code 1 when the condition is false. The output names the file, the line and the column
  of the `assert`, then the message. The message is any `string`, and the program builds
  it only on failure. An assert is always on, and `assert(false)` does not end the path.
  `assert` is a reserved word now. A message that is not a `string` is `CE2116`.
- **Tuples.** `(i32, string)` is an anonymous product type, in every type position: a
  parameter, a return (with a `| E` channel too), a field, a payload, a type argument
  (`List@((string, i32))`, `HashMap@((i32, i32), string)`), an array element, a function
  type and a lambda parameter. `(42, "Arthur")` is the literal, and `t.0`, `t.0.1` read an
  element; `t.0 := v` writes one and `nom t.0` takes one. A `let` destructures:
  `let (i32 q, i32 r) = divmod(7, 2)`, `let (q, _) = ...`, `let ((a, b), c) = ...`. Each
  binder owns its element from an owned value and borrows it from a borrow. A tuple
  compares element by element (the orders are lexicographic), hashes, prints as
  `(1, "a")`, clones, is a `HashMap` key, infers through a generic (`swap@(T, U)`) and
  crosses a `.slib` of each kind. There is no tuple constant and no tuple `var`, by design.
  A named element is `CE6105`, a bad element index `CE6106`, a mode on an element `CE6107`,
  a destructure count `CE2120` and a destructure of a value that is not a tuple `CE2117`.
  A `foreach` destructures each item (`foreach((k, v) in pairs.iter()):`) by the rule of a
  `let` destructure. A destructuring rebind (`(a, b) := f()`) assigns each element to a
  place that `:=` takes (a name, a field, an element); the whole right side is evaluated
  first, so `(a, b) := (b, a)` is a swap, and an owning swap frees nothing. The same place
  twice in the target is `CE6109`. A `match` takes a tuple pattern
  (`(Color.Red, n) ->`), at the top of an arm, in an enum payload (`Maybe.Some((a, b))`)
  and in another tuple pattern, with the three binding modes; an integer literal is legal
  in every pattern position (`Maybe.Some(0) ->`, `(0, _) ->`). `match (a, b):` builds no
  tuple: each element is read once and matched in place, and `match nom (a, b):` hands
  each element to the match. One exhaustiveness checker now reads every match, nested
  patterns included: a nested match that does not cover a value is now the compile error
  `CE2040`, not the run-time trap `RE2023`, and the message names the missing pattern
  (`Maybe.Some(Color.Green)`). An arm that the arms above it cover is the new error
  `CE2118`. A literal pattern over a value that is not an integer is `CE2119`. `CE2110`
  covers a tuple type as an extension or perk-implementation target. See
  `docs/design/tuples.md`.
- **An array of function values is `(fn(i32) -> i32)[]`**, and `(fn(i32) -> i32)[3]` for a
  fixed one. Parentheses around a function type are legal in every type position;
  `fn(i32) -> i32[]` is still a function that returns `i32[]`, and a message prints the
  parentheses.
- **`extend T with ns.Perk`** names a perk behind an alias in an implementation.
- **A nullable C pointer is a `Maybe` at the FFI boundary.** `Maybe@(string)` and
  `Maybe@(ptr)` in an extern parameter or return mean "may be NULL": a NULL return answers
  `Maybe.None`, and a `Maybe.None` argument crosses as NULL. A plain `string` or `ptr`
  return asserts non-null, and a NULL there stops the program with `RE2025` at the call.
  It was a crash in `strlen` or in the next C call before.
- **A `ptr` reads and writes foreign memory.** `p.load_i64(off)`, `p.store_i32(off, v)`
  and the other widths, `p.load_ptr(off)` (a `Maybe@(ptr)`), `p.store_ptr(off, q)`,
  `p.offset(n)` and `p.to_string(off)`, at a byte offset. Every other method stays
  `CE5011`.
- **`errno()`** answers the calling thread's `errno` in a unit that declares an
  `unsafe external` block. Elsewhere it is `CE5014`.
- **A `u8[]` extern parameter crosses as its data pointer**, bare, `peek` or `poke`, so
  `read`, `write`, `recv` and `send` take a Sushi byte array.
- **`<sys/platform>`** holds the platform constants for Sushi source: the `open` flags,
  the `stat`, `dirent`, `timeval` and `addrinfo` layouts, the clock ids, the socket
  options, the errno numbers and the `stat` link names. The compiler selects one file per
  host (macOS arm64, Linux x86_64); another host is `CE3021`. The link name
  of an extern may be a string constant (`= STAT_SYMBOL`); another type is `CE5015`.
- **`var T name = "symbol"` in an `unsafe external` block** declares a read-only C global
  (`libc.environ`). A write is `CE5016`.
- **`s[i]` reads a string's byte in place**, bounds-checked like `arr[i]`, and
  **`string.from_bytes(nom b)`** makes a string that takes the array's buffer with no
  copy. A write through `s[i]` is `CE2113`.
- **`Eq`, `Ord` and `Display` are predefined perks.** They sit beside `Drop` and
  `Hashable`: `fn eq(Self other) bool`, `fn compare(Self other) i32` and
  `fn to_str() string`. They need no import, and a declaration of one of the names is
  `CE4001`. A user perk still has no `Self`: an implementation writes its own type where
  the contract says `Self` (`extend Point with Eq: fn eq(Point other) bool:`; a generic
  target writes `Box@(T)`). A mismatch is `CE4004`, and its help prints the contract with
  the target filled in. `@(T: Eq)`, `@(T: Ord)` and `@(T: Display)` are constraints; `bool`
  satisfies `Eq` and `Display`, and not `Ord`.
- **`==`, `!=`, `<`, `<=`, `>` and `>=` work on a struct and an enum.** The compiler
  derives the equality and the order from what the type holds. A struct compares its
  fields in declaration order. An enum compares the variant in declaration order, then
  the payload. `Maybe` and `Result` take `==` and `<`, so `Maybe.Some(1) < Maybe.None`.
  An array, a `List@(T)` and an `Own@(T)` compare when a type holds them. A float that a
  type holds uses a total rule (`-0.0 == 0.0`, every NaN equals every NaN, a NaN orders
  last), so `compare` is zero exactly when `==` is true. A type that holds a function
  value, a `ptr` or a `HashMap@(K, V)` has none, and a note names the field. An
  `extend T with Eq` or `Ord` implementation overrides the rule in every position.
- **A struct and an enum print.** An interpolation hole, `print` and `println` take them
  through a derived `Display`: `Point(x: 1, y: 2)`, `Box(value: 1)`, `Shape.Circle(5)`,
  `Colour.Red`. A string that a type holds is quoted. An array and a `List@(T)` print as
  `[1, 2, 3]`. `extend T with Display` overrides the text.
- **`a.eq(b)`, `a.compare(b)` and `x.to_str()`** exist on every struct and enum, and `eq`
  and `compare` on every primitive, `bool` included. A wrong argument type is `CE2006`.
- **`CE2115`: `print` and `println` refuse a value with no string form.** That is a
  top-level `Maybe`, a top-level array, and a type that holds a function value, a `ptr` or
  a `HashMap@(K, V)`.
- **`CE4015`: two perks cannot give one type the same method name.** The error has a note
  at the first perk. A derived method is not a home, so a type can derive `compare` from
  `Ord` and still implement a user perk that provides `compare`.
- **A `List@(T)` is a `HashMap` key**, and so is a type with an `Eq` override and a
  `Hashable` override, even when it holds a function value. `0.0` and `-0.0` are one key,
  and a NaN key can be found again.
- **An array element can be an array, at any depth.** The suffixes read from left to
  right: a suffix applies to the type on its left. `i32[3][]` is a dynamic array of
  `i32[3]`, `i32[][3]` is a fixed array of 3 `i32[]`, and `i32[2][3]` is a fixed array of 3
  `i32[2]`. An index removes the last suffix. That is the reverse of C. A nested array
  works as a `let`, a parameter, a return, a field, a payload, a container element, a
  generic argument, a `var` and a library signature. A fixed array of fixed arrays is a
  constant (`const i32[2][3]`) and a `HashMap` key (`i32[2][2]`). A nested array is not an
  array extension target (`extend T[][]` is `CE2101`); `extend T[]` covers the nested
  receiver.
- **`T[].insert(i, v)` and `T[].remove(i)`.** They have the `List@(T)` contract: `insert`
  answers `Result@(~, StdError)`, and `remove` answers `Maybe@(T)`. An index out of range
  is `Err` or `Maybe.None`, and a refused insert destroys its element. `insert` at the
  length appends. A fixed array has neither method (`CE2023`).
- **Stdlib functions that answer a tuple.** `<math>` `divmod(a, b)` answers
  `(a / b, a % b) | MathError` for every integer type: a zero divisor is
  `MathError.DivisionByZero`, and a signed `MIN / -1` is `MathError.Overflow`.
  `<collections/strings>` `s.split_once(sep)` and `s.rsplit_once(sep)` split at the first or
  the last occurrence and answer `Maybe@((string, string))`. `<collections/iter>` adds
  `enumerate`, `zip` and `partition` (free functions, and methods on `List@(T)` and `T[]`)
  and the free function `unzip`. A `HashMap` adds `.pairs()`, an `Iterator@((K, V))` beside
  `.entries()`. `<io/path>` adds `split(p)`, which is `(dirname(p), basename(p))`, and
  `split_extension(p)`. `<net/tcp>` adds `s.peer() (IpAddr, i32) | NetError`, one
  `getpeername` call. `<io/buf>` adds `r.into_parts()`, which answers the handle and the
  buffered bytes that were not read. `<encoding/msgpack>` adds `decode_prefix(buf)` and
  `<compression/zlib>` adds `inflate_raw_prefix(src)`: each one reads one value or stream
  from the start of a buffer and answers the count of bytes it used.

### Changed

- **Breaking: the error channel is opt-in for every callable.** A function, a lambda and a function
  type have a channel only when they write `| E` (or return `Result@(T, E)`); there is no
  implicit `Result@(T, StdError)` any more. `fn f() u32:` is bare: its body writes
  `return x` and a call yields `u32`, so a `??` or `.realise` on the call goes. A function
  that can fail writes `| StdError` or its own enum. In a bare body `??` is CE0131 and
  `return Result.Ok/Err` is CE2091. `main` is bare and returns the exit code
  (`return 0`); `| E` on it is CE0106, and CW2511 is retired. A lambda takes its channel
  from its annotation or its expected type. A bare function is the exception, for a total
  function; see `docs/design/error-channel.md`.
- **Breaking: the `.slib` format changed.** Every function, helper and method record states
  `has_channel`; the templates schema is 8 and the container version is 5. Rebuild every
  library: an older one is refused (CE3512, CE3509).
- **A top-level array prints.** A `T[]`, a `T[N]` and a `List@(T)` go into an
  interpolation hole and into `print` / `println`, in the form that a struct which holds
  them prints: `[1, 2, 3]`, `[]` when empty, a string element in quotes (`["a, b", "c"]`),
  a nested array as `[[1], [2, 3]]`. A top-level `Own@(T)` prints its payload. A `u8[]`
  prints as numbers; `.to_string()` gives the text. An element with no string form is
  still `CE2035` in a hole and `CE2115` in `println`, and the note names the element type.
  A `HashMap` is still refused, because its iteration order is not specified, and a note
  now gives this reason. `==`, `<`, `.to_str()` and a `Display` constraint on a top-level
  array do not change.
- **Seven array diagnostics are correct.** `CE2023` says "receiver" when the receiver is
  at fault (`push` on a fixed array). `CE2422` says "function" for a parameter of a free
  function. `CE0108` names the expression as the source writes it ("a `from(...)` call is
  not a compile-time constant"). A use after `destroy()` is one error, `CE2406`; `CE2024`
  is retired. `CE2060` names a wrong fixed array size ("the parameter is 'T[3]', the
  argument is 'i32[4]'"). A value of the wrong type in an index, a repeat count or a range
  bound is the new error `CE2121`, which names the position ("an array index is i32, got
  i64"); before, it was `CE2002`, "cannot assign". A method argument stays `CE2006`. A
  named-constant index on a fixed array (`a[K]`, `a.get(K)`) is checked at compile time as
  a literal index is: `CE2012` past the end, `CE2056` when negative. Before, it compiled
  and stopped with `RE2020` at run time.
- **Breaking: `TcpListener.accept()` answers `(TcpStream, IpAddr) | NetError`.** The
  address of the peer comes from the `accept(2)` call itself, so no second call is
  necessary. Write `let (TcpStream s, _) = l.accept()??` where the address is not needed.
  The primitive `sock_tcp_accept` answers `(i32, i32, u64, u64) | NetError`.
- **Breaking: `MsgValue.Map` holds `(MsgValue, MsgValue)[]`,** one array of `(key, value)`
  pairs in wire order, in place of two parallel arrays. A match arm is
  `MsgValue.Map(pairs) ->`, and the value at a `map_index` position is `pairs[i].1`. The
  wire format does not change.
- **`EXPECT_ERROR_CODES_EXACT` counts each code**, so a fixture can assert that a fault
  is reported once. A library build directive accepts exit 0 only; a library that builds
  with a warning is `BUILD_LIB_WARNS: x.sushi [kind] -> CW3003`.
- **A peer address is an `IpAddr`.** `TcpStream.peer_ip()` answers `IpAddr | NetError`,
  and `Datagram.peer()` reads the sender as an `IpAddr`. `<net/tcp>` and `<net/udp>`
  re-export `<net/ip>`, so `use <net/tcp>` alone names `IpAddr`. Print one with `.text()`.
- **A constant and a `HashMap` key refuse a dynamic array at any depth.** A constant is
  `CE2015` and a key is `CE2058` for `i32[]`, `i32[2][]` and `i32[][2]`. A
  `const i32[][2]` was `CE0108`, which named an AST class (`DynamicArrayFrom`), and a key
  `i32[][2]` was `CE2055`.
- **`CE2514` and `CE2035` carry a note.** When a type holds something with no equality, no
  order or no string form, a note names the field: `no derived Eq: field 'f' -> a function
  value`. `CE2055` reads the `Eq` contract, and `contains` and `index_of` read it too
  (`CE2100`).
- **The hash of a NaN is one value.** `f64.hash()` and `f32.hash()` hash every NaN alike.
  The hash of a NaN changed.
- **A binary `.slib` ships its implementations of `Hashable`, `Eq`, `Ord` and `Display`.**
  A consumer's derived methods read them.
- **`println` of a value with no string form is `CE2115`.** It was the internal error
  `CE0017`.
- **An index on a value that is not an array or a string is `CE2114`.** It was `CE2002`,
  whose text described an assignment the program did not write.
- **The `ptr` guarantee note of `CW5001`** no longer says that a returned `ptr` may be
  null.
- **The combinators of `<collections/iter>` are bare,** and so are `adler32`, `join`,
  `basename`, `dirname`, `extension`, `normalize` and the msgpack `map_index`,
  `map_get`, `map_get_str`, `map_get_bool` and `show`: drop the `??` or `.realise` after
  each call.
- **`now()` and `monotonic_ns()` of `<time>` are bare and answer `i64`.** Neither
  could fail: drop the `.realise(0)` after each call, and a `match` over the call becomes a
  plain binding.
- **A one-argument `Result@(T)` is CE2062.** A Result names its error type.
- **`<toolchain/slib>` has one reader stack and one error enum.** `SlibFault` is gone:
  `SlibError` now has its variants, and every reader answers it. `SlibError.Truncated`
  names the section and the byte counts, and `read_metadata` and `sizes` now refuse a file
  larger than 1 GiB (`TooLarge`), as `read_library` did. A match on `SlibError.Truncated()`
  becomes `SlibError.Truncated(_, _, _)`.
- **`BufReader.new` and `BufWriter.new` have no error channel.** Neither could fail, so
  every call wrote `??`. Each now answers the buffered type: drop the `??`, and a `match`
  over the call becomes a plain binding.
- **The four well-known IP addresses are constants.** `v4_loopback()`, `v4_any()`,
  `v6_loopback()` and `v6_any()` are now `V4_LOOPBACK`, `V4_ANY`, `V6_LOOPBACK` and
  `V6_ANY`, with no `??`.
- **`Url.port_or_default()` answers `Maybe@(i32)`.** An unknown scheme with no written
  port answered `-1`; it now answers `Maybe.None()`.
- **`close_socket` moved to `<net/handle>`.** `<net/tcp>` and `<net/udp>` re-export it, so
  a program that imports either one reaches it as before; `<net/error>` no longer has it.
- **Every public error enum of the Sushi-source stdlib has `text()`.** `ZError`,
  `MpError` and `SlibError` now give one stable line through `e.text()`, as `UrlError`
  did. `zlib_error_text(e)` is gone: write `e.text()`, with no `??`.
- **`File.readln()` takes `poke self`,** as `readch()`, `writeln()` and `tell()` do: all
  four move the file position. A read-only `File` (a plain parameter, a `peek` binding, a
  bare-`self` extension) cannot call it any more (CE2421 / CE2422); declare the receiver
  `poke`.
- **`s := s.concat(x)` appends in place.** A loop of appends took quadratic time, because
  each step copied the whole string. The rebind now grows the buffer of an owned string
  with `realloc` and copies `x` to its end. A literal or a borrowed copy is copied as
  before. The target is a local, a unit variable or a `poke` reference.
- **Two extern declarations of one C symbol must agree.** Each parameter, the return and
  `var_arg` must have the same C type, or the second declaration is `CE5001`, with a note
  at the first. A user declaration no longer changes the compiler's own calls: `println`
  used a user's `write` before. Only `malloc`, `free` and `exit` stay reserved.
- **`CE5013` compares an extern's link name with the symbol each declaration emits**
  (`<unit>$<name>`, `main`, a library's link symbol), not with its Sushi name.

### Fixed

- **A compiled library's templates are reachable behind a unit alias.** With
  `use <lib/x> as b`, a binary or hybrid library now gives its public generic functions,
  generic structs, generic enums and perks behind `b.`. A call `b.lsid(nom 6)` was
  `CE2008`, and a library with only generic functions gave the warning `CW3004` (an empty
  namespace). A source library worked before.
- **`--lib-info` prints a type pack with its `...`.** The report printed
  `fn lcount@(Ts: Display)(Ts args) i32` for `fn lcount@(...Ts: Display)(...Ts args) i32`.
  A parameter record in the manifest now has the field `is_pack`.
- **A range outside its two positions is `CE2122`.** A range is a `foreach` iterable or
  an element of an array literal (`from([0..n])`), and nothing more. As a function, method
  or constructor argument, a `return` value, a `let` initializer, an operand or a method
  receiver, it is `CE2122` at the range, and the position adds no second error. A range
  given to a generic function was the internal error `CE0000`. With a constraint on the
  type parameter it was `CE4006` for `Iterator@(i32)`, and `(0..3).len()` was `CE2008`.
- **A type pack names a type only in its own `...Ts args` parameter.** A parameter `Ts x`,
  a return type, a `let` type, `Ts[]` and `List@(Ts)` are `CE0147` where the function is
  written. A parameter `Ts x` was read as a second pack, so the function took the wrong
  count of arguments. A `let Ts y` was the internal error `CE0000` at the first call.
- **A template and a concrete target that cover one type are an error.**
  `extend Box@(T) with P` beside `extend Box@(i32) with P` compiled, and the concrete
  implementation won; it is `CE4002` now. `extend T[] f()` beside `extend i32[] f()`
  compiled the same way; it is `CE0101` now, as for `extend Box@(T) f()` beside
  `extend Box@(i32) f()`. Each is refused in either order, with a note at the first
  declaration. Two templates of two perks that give one method name are `CE4015`; one such
  pair stopped the build with an internal error.
- **`Drop` on a type that no unit declares is `CE4016`.** `extend i32[] with Drop:` and
  `extend i32 with Drop:` compiled, and `drop()` never ran. A primitive, a `string`, an
  array, an array template, `List`, `HashMap`, `Own`, `Maybe`, `Result` and a predefined
  error enum are refused.
- **A direct `xs.hash()` on an array reads a `Hashable` implementation.** A struct field and
  a `HashMap` probe read it, and the direct call answered the built-in hash.
- **A generic call that the early passes missed no longer fails with CE2061.** The
  `typecheck` pass requests a missing function instance late, and the instance goes through
  every pass that an early one goes through. The early walks also bind a `foreach` binder
  and a `match` payload, resolve a nested name in a local's type, and the `monomorphize`
  statement walk is total. A generic call on a `foreach` binder, on a field or a method
  result of a generic-instance value (`k(b.v)`, `k(l.len())`, `k(Box.of(5))`), and inside
  `println`, `print`, a rebind or an inline `match` arm of a generic body now compiles.
- **A capturing lambda given `nom` to a generic pass-through is no longer freed two times.**
  A solved type argument carries no lambda captures, so the instance moves the closure at
  `return`.
- **A generic struct constructor solves its type arguments from its arguments**, as a
  generic function call does: `Feed(from([1, 2]), 7)` is a `Feed@(i32)` with no declared
  type. Arguments that give one type parameter two types are the new `CE2065`; nothing
  that gives a type parameter is `CE2112`. Before, this was `CE2008` "undefined function".
  A generic struct constructor behind a unit alias (`sh.Box(1)`) works as the flat one does,
  and a generic enum variant built from its payload (`one(Slot.Full(5))`) solves a generic
  call.
- **The result of an aliased generic call and of a type-pack call solves an outer generic
  call** (`k(bx.sid(nom 5))`, `k(pk(1, 2))`). Before, both were `CE2060`.
- **A generic static as a generic argument in a generic body** (`k(Box.of(x))`) is no longer
  the internal error `CE0000` (a duplicate symbol), and a `let T` in the body of an
  extension on a generic target no longer makes a generic call `CE2001` at the callee.
- **A `T[]` array template inside a generic call argument** is checked with its resolved
  element type, not the written one.
- **A generic instance that only a generic body reaches gets all its methods.** When
  only a generic function instance named a generic type instance (the return type
  `Feed@(T)` of `feed_of@(T)`, called from `count@(T)` with `T = string`), an extension
  method of that instance was `CE2001` (unknown type) on its signature and `CE2112` in its
  body. The `Result`, `Maybe` and `List` types in such a signature are now interned as for
  an instance that `main` writes, also for a method that no call names.
- **A constructor behind a unit alias solves a generic call.** `one(sh.Pt(0))` was
  `CE2060` and `cnt(ms, sh.Mark.Off())` was `CE2061`, while the flat form `one(Pt(0))`
  compiled. A struct constructor and an enum variant behind an alias now have, in every
  pass, the type that the flat form has.
- **A built-in method on a field of a temporary works.** `w().l.len()`,
  `two().0.iter()` and `nums.partition(f).0.iter()` were the internal error CE0000. The
  compiler now keeps the temporary in a slot that it owns, gives the address of the field
  to the method, and frees the temporary one time. A mutating method on such a field
  (`w().l.push(1)`) is still `CE2429`.
- **A `foreach` over a named `next()` iterable moves it.** A `foreach` over a local or a
  `nom` parameter whose type has `next()` and owns a resource freed the value two times:
  the loop and the scope exit both destroyed it. Now the loop takes the value, and a
  mention of the local after the loop is `CE2405`. A borrowed iterable that owns a
  resource (a parameter, a `peek` or `poke` parameter, a field) is `CE2411`; walk a
  `.clone()` of it. A `peek` or `poke` parameter as the iterable is no longer the internal
  error CE0017; when its type owns nothing, the loop walks a copy.
- **The source of a bulk array copy is checked.** A `??` in the source of `extend` or
  `extend_range` (`two.extend(give()??)`) was the internal error CE0124 on a correct
  program, and an error inside the source (an undefined function) was the internal error
  CE0000 and not its own code.
- **A generic `T[]` extension answers a concrete type at the call.** A `foreach` over
  `arr.f().iter()`, with `f` a generic `extend T[] f() List@(T)`, was the internal error
  CE0015, and so was a destructure of a tuple that such a method answers. The `T[]` forms
  of `enumerate`, `zip` and `partition` in `<collections/iter>` now work inline. When the
  `typecheck` pass finds no type for a `foreach` iterable and no error was reported, it
  now reports the internal error CE0146 at the iterable, never a silent skip.
- **A method call on an iterator is checked.** An `Iterator@(T)` and a range have no
  methods. `a.iter().len()`, `(0..3).len()` and `a.iter().next()` were internal errors
  (CE0042, CE0000) with no location. Each is now `CE2008` at the call, with a help that
  names `foreach`.
- **A generic call solves its type parameters from a written struct or enum type at any
  depth.** A declared `P[]`, `P[][]` or `List@(P)` local and a second argument now bind one
  type parameter (`cnt(ps, P(0))`); before, the call was `CE2061`. A method-level type
  parameter (`xs.map(f)`) is now solved when `f` is an annotated lambda or a named
  function that takes a struct or an enum, also inside an array or a generic argument
  (`|P p|`, `|P[2] a|`, `|Box@(P) b|`); before, the call was `CE2063`. The help of
  `CE2063` names the lambda annotation only when a lambda has a parameter with no type.
- **A `??` binder on a `foreach` compiles in a generic body** (`foreach(x?? in it)`), in a
  generic function, an extension on a generic target, a lambda in a generic body and an
  `expand` body. Before, it was `CE2007`: the copy of the template split the binder's
  `let` from the statement in the copied body.
- **A call behind a unit alias has its parameter modes.** A generic, a stdlib function
  and a native variadic called as `l.gen(nom n)`, `m.sqrt(x)` or `v.coll(1, 2, 3)` were
  an internal error (CE0129) or skipped the mode check. A call with no mode stamp is now
  an internal error (CE0143), never a silent skip.
- **A lambda inside a lambda captures a local of the function**, at any depth. It was an
  internal error. Moving an owning capture out of the outer environment is CE2411, as
  any field read of the environment is.
- **Borrows of two different captured variables in a lambda do not conflict.** A borrow
  of a captured variable is a borrow of that variable, and a message names it as
  written, not as `#closure_env.s`.
- **A perk is in scope only where the unit imports it**, as every other name is. An
  out-of-scope perk is `CE4003` in an implementation, a constraint and a pack constraint,
  once, with the import in the help.
- **Each unit of a compiled library sees only its own imports.** A `dependencies` record
  names the units that write the `use`.
- **One fault, one diagnostic.** An unknown type inside a generic type is one `CE2001`; a
  use of a name that `CE1005` refused gives nothing more; a consume of a captured
  variable is `CE2411` alone; a generic function value that solves no callee is `CE2093`
  alone; a type-pack name used as a value is the new `CE0144`, which names `expand`.
- **Clearer messages.** `CE2093` says why a generic function value is refused and what
  to state; `CE2099` names the type of a size constant that is not an integer; `CE2100`
  says that an array has no top-level `==` and names the struct-row escape; the `CE6001`
  help follows the context (`while`, `elif`, a type parameter on a perk method); an import
  help writes a stdlib module as `use <io/fs>`.
- **A library's dependencies load transitively; their names do not.** A library records
  every `use <lib/...>` it writes, plain or public, with the version it was built
  against, and the consumer's build loads the whole graph. A plain `use` gives the
  consumer no name of B; a `public use` re-exports B. A source library's plain `use` no
  longer needs the consumer to import B as well. One library reached by two paths is one
  library, and two versions of one library in a build are `CE3519`. A compiled library's
  stdlib dependencies load with it, so a public struct that holds a `File` no longer
  stops the consumer with an internal error.
- **A compiled library's names are per unit.** A binary or hybrid library's functions,
  constants, `var`s and types reach only the units that import it, as a source
  library's do. A copy of a library template resolves its body in the scope of the
  library unit that declares it, so it can call the library's private functions and a
  plain-use dependency from any consumer unit.
- **A renamed `.slib` re-exports.** A source library built to a file whose name is not
  its unit's name gave its importers no `public use` names.
- **Two compiled libraries that define one extension method are `CE0101`**, as two
  source libraries are. The build mode chose the body before.
- **A binary or hybrid library ships its `Drop` implementations.** The consumer calls
  the library's `drop()` and applies the move rule to the type; a consumer `Drop` on a
  library type is `CE4012`.
- **Two compiled libraries link in an incremental build with more than one unit.** The
  inline runtime functions of a library are `linkonce_odr`, as in a consumer unit.
- **`CW3002` is given for every library kind**, when a consumer function shadows a public
  function of a binary or hybrid library.
- **`CE5013` refuses only the symbol a library unit keeps**, and it sees the symbol of a
  monomorphized instance.
- **`.free()` on a dynamic array gives back its buffer and allocates nothing.** It left
  an 8-slot buffer (`capacity()` was 8), which leaked on a unit-level `var`. It now
  leaves the empty array, as `new()` does, and a later `push` grows from it.
- **A library's `public use <lib/b>` re-exports B.** The consumer's build loads B from
  `SUSHI_LIB_PATH` as if it wrote `use <lib/b>`, for every library kind. A source
  library's own body could not find B's names before. A plain `use` in a library stays
  local, and a missing B is `CE3502` with a note at the `public use`.
- **A binary or hybrid library exports its extension methods.** Instance methods,
  statics and templates travel in the manifest, and so do the methods of an
  implementation of a private perk; `--lib-info` lists them. They were dropped with no
  warning before. A consumer's own extension that clashes with one is `CE0101`.
- **A temporary string given to an `unsafe external` function is freed.** The marshalled
  `char*` was freed at scope exit, but the Sushi string it was copied from had no owner,
  so `libc.strlen("{n}")` leaked it.
- **`<collections/iter>` takes an owning element and an owning accumulator.** The free
  `filter` over a `List@(string)` was CE2411, and every `fold` with a `string` accumulator
  was CE2426 and CE2411. Both diagnostics pointed into the stdlib source. `filter` now
  clones each kept element, and `fold` clones `init` once.
- **`MpError.Truncated` carries one kind of offset.** A str or bin payload shorter than its
  count gave the end of the buffer, and a length prefix gave the read position. Every path
  now gives the offset of the read that could not complete.
- **A chained index reaches the inner array in place.** A write `a[i][j] := v` and a
  method `a[i].push(x)` worked on a copy of the inner array, so the change was lost. When
  the push grew the buffer, the new buffer leaked and the old one was freed twice. A
  generic field (`T[2] rows` with `T = i32[]`) reached this before nested types existed.
- **`return nom w.cells` of a `T[]` field compiles.** The function returned the address of
  the field, and the IR did not verify (an internal error).
- **A short row of a nested array literal is `CE2011` at that row.** It was `CE2013`
  against the first row, or `CE2002` plus `CE2013` when the short row was two levels down.
- **A type that holds a nested array has its derived methods.** A struct field
  `i32[2][3]` or `i32[][]` had no `.hash()` (`CE2008`) and no derived `==`, `<` or string
  form. A `HashMap@(i32[2][2], V)` key was `CE2055`.
- **A rebind of an `f64` or `f32` binding** (`s := 1.5`) and **of a fixed-size array
  binding** were the internal error `CE0022`. Both store the new value now; an owning
  element type destroys the old elements first.
- **A native variadic parameter in a perk implementation method is `CE0115`**, as in the
  perk declaration and in an extension method. It compiled, and the call crashed at run
  time.
- **A consumer function with the name of a binary library's public constant links.** The
  constant is named with the prefix of the library unit that declares it. It was the
  internal error `CE0000`.

## [0.13.0] - 2026-09-29

A program can now talk to the world around it. `File` is an ordinary type in `<io/fs>`,
`<io/contracts>` names what a handle can do (`Reader`, `Writer`, `Seek`), `<io/buf>` reads
and writes through a buffer and owns the line loop, and six `<net/...>` modules open
sockets, resolve names and parse addresses and URLs. A type that owns a descriptor says so
with the `Drop` perk, and closes on its own drop.

The language gains the parts those modules needed. A static method is called on the type
name, `var` is storage at the top of a unit, `public use` re-exports an import, `let peek`
and `let poke` bind a checked reference, a pattern binding carries a mode, and `foreach`
walks any type that has `next()`. An extension method can have an error channel, type
parameters and an array target.

And the compiler says more of what it knows. A condition is a bool and nothing else, a
statement that can never run is an error, a channel method spells its success, an index
is an `i32` in every position, and one name has one declaration in a unit. Each of these
is a rule that a program could break in silence before; a program that broke one needs a
change to compile here. A `.slib` built by 0.12 needs a rebuild.

### Language

- **One name has one declaration in a unit, whatever its kind** (#1076). Two declarations of
  one name and different kinds (`fn`, `const`, `var`, `struct`, `enum`, `perk`) had no rule:
  `const box` beside `fn box` was the internal error CE0000, `struct box` beside `fn box` gave
  the name to the struct in silence, and a perk beside a type or a function compiled. The
  second declaration in source order is **CE1005** now, with a note at the first; the first
  keeps the name, so there is no cascade. Across units a name may repeat: the unit's own
  function wins over an imported struct of the same name, flat or behind an alias.
- **CE0006 follows the source order** (#1069). An enum and a struct of one name in one unit
  always blamed the enum, and the struct kept the name. The second declaration is refused
  now, and the header names a generic kind (`already defined as generic enum`).
- **A copy of a generic-target extension method has one home unit** (#1064, #1065). The copy
  was defined in every module (`weak_odr`) and checked with no unit, so a call to a private
  function of its unit was CE0000 in a multi-unit build, and a name behind a `use ... as`
  alias in its body was CE0056 / CE0055. The copy is checked and defined in the unit of its
  template, as a perk-implementation copy is. The home unit's cache key covers every copy it
  holds: a copy, a perk copy or a generic instance over a type of a unit that its home does
  not import read a stale layout after that type changed.
- **A lambda called where it is written keeps its captures** (#1067). The scope pass walked a
  callee only when it was a plain name, so `(|i32 q| k + q)(2)` gave a false CW1001 and
  CE0055 with no location. A temporary callee is now owned and destroyed.
- **An index, a count and a range bound are `i32`** (#870). The positions did not agree:
  `arr[i]` was strict, `arr.get(i)` took any integer, a range bound took any number, and the
  backend widened a narrow value by ZERO-extension, so `from([7; -1 as i8])` had 255
  elements, `-2 as i8 .. 2` ran 252 times, and a `f64` bound was truncated. `List.get(i8)`
  was the internal error CE0000. Every range bound, repeat count and built-in index or count
  argument (`get`, `insert`, `remove`, `reserve`, `truncate`, `s`, `ss`, `extend_range`,
  `List.with_capacity`) is now an `i32` position: a bare literal takes `i32`, a typed value of
  another type is CE2002 (CE2006 for a method argument) with `as i32` in the help. The List
  index and the count arguments are also walked by the typecheck pass now, so a constant
  division by zero there is CE0112. A range bound that is not a number stays CE2072.
  `tests/array/test_array_index_types.sushi`, which pinned the old rule, is retired by ruling.
- **`a.fill(a[i])` is refused when the element owns a resource** (#867). `fill` destroys each
  slot before it stores its copy, so a value that was a slot of the receiver was freed by the
  first store and every later slot copied freed storage: the program printed garbage and
  exited 0. It is **CE2430** now, the `a.extend(a)` code, whose text reads "cannot be the
  source of a bulk write into" for both. An index reads as any slot, and a get-out
  (`a.get(0)??`) is refused too. The escape is `a.fill(a[0].clone())`; a plain element is a
  copy and stays legal. A `let` binding of the slot is not caught yet (#888).
- **An empty `from([])` with no position type is CE2111** (#868). It was the internal error
  CE0042. Every `from()` now carries its element type stamp from the typecheck pass -- the
  declared type, else the inferred one -- and the backend's two guesses from the LLVM layout
  are deleted. A missing stamp is an internal error.
- **A channel method spells its success: `return Result.Ok(value)`** (#848). An extension or
  a perk-implementation method with a `| E` channel returned its success BARE, and the
  backend wrapped it in `Result.Ok` in silence. Nothing is wrapped now: a bare `return value`
  in a channel body is **CE2030**, the free-function code, and a `~` channel body ends
  `return Result.Ok(~)`. CE2091 narrows to BARE methods, where both constructors stay
  refused. Ruling 6 of `docs/design/ufcs-combinators.md` is reversed. 133 bare returns moved,
  64 of them in the stdlib's Sushi sources.
- **A statement that can never run is an error** (#854). A statement after a `return`, after
  an `if`/`else` or a `match` whose every arm returns, or after a `break` / `continue` in the
  same block, compiled with no diagnostic. It is **CE0140** now, once per block at the first
  dead statement, with a note at the statement that ends the path. It reads the CE0107
  predicate, so the fall-off rule and the dead-code rule cannot disagree. 42 dead statements
  were in the corpus and are removed: 34 in fixtures and helpers, 2 in the stdlib's
  `toolchain/slib.sushi`, 4 in `toolchain/src/slib_info.sushi`, 2 in doc examples.
- **A take of a CONSTANT is refused, the rule a `var` already reads** (#726). A `nom`
  argument, a `let` bound straight from the name, a `return` of it, a `nom self` call and a
  `nom` pattern binding all hand a value away, and a constant has no owner to hand it from.
  The refusal is **CE2436**, the code a unit `var` already answers, and it fires on the same
  line: only a type that OWNS a resource, so `nom` of a `const i32` stays the copy it always
  was. The read-only kind used to permit the take while the writable kind refused it, which
  was the wrong way round. `.clone()` is the escape, and CE2436's help already named it.
  CE2400 is now purely the WRITE rule #713 made it: its `nom` arm and its "no owner" help
  are gone, and a `nom self` receiver on a constant answers CE2436 alone instead of two
  diagnostics for one fault. A `nom` pattern binding over a constant reads CE2432, because a
  constant is no longer treated as a FRESH value a `match` owns.
- **A perk contract's return type and parameter types are checked** (#667). `perk Source:
  fn read_one(peek self) NoSuchType` compiled clean, and so did an unknown type in a
  parameter. A contract has no BODY, so the loop that checks a function's written types
  never reached it, and the walk over the body-less kinds knew only the struct field and the
  enum payload. It is CE2001 now, the answer the same name gets on a free function or an
  extension method. `signature_types()` already yielded all three positions -- the hole was
  a position the PASS ignored, not one the walk left out.
- **Type parameters on a perk-implementation method are refused** (#704). `fn show@(U:
  Hidden)(U x) i32:` inside `extend Box with Shown:` parsed, and answered CE4004 plus a
  cascade of CE2001 and CW1001 -- or, when the signature happened to match, compiled and ran
  with a type parameter no walk reads. A contract cannot declare `@(U)`, so the
  implementation cannot either: it is **CE4010**, the code that already says a perk cannot
  have type parameters, read from the other end, with a help line that names the escape. The
  refused implementation is dropped, so the cascade is gone. The grammar still admits the
  list, which is how `static` (CE4014) and `public` (CE6103) are answered in the same
  position -- a marker admitted is a marker a diagnostic can point at.
- **A concrete extension target's arguments are validated once, for both paths** (#698). The
  extension path never checked them: `extend Box@(Cage) g()` on a generic `Cage` written
  without its arguments, and `extend Box@(Show) g()` on a PERK, both compiled and left a
  dead constraint. The perk path checked something else -- it refused
  `extend Box@(Point) with Named:` outright when `Box@(Point)` was spelled nowhere else,
  which is an unused implementation and not a fault. One predicate and one emitter answer
  both paths now: an argument that names no type is one CE2001 at the declaration, with a
  help that says which mistake it was (a generic that needs its arguments, or a perk where a
  type belongs), and an instantiation the program never names is accepted on both paths.
- **A constant takes a `peek` borrow and refuses a `poke` one** (#713). A constant is
  read-only storage, not a value with no address: it is one object in `.rodata`, so a
  pointer into it exists. `let peek T x = C` and `f(peek C)` are legal now, and they join
  the match arm `V(peek x)`, which always was. The POSITION used to decide -- three of the
  four `peek` positions refused and the fourth allowed it, while a bare pattern binding,
  which the ownership model also calls a borrow, was allowed in every one. Every `poke`
  refusal stays, because a write to `.rodata` is the hazard, and `nom` stays refused
  because a constant cannot be taken away. CE2400 is a WRITE rule now and its text says so;
  `var` is the spelling for storage that may be written. A name that reaches storage of no
  kind -- a function, a registry stdlib constant, an FFI namespace -- still refuses every
  mode, `peek` included.
- **`Hashable` is a predefined perk, satisfied by the derived hash** (#696). It ships
  beside `Drop`, public and importless, with one method `fn hash() u64`. Every type the
  compiler derives a `hash()` for satisfies a `@(T: Hashable)` constraint with no
  implementation: the twelve primitives, `string`, and every struct, enum and array whose
  parts hash -- a `List@(T)` and an `Own@(T)` hash what they hold. A type the derive pass
  refuses -- a struct holding a `HashMap`, a `ptr`, a function value -- stays CE4006, and
  `extend T with Hashable` stays the override and satisfies the constraint on its own. A
  user `perk Hashable:` is CE4001 now, the answer a user `perk Drop:` gets. The synthetic
  implementation of a perk NAMED `Hashable` for twelve primitives is gone, so
  `perk Hashy: fn hash() u64` is exactly as unsatisfied as the docs said it was not.
- **An enum cycle is CE2095, the struct rule** (#677). An enum that holds itself by value
  -- directly, through another enum, or through a fixed array -- is reported once per
  cycle by the `finite-types` pass, at the first member's declaration, with the chain
  (`A refers to B refers to A`). It was CE2052 from the `derive` pass: a file name with no
  caret, once per member, and once more for every instance a call site solved late.
  **CE2052 is retired**, and so is CE0128, the internal guard of a topological sort the
  `derive` pass no longer has. An enum whose payload is a fixed array of itself
  (`enum E: V(E[2])`) compiled silently before and is refused now. A late-solved instance
  (`Tree@(bool)` from an argument, spelled nowhere) is checked when it is interned, once.
- **A private perk in an extension's constraint reads the two existing rules, and no
  extension is "public" by default** (#692). CE4011 is the use-site rule: another unit
  names a private perk in a constraint, on a function, a struct, an enum or an extension
  alike, and hears that code alone -- a public declaration in another unit no longer
  answers CE4011 and CE3010 for one fault. CE3010 is the leak rule and belongs to the
  perk's own unit: an extension answers from its TARGET type's marker (a generic target
  from its BASE name), so an extension on a private type or on a builtin may constrain
  with a private perk at home. The collect pass drives the use-site rule once per unit off
  `signature_constraints()`, the walk the leak rule reads. Design record:
  `docs/design/visibility.md` section 5.
- **`public use X` re-exports what an import brings** (#586). The unit takes X's PUBLIC
  names as its own and hands them to its importers in the same place its own names land:
  flat behind a flat `use "U"`, behind the dot of `use "U" as u`. Only a `public use`
  re-exports -- a plain `use` stays the unit's own -- and re-exports compose along
  `public use` chains; a cycle terminates. A re-exported name is a candidate exactly as a
  flat import's is: the unit's own declaration wins, two re-exports offering different
  declarations of one name are CE3012 at the use, and one declaration reached down two
  paths is one candidate. Identity is untouched: `IoError`, `fs.IoError` and a name
  reached through a two-hop chain are one type, and a `Result` over it interns once. New
  refusals: **CE3016** a `public use` with an `as` (a re-export is of names, not of a
  namespace; the alias still binds); **CW3005** a `public use` that hands on no public
  name, the CW3004 rule. Every kind of `.slib` carries a re-export (#585): a source
  library ships the statement as text, a binary or hybrid one ships a `reexports` record
  per statement -- the target, the unit that wrote it, and which producer the target is --
  and the consumer composes the unit's namespace from it. A re-exported stdlib module
  reaches the consumer's build through that record, so a `public use <io/fs>` in a
  compiled library gives its consumer `open()`, `File` and `FileMode` with no import of
  its own, exactly as a source library does. Protocol 2.3. Design record:
  `docs/design/unit-namespaces.md` section 8.1 (Ruling 7).
- **A static method: a name behind the TYPE's dot.** `extend Vec static at(i32 x, i32 y)
  Vec:` declares a method with NO receiver, called on the type name -- `Vec.at(3, 4)` --
  which is how a user type carries its own constructor (#542). A name behind a type's dot
  is a MEMBER of that type: a variant, or a static method, never both; a local of the same
  name still wins first. Everything but the receiver is an ordinary extension method: the
  four parameter modes, the owning return, the `| E` channel, and no visibility marker,
  because a static is as visible as its target type. `new` is a legal static name and is
  still not a legal free-function name. A struct, an enum, a primitive (`extend f64 static
  of_int(i32 v) f64:`), a built-in generic and a generic target are all legal -- on a
  generic target the type arguments are solved from the ARGUMENTS first, for every type
  parameter a parameter names, and from the declared type at the call site for the rest
  (#573; the stamp alone was the rule from #542, and it left a `| E` static unwritable
  because a Result-valued call is never stamped) -- and the call folds through an alias
  (`geo.Vec.origin()`) with nothing added. `List.new`, `List.with_capacity`,
  `HashMap.new`, `Own.alloc` and `f64/f32.from_bits` are static methods under the same
  rule, named in one table. `static` is now a reserved word, so `v.static()` and a method
  named `static` are no longer writable. New refusals: **CE0134** a static naming a
  receiver, in the signature or in the body (one fault, two positions); **CE2102** a type
  whose dot holds no such member, which replaced a CE1001 "use of undeclared identifier"
  for a struct that IS declared -- the fault was the position, not the name; **CE2103** a
  static spelling a VARIANT of the enum it extends, relational, because the variant would
  always win; **CE2104** a static on an ARRAY target, which no expression could ever call;
  **CE2060** a generic static with a type parameter that no argument names and that the
  position declares no type for -- the text names both sources -- which used to reach
  the backend as an ICE;
  **CE4014** a static inside a perk implementation, because a perk has no `Self`. A static
  beside an instance method of one name on one type stays CE0101, and CE2045 grew a help
  line naming both members an enum's dot can hold. A SOURCE `.slib` exports a static; a
  BINARY one exports no extension method at all, as before.
- **A constant may construct an enum variant.** `const Sign DEFAULT = Sign.Plus`,
  `Shape.Circle(5)` and `Maybe.None` against a declared `Maybe@(T)` are constants now,
  in `.rodata` like a struct constant: a payload-free variant is its tag over a zero
  payload, and a payload-carrying one is the tag plus its constant payloads -- a string,
  a struct or another enum included -- written at the offsets a run-time construction
  uses (#551). A generic struct or enum is built against the DECLARED type, so
  `const Pair@(i32, bool) P = Pair(3, true)` is a constant too, and so is a
  `Result@(T, E)`, which is an interned enum like `Maybe@(T)`. A unit variable takes
  the same initializer, which makes `var Maybe@(HashMap@(K, V)) cache = Maybe.None` the
  cache-filled-on-first-use shape the `var` ruling named. A variant the enum does not
  declare, a payload count that does not fit and a payload of the wrong type read the
  body's codes (CE2045, CE2050, CE2049); a function call in a payload stays CE0108.
- **A reference-typed `let` is a checked borrow binding.** `let poke Holder h = o.get()`
  binds a POINTER into the Own's payload, so `h.items.push(9)` and `h.n := 42` reach the
  heap cell with no copy -- the zero-copy mutation path a bare `Own@(T)` local had none
  of (#409). `let peek T x = <place>` is the read-only twin. The place is a local, a
  member or index chain off one, a unit variable, or an `Own@(T).get()`; a call result is
  CE2404 and a constant CE2400. The binding is block-scoped and freezes its owner (CE2412
  on a later mutation), one `poke` binding of an owner at a time (CE2403), a `peek` beside
  a live `poke` is CE2407, a write through a `peek` binding is CE2408, and consuming the
  binding stays CE2411. CE2413, which refused the form while it was untracked, is
  retired.
- **Unit-level storage: the `var` declaration.** `var i32 counter = 0` at the top of a
  unit is storage in the data segment -- one per program, initialized from a constant
  expression before `main`, never destroyed at exit -- where a `const` is a value the
  compiler folds into every use. A variable has an ADDRESS, so a rebind, a field
  assignment, a mutating method, a `poke` argument and a `poke` foreach binding all reach
  it, from its own unit or through an alias (`t.count := 3`). It is private by default and
  `public var` crosses the unit boundary, like the five marked kinds; a public variable of
  a private type is CE3009. The initializer accepts everything a constant does plus an
  EMPTY container (`List.new()`, `from([])`, `new()`), which allocates nothing;
  `HashMap.new()`, a non-empty `from(...)` and another variable are CE0108. A variable is
  never moved out of: a `nom` argument, a `let` bound straight from it, a `return` of it
  and a `nom self` method are the new **CE2436** when the type owns a resource, and a
  plain value copies out. A binary `.slib` carries a `public_variables` record with the
  storage's `link_symbol`; `--lib-info` prints `var T name`. Design record:
  `docs/design/unit-storage.md`; reference: the Unit Variables section of
  `docs/language-reference.md`.
- **A condition is a bool, and nothing else is one.** A `Result@(T, E)` used to answer
  for its Ok tag, so `if (f())` meant "did the call succeed". A `Result@(bool, E)` then
  had two readings and the compiler took one in silence: `Ok(false)` ran the true branch
  and the bool was never read — the defect that made `<io/path>`'s `extension()` answer
  an empty extension for every path. The exception is removed, so `Result` now agrees
  with `Maybe@(T)`, which was refused from the start. The new **CE2516** covers every
  condition position — an `if`, a `while`, and the operands of `and`, `or`, `xor` and
  `not` — and names the escape: `.is_ok()` / `.is_err()` / `.is_some()` / `.is_none()`
  answer with a bool, while `??`, `.realise(default)` and `match` take the value.
- **A logical operand is a bool too.** `and`, `or`, `xor` and `not` checked no operand
  at all, so the hole sat *around* CE2005 rather than under it: `if (n)` reported and
  `if (n and true)` did not. An integer operand got C truthiness (`not 5` answered `0`),
  and a string, a float, a struct, an enum or an array reached the backend and became a
  CE0017 internal error — the shape #449 removed from the comparisons. All nine
  condition positions go through one rule now, and CE2005 offers the `== 0` escape only
  to an integer, where it spells something. A `not` also reports its own type: it is a
  bool whatever it wraps, so `{not n}` no longer renders through its operand.
- **Extensions get an opt-in error channel.** `extend bool checked() bool | StdError:`
  gives the method the Result ABI: the call yields `Result@(T, E)`, `??` works in the
  body, `return Result.Err(e)` is the one spelled constructor, and the bare success
  wraps into Ok at the return seam (`return Result.Ok(x)` stays refused, CE2091). A
  bare extension is unchanged, CE0131 and CE2091 included. A perk method declaring
  `| E` is the new CE0133 instead of a silent drop. The chain gate is the new CE2515:
  a method missing on an unhandled Result/Maybe and present on its payload names both
  and spells the `??` fix.
- **Extensions get method-level type parameters.** `extend List@(T) map@(U)(fn(T) -> U f)
  List@(U)` declares `U` on the METHOD; the call site solves it from the arguments,
  and two different solved types on one receiver are two symbols and two bodies. An
  unsolvable parameter is the new CE2063 (annotate the lambda); a name that repeats a
  receiver parameter is the new CE2064.
- **Array extension targets.** A concrete element extends one array type
  (`extend i32[] sum()` — silently unregistered before, now works), and a bare
  undeclared name binds a type parameter: `extend T[]` applies to every element type.
  Any other element spelling is the new CE2101.
- **Recorded:** `??` on a `Maybe@(T)` propagates `None` as a payload-free `Result.Err`
  — Maybe is data, Result is the channel. The decision record for all of the above is
  `docs/design/ufcs-combinators.md`.
- **A type can declare that it owns a resource.** The built-in `Drop` perk
  (`fn drop(poke self) ~`) is how a `File` or a `TcpStream` says it owns a descriptor
  no field walk can see. A type that implements it MOVES like a `string` or a
  `List@(T)`: one owner, a `nom` parameter to hand it over, destruction when the owner
  leaves scope. Only the unit that declares the type may implement `Drop` (**CE4012**),
  and `.clone()` on a resource type is **CE2431**, because a copy verb would hide the
  second descriptor; the operation that means one is `share()`. Scope exit destroys in
  reverse declaration order, deterministically -- block exit used to go in hash order
  and could change between two compilations.
- **`nom self` exists, and a consuming receiver spends its value.** A method may
  declare `nom self`; `close()` on every handle does, so a read after a close is
  refused while compiling -- **CE2435**, naming the method -- rather than answering
  EBADF at run time. A `nom` ARGUMENT keeps CE2405.
- **A pattern binding carries a mode.** Bare borrows, `poke` points into the payload,
  and `nom` TAKES it: `match make_rows(): Result.Ok(nom rows) -> eat(nom rows)`. Taking
  needs a scrutinee the match owns -- a temporary, or `match nom r:` -- so a `nom`
  binding under a plain `match r:` is **CE2432**, an arm takes the variant whole
  (**CE2433**), and `Own(nom x)` is **CE2434**. CE2404 narrowed to a read through a
  live owner.
- **A marked field take.** `nom s.field`, in a `let` initializer or a `return`, is the
  one field read that is not a borrow. It spends the WHOLE receiver: the other owning
  fields are destroyed at the take, `drop()` does not run, and a later mention is
  CE2405. `nom a.b.c` and a take through a borrow are CE2411.
- **A perk method gets the error channel, and a name has one home.** A perk method may
  declare `| E`, on the contract and on every implementation alike; a mismatch is
  **CE0133**, relational. A perk method beside an extension method of the same name on
  one type is **CE4007**, so a name is a contract method or a convenience and never
  both. A perk method's argument mismatch reads CE2006/CE2009 like an extension's.
- **A generic type can implement a perk, and can declare a resource.** `extend Box@(T)
  with Show` is a template, one copy per instantiation; CE4013 is retired.
- **`foreach` walks any type with `next() -> Maybe@(T)`.** No type to implement and no
  perk to name. The protocol carries no error channel: a fallible iterator puts the
  failure in its ITEM, `Maybe@(Result@(T, E))`, and `??` on the binder --
  `foreach(line?? in r.lines())` -- is the short form. A `??` binder over a non-Result
  item is **CE2517**; an unwalkable iterable is CE2033, re-texted. A protocol iterator
  is destroyed on every exit path.

- **`foreach(_ in ...)` discards the item** (#968). `_` binds nothing, as in a `match` pattern, and
  never gives CW1001; a named binder the body never reads still does. It holds for every form: a
  plain or typed binder, `peek`/`poke _`, and `foreach(_?? in ...)`, which propagates an `Err` and
  discards the `Ok` value. The six stdlib `while` loops that existed only for an unread counter
  are `foreach(_ in ...)` now.

### Standard Library

- **The constructor vocabulary: a static is `new`, a free function is a bare verb**
  (#571). A function that builds a value of a type from its arguments and allocates for
  it is a static named `new`; a function that DOES something -- opens, connects, listens,
  binds, decodes, reads a header -- is a free function named by its verb, without its
  unit as a leading prefix, because the module is the namespace and `use <m> as m` tells
  two verbs apart. `<io/buf>`: `BufReader.new(nom src, cap)` and `BufWriter.new(nom dst,
  cap)` replace `buf_reader` and `buf_writer`, the shape the handles epic planned and
  could not build; the `Reader`/`Writer` constraints move onto the structs. `<net/tcp>`:
  `connect`, `listen`. `<net/udp>`: `bind`. `<net/ip>`: `v4_any`, `v4_loopback`,
  `v6_any`, `v6_loopback`. `<encoding/msgpack>`: `decode`, `map_get`, `show`.
  `<toolchain/slib>`: `read_metadata`, `sizes`, `bitcode_size`. The fifteen old names
  are deleted, not aliased. `open()`, `parse_ip`, `parse_ip_v4`, `parse_ip_v6` and
  `parse_url` do not move: a verb's OBJECT is not a prefix, and neither are the `fd_*`,
  `sock_*` and `zlib_*` layer and format prefixes.
- **`Reader`, `Writer` and `Seek` take `poke self`, and the buffered types implement
  them.** `BufReader@(R)` is a `Reader` and `BufWriter@(W)` is a `Writer`, so one generic
  written `@(W: Writer)` takes the console, a `File`, a `TcpStream` and a
  `BufWriter@(File)` alike (#546, route 2). The mode is on the contract and on every
  implementation, so `File` and `TcpStream` moved with it, and the conveniences over the
  contract (`read_all`, `readch`, `writeln`, `tell`) too. A generic over a contract now
  takes its handle `poke` (`poke W dst`, called as `emit(poke stdout, ...)`), and a write
  through an unmarked `File` parameter is CE2422, the rule every borrow already answered
  to. The console handles `stdin`, `stdout` and `stderr` became `public var File`
  declarations, which is what gives `stdout.write(...)` an address to reach; they can be
  rebound for a run (`stdout := open(...)??`) and are never moved out of, so
  `stdout.close()` is CE2436 (it was CE2400) and a buffered writer over the console
  takes `stdout.share()` or a fresh `File(fd: STDOUT_FD, owned: false)`.
- **Sushi can talk to the network.** Six new modules cover the first seven rows
  of the net gap list: `<net/socket>` is the low-level half, a Python IR
  generator, because an array or a struct may not cross the C ABI, a `u8[]` has
  no way to yield a pointer, and a `ptr` is opaque, so `sockaddr` could neither
  be built nor read from Sushi. `<net/tcp>`, `<net/udp>`, `<net/dns>`,
  `<net/ip>` and `<net/url>` are bundled Sushi source on top.
  - `<net/tcp>`: `TcpStream` and `TcpListener`, with `.send_all()` and
    `.recv_exact()` for the loops a byte count needs. There is no RAII for a
    socket, exactly as there is none for a `file`, so `s.close()` (a
    `poke self` receiver) writes `-1` into the binding: one binding owns a
    socket, and closing that binding again is a success.
  - The API is method form. The two constructors per module and the parsers
    are free functions; everything with a receiver is an extension method,
    with the `| NetError` channel where the operation can fail. The
    infallible `<net/ip>` and `<net/url>` questions are BARE methods, so a
    predicate goes straight into a condition: `if (a.is_loopback()):`.
  - `<net/udp>`: `UdpSocket`, answering a `Datagram` that carries its sender,
    because an unconnected datagram socket has no `getpeername` and the sender
    exists only at the instant its datagram arrives.
  - `<net/ip>`: `IpAddr` with a numeric payload -- `V4(u32)` and `V6(u64, u64)`,
    so it owns no heap and copies. Reading follows RFC 4291 and writing follows
    RFC 5952, `::` over the longest zero run, leftmost on a tie, never over a
    run of one.
  - `<net/dns>`: `resolve()` into `IpAddr[]`. A numeric text answers itself with
    no network request.
  - `<net/url>`: a lexical RFC 3986 split. A port of 0 means the text carried
    none, and the scheme's default is a separate question.
  - `NetError` is a predefined enum. `EAGAIN` maps to `TimedOut`, because every
    socket here is blocking and that is the only thing it can mean; `EBADF` maps
    to `Closed`. `getaddrinfo` gets no errno table at all: its `EAI_*` codes are
    not errno and do not share a sign between the platforms.
- **`to_i32`, `to_i64` and `to_f64` free the buffer they parse from.** Each copies
  its receiver into a NUL-terminated buffer for `strtol` and none of them freed
  it, so every parse leaked the length of the text it read.
- **The combinators exist in method form.** `use <collections/iter>` now also ships
  `.map`/`.filter`/`.fold` as extension methods on `List@(T)` and `T[]`, each with the
  `| StdError` channel, so the fluent chain works end to end:
  `xs.map(f)??.filter(p)??.fold(0, g)??`. The free functions stay. The method-form
  `filter` is fully general — it clones each kept element, so owning element types
  work; `map`/`fold` stay copy-element like the free functions.
- **A program can read the clock.** `<time>` gains `now() -> Result@(i64)` (unix
  seconds) and `monotonic_ns() -> Result@(i64)` (nanoseconds that never go
  backward). One `clock_gettime` read each; the clockid values live in the
  platform modules because Darwin and Linux disagree on them.
- **The file system around the file exists now.** `<io/files>` gains
  `read_dir(path) -> Result@(string[])` (entry names, `.` and `..` skipped),
  the stat fields `mtime`/`ctime` (unix seconds), `mode` (raw `st_mode`) and
  `is_symlink` (through `lstat`, so the link itself answers), and `flush()` on
  `file`, `stdout` and `stderr`.
- **`use <io/path>`: lexical path algebra in pure Sushi.** `join`, `basename`,
  `dirname`, `extension`, `normalize` — string work only, POSIX separators,
  mirroring `posixpath` under a 110-vector differential test.
- **`use <io/fs>`: the recursive forms, in pure Sushi.** `stat()` composes the
  per-field reads into a `FileStat` struct, `walk()` collects the files under a
  tree without following directory symlinks, `mkdir_all()` builds every missing
  prefix, `remove_all()` takes a tree down and is idempotent. The first bundled
  source module that exports a `public struct`.
- **Six array methods, on the road to the array top 10.** `first()` and `last()` are
  `get()` with the index built in, answer `Maybe@(T)`, and BORROW like `get()`.
  `contains(v)` and `index_of(v)` search with the `==` the language already defines,
  so the element type must have equality -- numeric, `bool`, or `string`; anything
  else is the new CE2100. `index_of` answers the first match as `Maybe@(i32)`.
  `clear()` and `truncate(n)` (dynamic only) shrink the length, destroy the dropped
  elements, and KEEP the buffer -- a scratch array in a loop empties without a
  realloc. Truncate never grows, and a negative count clamps to 0 the way the slice
  family clamps.
- **`file` becomes `File`.** A `File` is an ordinary struct in `<io/fs>` with an
  `owned` bit; the builtin type, the `file`/`stdin`/`stdout`/`stderr` keywords,
  `<io/stdio>` and `FileResult` are gone. The console handles are `File` CONSTANTS over
  descriptors 0, 1 and 2, and every route to the console is the descriptor, `print` and
  `println` included -- `printf` buffered beside a descriptor write and put the console
  out of order. A handle owns its descriptor, moves to one owner and closes on drop;
  `close()` consumes, for the caller who has to see the failure.
- **`<io/contracts>`: `Reader`, `Writer` and `Seek`.** What a handle can DO, named
  apart from what it is. `File` implements all three, `TcpStream` implements `Reader`
  and `Writer`, `TcpListener` none. Every contract method answers `IoError`, because a
  contract carries one signature and there is no `Self`; construction, addressing and
  options keep the domain enum, converted inside the stdlib by `FileError.to_io()` and
  `NetError.to_io()`. A contract write answers `~` and never a count. `read(max)` is
  one read of `max` BYTES, and a caller that must not cut a multi-byte sequence
  accumulates bytes and converts once.
- **`<io/buf>`: buffered reading and writing, in pure Sushi.** `BufReader@(R)` over any
  `Reader`, `BufWriter@(W)` over any `Writer`, one system call per window. `buf_reader`
  and `buf_writer` take the handle; `finish()` is the checked last drain and consumes;
  a dropped writer flushes and loses the error; `into_inner()` hands the handle back.
  `r.lines()` answers `Lines@(R)` and is the line loop; a `File` keeps none.
- **`File.readln()` answers `Maybe@(string)`.** A blank line is `Some("")` and the end
  of file is `None`, so the two are never the same answer.
- **Positional and shared I/O.** `File.read_at(offset, count)` and
  `File.write_at(offset, data)` are `pread`/`pwrite`: the offset is an argument and
  nothing moves, which is the answer for concurrent reads of one file. `share()` on a
  `File` and on a `TcpListener` is `dup(2)`: a second OWNER over a SHARED open file
  description.
- **The descriptor layer under it.** `<io/files>` gains `fd_open` (an INTENT rather
  than raw `O_*` flags, whose values differ per platform), `fd_read`, `fd_write`,
  `fd_write_str`, `fd_readln`, `fd_seek`, `fd_isatty`, `fd_pread`, `fd_pwrite`,
  `fd_dup` and `fd_close`; `<net/socket>` gains `sock_dup`. A read and a write retry
  EINTR.
- **`TcpStream.recv` retires.** One read on a socket is the contract's `read_bytes`,
  and every `NetError` a read can answer has its `IoError` twin. `send` stays: a
  socket's partial write says what the peer's window took, and `write_bytes`, which
  writes everything, cannot.

### Tooling

- **nori errors carry codes** (#1000). A new `NExxxx` family (40 codes) in the one registry,
  rendered through the compiler's reporter on stderr. An operating-system error or a malformed
  TOML file from the user's environment was "a bug in nori" with exit 2; it is NE4001 / NE1002
  with exit 1. `nori search` prints its table separator with colour off too (#999).

- **`--warn-unused` reports dead code** (#959). Two warnings, off by default: CW1004, a private
  top-level declaration nothing in its unit reaches (the roots are every `public` declaration,
  every `extend` block and perk implementation, the `unsafe external` blocks and `main`), and
  CW3006, a `use` line whose unit names nothing it brings (a `public use` is never reported). A new
  semantic pass, `unused`, runs after `docs`. An array size written as a constant keeps that
  constant alive: the array type records the written name (`ArrayType.size_name`). The internal
  variable `SUSHI_STDLIB_DEAD_GATE=1` makes the lint check the bundled stdlib units, and a runner
  step compiles the all-modules program and each `toolchain/src/` program with both and fails on
  a finding; today there are none.

- **Cyclomatic complexity is gated, as a ratchet.** Ruff selected `F`, `E`, `W` and `B`, so
  no complexity rule ran and the worst functions in the tree were invisible to CI. `C901`
  is on with the threshold at the worst function in the lint scope,
  `validate_method_call` at 60. The gate permits what stands today and refuses anything
  worse, and it carries NO per-file ignores, because an exception list makes a threshold a
  suggestion. The number comes down when a section's batch splits its own worst function.
- **`--lib-info` lists a library's perks.** The report named a public perk and nothing
  under it, printed an implementation's methods as bare names, and printed a generic-target
  implementation (`extend Box@(T) with Show`) nowhere -- so since the io contracts became
  shipped perks, the one report a consumer reads hid them (#537). Every perk method is now
  a manifest record with its signature and receiver mode (templates schema 7; a
  version-6 binary library is refused and rebuilt), the `Perks` section prints each
  contract's methods -- `fn read(poke self, u8[] buf) i32 | IoError` -- and `Perk
  Implementations` lists the concrete implementations and the generic-target templates in
  one section, each method with the same signature line. The Python fallback and the
  `slib-info` tool change together, and `--docs` prints a perk method's block under its
  signature, which the record could not carry before.

### Changed

- **The compiler caches its grammar tables** (#1046) in the user cache directory
  (`SUSHI_GRAMMAR_CACHE_DIR` overrides it; `off` turns it off), and one parser serves the program
  and an interpolation hole, so the second grammar build is gone. A stale, truncated or foreign file
  is rebuilt, never trusted. About 165 ms less per compile; a 33-fixture sample fell about 40%.

- **Type arguments resolve through the one type walk** (#791): `resolve_type_args` calls
  `map_named_types`, and the backend reads the `Drop` set through `drops_of` only. The error arm
  of a function-type argument is now resolved to its enum; no interned name changes.

- **The pipeline takes a `BuildOptions`** (#981), a frozen record built once from the command line,
  not the argparse namespace. `compile_multi_file` runs named steps; the output path, the `.ll`
  write and the stdlib build each have one home; a `.slib` source section comes from the manifest
  generator's source map, so each unit is read once; the two bare asserts in the pipeline are gone
  and the no-assert gate covers `sushi_lang/compiler`. The IR of 227 fixtures and the bytes of every
  helper library are unchanged.
- **Dead code is removed, and five never-emitted codes retire** (#989): CE0074, CE1004, CE2042,
  CE2043 and CE3004. `LibraryMetadata.version` (read from a key no writer wrote) goes. A ruff `ARG`
  ratchet counts the unused parameters and may only go down (177 today).

- **The `--lib-info` renderer lives in `sushi_lang/compiler/lib_info.py`** (#982), driven by one
  table of 14 sections; `cli.py` goes from 880 to 370 lines. The output is byte-identical in both
  halves over every helper library, three kinds, four switch sets. The complexity ratchet (C901)
  comes down from 41 to 32.

- **The backend drops the flat `variable_types` table** (#958). Nothing read it; every deref reads
  the scope manager's semantic type. The loop frame loses the exit action the table needed. The IR
  of 269 fixtures is byte-identical.

- **The manifest writer has one extractor per pair** (#985): types, and constants with variables.
  The type-name scan walks through `walk_nodes`. `TEMPLATES_SCHEMA_VERSION` lives in
  `backend/library_format.py`, and a pytest source scan checks that every key a reader of the
  manifest reads is a key a writer writes. A binary library that imports `<io/fs>` has a fixture.
- **`remove_all` through a regular file is documented as an error** (#960): a path such as
  `dir/plainfile/child` answers `FileError.InvalidPath`; only a missing path is success.

- **The report renderer draws every snippet through one helper** (#983); `format()` is a loop of
  three steps and the two broad `except` clauses are narrow. The rendered text is unchanged in all
  four modes (1428 captures compared).
- **The manifest generator reads each unit's source once** (#984), and the export closure resolves
  its four kinds through one loop. Every helper library's `.slib` is byte-identical in all three
  kinds.

- **`foreach` replaces the counter loops of the Sushi stdlib and of `slib-info`** (#949, #950),
  where the bound cannot fall below the start. A loop whose body does not read its counter stays a
  `while` loop (#968).
- **The file errno table reads `ENAMETOOLONG` and `ELOOP` from the platform module** (#937); the
  values are no longer written twice. The 16 libc declarations no emitter called are removed from
  every module (#934), and the reserved `.slib` header bit `FLAG_SOURCE_COMPRESSED` is kept by a
  whitelist entry with its reason (#938). The dead-code ratchet is empty.

- **Every Sushi stdlib module and `slib-info` carries its doc blocks** (#953): zlib, msgpack,
  toolchain/slib and collections/iter reach 0 missing blocks, and the design records of
  `slib-info` move to `docs/design/slib-info.md`.

- **The dead Sushi stdlib code is removed** (#954): two unused imports, the `ztake` helper, and the
  error channel of three zlib functions that cannot fail. The public names with no caller in the
  repository stay (they are API), and a fixture now calls each one.
- **Every string-method allocation is checked** (#964). The 23 string-method sites that allocated
  with a bare `malloc` go through the checked seam (RE2021 on failure), and every `Maybe` tag of
  the string methods is written by name.
- **The monomorphize refusals print in source order** (#927). They printed the type refusals first,
  then the function ones.
- **A bare call's span starts at its callee, and a propagation's span covers the whole
  expression** (#929). `f(x)` pointed at the parenthesis; `f()??` and a `foreach(x?? in ...)`
  binder pointed at `??`. Every diagnostic on `<expr>??` now starts at its operand.
- **`slib-info` reports an internal error and exits 2** (#951). It exited 99 with no message.

- **One string fat-pointer builder** (#939): the unused `IRMemoryBuilder` and the second builder
  are removed; the IR is byte-identical.
- **`slib-info` and `show` use the string `join`, and a msgpack str/bin payload is copied in one
  step** (#951).
- **The HashMap key rules say that a `Hashable` override gives a hash, not equality** (#936).
- **Every stdlib allocation site the generators listed is checked** (#931). A failed `malloc` in
  `getcwd`, `getenv`, `run`, `read_dir`, the DNS and UDP peer buffers, the string case and trim
  helpers and the number-to-string conversions went on with a null pointer. It is RE2021 now,
  through one seam (`emit_checked_malloc`).

- **`read_all` is one generic function over the `Reader` perk** (#946). `<io/contracts>` exports
  `read_all@(R: Reader)(poke R r)`; `File.read_all` and `BufReader.read_all` forward to it.
- **`slib-info` reads the manifest through borrows** (#948). A string leaf is copied once, not three
  times, and a subtree is not copied. `<encoding/msgpack>` adds `map_index`, `map_get_str` and
  `map_get_bool`.
- **The stdlib generators read a `Result` tag by name** (#932), and `net/ip.sushi` has no cast on a
  bare literal (#952).
- **`UdpSocket` closes its descriptor on drop** (#940). It had no `Drop`, so a socket that went out
  of scope kept its descriptor. It implements `Drop` now, as `TcpStream` does; it moves, and a use
  after `nom` is CE2405.
- **`remove_all` reports a failed check** (#944). `is_symlink(path).realise(false)` turned an
  unreadable path into "not a link", and the call answered `Ok` with nothing removed. The error is
  returned now; only a missing path is success.
- **The `.slib` reader names the real read error** (#947). Every failed read was reported as a
  truncated file and every failed `open()` as "file not found". `SlibError.Io(IoError)` replaces
  `OpenFailed(string)`, and `<toolchain/slib>` re-exports `<io/error>`. `--lib-info` prints the
  cause ("is a directory", "permission denied").
- **`--lib-info` and `use <lib/...>` give CE3515 for a library they cannot read** (#943). The
  Python fallback printed a traceback, and a `use <lib/...>` that named a directory was CE0000.

- **`<io/fs>` uses `??` for four pass-through `match` blocks, and `mkdir_all` is flat** (#945).
- **pytest runs no Sushi compiler.** Every pytest test that parsed, analyzed, generated code or
  spawned `sushic` is removed; the fixture corpus is the one compiler test harness. The test
  runner's own tests stay.
- **A `foreach` item freezes its container** (#919). A bare item of an owning element views the
  container's storage, and a change of the container in the body while the item lives read freed
  memory with no diagnostic. It is CE2412 now, as for a `let`-borrow. A plain element stays a copy.
- **A borrowed call argument conflicts with a `poke` or `nom` of its owner in any order** (#920).
  `put(first, poke a)` read freed memory where `put(poke a, first)` was refused; a `nom` argument
  was missed in both orders. One step now checks every call shape after the call's changes.
- **`Own.alloc` typechecks its argument** (#923). A lambda in the payload (directly or in a struct
  field) stopped the compiler with CE0021, and a wrong payload type or a bad operand with CE0000.
  The payload is now checked against the `T` of the declared `Own@(T)` (CE2006, CE2518, ...).
- **A reference binding leaves no state for a later name** (#941). A `let peek` / `let poke`
  binding in one block and a `foreach` item or a `peek` argument of the same name in a later block
  stopped the compiler with CE0000 or CE0017. The backend reads the reference fact from the open
  scope.
- **A stdlib-method import is checked per unit** (#942). A unit could call a method of
  `<collections/strings>` with no import of its own when another unit of the program imported it.
  The check is now in the typecheck pass and reads the unit's own imports (and its `public use`
  chain); the program-wide backend check is gone. `<io/fs>` now imports `<collections/strings>`
  itself.
- **`tan` gives the C library's value** (#925). It computed `sin(x) / cos(x)` in IR and was 1 to
  3 ulp off libc `tan` on about a fifth of inputs. It forwards to libc now, like the other
  `<math>` functions that libc provides.
- **`run()` checks its allocations** (#896). The argv array and the two output buffers of `run()`
  used `malloc` with no NULL check; a failed allocation is RE2021 now, the `<io/files>` contract.
  The generator also reads the `T[]` descriptor fields and the `Result` tags through their homes.
- **Every `<math>` call has the type of its signature row** (#926). A bare `sin(1.0)` had no
  inferred type, so `let i32 a = sin(1.0)` compiled with no diagnostic and printed `0`. Sixteen
  functions (`sin`, `cos`, `tan`, `exp`, `log`, `hypot`, ...) were outside a hand-kept list of
  nine names. The bare and the aliased paths read one resolver now, behind the module import
  check, so each such `let` is CE2002.
- **An unreached concrete perk implementation is still judged** (#898). `extend Box@(i32) with
  Sz` beside an extension method of the same name was CE4007 only when the program built a
  `Box@(i32)`; with no instance it compiled clean, and so did a contract mismatch (CE4004). The
  header is judged on the written declaration now, as for a template target.
- **A refused `<math>` family call is one diagnostic** (#907). `let f64 a = max("a", "b")` gave
  the two argument errors (CE2006) and a cascade CE2002, because the return type was the first
  argument's type whether or not the family takes it. The resolver answers no type now, and the
  two inference sites read the resolver instead of their own copy of the rule.
- **Constraint and arity diagnostics print in source order** (#899). The monomorphizer walked its
  instantiations as a hash set, so two CE4006 / CE2090 / CE2062 diagnostics changed order with
  `PYTHONHASHSEED`. It walks them in the order of their first site now.
- **`tanh`, `sinh`, `cosh` and `hypot` give the C library's value** (#905). `tanh(1000.0)` was
  `nan`, `hypot(1e200, 1e200)` was `inf` and `sinh(1e-20)` was `0`: the generators computed the
  textbook formulas in IR, and the intermediate values overflowed or cancelled. The four
  functions forward to libc now, as `asin`, `acos` and `atan` already did.
- **A holder of a type with a `Hashable` override is hashable** (#891). A struct field, an enum
  payload, an array, a `List` or a `Maybe` element of a type whose own fields cannot be hashed,
  but which implements `Hashable`, made `.hash()` on the holder CE2008. The override is terminal
  in the derive pass now, as it already was in the backend. A map KEY of such a type still needs
  equality, and a function-typed field has none (CE2055).
- **A platform module has one name** (#904). The stdlib platform loader imported each platform
  module a second time as a top-level `sushi_stdlib` package and added `sushi_lang/` to
  `sys.path` twice. It imports the full name now and changes no `sys.path`; the dead `windows`
  branch is gone.
- **A borrow passed to a call that changes its owner is CE2412** (#888). `a.fill(first)`, where
  `first` is a `let` binding or a `match` payload binding of a slot of `a`, read freed memory: the
  call destroys each slot while it reads its argument. A borrowed argument is now a use DURING the
  change, so the existing CE2412 rule sees it. A bare pattern binding of an owning payload now
  also freezes its owner for the arm, as a `let`-borrow does (a `b.clear()` in the arm read the
  freed payload). The escape is `.clone()`; a plain element stays legal.
- **An array literal or `new()` with no position type** (#889). `[a, b].len()`, a literal as a
  `println` argument, a parameter or a `List.push` element was the internal error CE0000 or
  CE0042. Every fixed array literal carries its type stamp from the typecheck pass now, and an
  empty `new()` with no position type is CE2111, the empty `from([])` code.
- **A type name is one per program, whatever its kind** (#901, #902). A struct declared in a later
  unit beside an enum of the same name compiled and ran with two types under one name; it is
  CE0006 at the struct now, with a note at the enum. A consumer type against a binary library's
  public type of the other kind cascaded into "cannot assign Crate to Crate"; it is CE3011 at the
  declaration, and the analysis stops after it, as for the same kind.
- **A non-exhaustive `match` ends no path** (#886). A `match` whose arms all return but do not
  cover every value made the next statement a false CE0140. The exhaustiveness error (CE2040,
  CE2074) is the one diagnostic now; CE0107 and CE0140 read one reach answer.
- **A literal argument of `min` / `max` takes the other argument's type** (#842). `max(b, 1)` with
  `b: u32` was a false CE2006; it is a `u32` compare now, bare and behind `use <math> as m`, and a
  literal that does not fit is CE2073. The rule and the binary-operand rule share one helper.
- **A type name that lost a clash is silent at its uses** (#863). After CE0004 / CE0006, the losing
  unit's uses cascaded into CE2105, CE2048, CE2102, CE2028 and CE2080. The contested-name predicate
  is asked at each of those sites now, so the clash is the one diagnostic.
- **A perk implementation on a function type is refused** (#864). It compiled, and a call of the
  perk method on a function value ran. It is CE2110 at the target now, the extension path's code,
  and a call of the refused method adds nothing.
- **A refused perk-implementation target speaks once** (#860). A call of a perk method whose
  generic target was refused (CE2062, CE2098) added CE2008 per call site. The refusal is recorded
  by base name and method name, the record the extension path already keeps, and one helper emits
  CE2098 for both collectors; its text names the declaration kind.
- **CE4007 on a generic perk-implementation target prints once** (#861). It printed once per
  instance, and not at all with no instance. It is judged on the written template now.
- **An unknown type name in a generic declaration's signature is CE2001 where it is written**
  (#859). A template with no instance reported nothing; with an instance, the fault surfaced as
  CE2028, CE2060, CE4004 or the internal error CE0045 at the use. The written-template walk now
  checks each name once, with the usual help, and the analysis stops after it, as for CE2062.
- **`continue` in a `foreach` over a HashMap no longer loops forever** (#893). Its continue
  target skipped the bucket-index increment, so a `continue` read the same bucket again and
  the program never ended. The target is the increment block now, and the `loop_frame` rule
  says so. Every other loop kind was checked; each was already correct.
- **A held value hashes the same in every position, and a `Hashable` override wins** (#871).
  "Hash a value of type T" had three copies (struct field, enum payload, element). The element
  copy refused an array, so `.hash()` on a `List@(i32[])` or an `Own@(i32[3])` was the
  internal error CE0052, and none of the three read a `Hashable` override. One
  `emit_value_hash` (`backend/types/value_hash.py`) now serves every held position and the
  map key, the override first; an overridden struct is not flattened into its fields. No
  backend function builds a fake `MethodCall` node any more (#855). CE0053 is retired.
- **An unprintable interpolation hole is CE2035 once** (#885). It was reported by inference,
  which runs more than once over one expression, so it printed twice (three times in a `let`).
- **`List.insert` out of bounds evaluates and destroys its element** (#869). The element was
  emitted only on the in-bounds path: its side effects did not run, a moved local leaked, the
  temporaries were freed uninitialised (SIGABRT), and the `Err` held an undefined payload.
  The element is evaluated and consumed before the bounds check now, the `Err` path destroys
  it, and the `Err` is a real `StdError.Error` built through the Result seam.
- **A `List@(T[N])` has an element size** (#884). Its first `push` was the internal error
  CE0079, because the element-size helper had no arm for an LLVM array type.
- **`string.join` checks its argument** (#850). A `join` argument that was not a `string[]`
  crashed the backend with CE0000 (an `i32[]`, a `bool[]`, a fixed array, a `string`), and a
  `List@(string)` was accepted in silence. Every string method argument now goes through the
  one argument check, so each is CE2006 at the argument, rendered with `display_type` (an
  expected integer reads `i32`, not `int`).
- **A function value's method call is inferred** (#771). `let i32 bad = f.clone()` with `f:
  fn(i32) -> i32` was a backend CE0017 naming the LLVM closure struct; it is CE2002 at the
  annotation, spelling `fn(i32) -> i32`, and `f.clone().clone()` compiles. Inference asks the
  method registry for every receiver; the extension-target tuple answers the extension
  question only. An extension on a function type (`extend fn(i32) -> i32 seven() i32:`) was
  accepted and dropped in silence; it is **CE2110** at the target (ruling of the
  maintainer), and a call of it adds nothing.
- **A consumer type that clashes with a library's private type stops at CE3011** (#814), for
  a source library as for a binary one, and a binary library's private generic template is
  CE3011 naming the library instead of a CE0004/CE2027/CE2028 cascade. A struct or enum that
  loses its name to the other type kind is contested, so its unit hears no CE3005 about the
  winner.
- **A wrong type-argument count inside a generic declaration is CE2062 where it is written**
  (#807). `struct S@(T): Box@(T, T) b` compiled clean with no instance, and with one it gave
  a CE2062 with no location. The written template signatures are walked once, before any
  instance, through the one arity seam.
- **A call of a refused extension method is silent** (#808). A refused generic extension
  declaration (CE2062, CE2098, CE2001, CE2064) is recorded, and a call of it no longer adds
  CE2008 on top of the refusal.
- **A perk header on a generic target is judged once, on the written template** (#811).
  CE4004, CE4005 and CE0133 printed once per instance. Ruling of the maintainer: the written
  header must match the contract for every type argument, so `fn f(T x)` against a contract
  `fn f(i32 x)` is CE4004 even when every instance uses `T = i32` (write `extend Box@(i32)
  with Pk` for one instance). A template with no instance is judged too.
- **A fall-off is CE0107 in a `| E` method and in a lambda** (#845). A `~` extension or perk
  method with a `| E` channel, and a `~` lambda block body, that reached their end answered
  `Result.Err` in silence. They end with `return ~` and `return Result.Ok(~)`. A bare `~`
  extension or perk method is unchanged. The CE0107 text now names the callable: `function
  'f'`, `method 'm'` or `lambda`.
- **CE0107 on a lambda has a location** (#846). It had no line and named the internal
  `__lambda_0`; the lifted function now carries the lambda's span.
- **`fn main(nom string[] args)` is CE0138** (#844). It compiled, and `main` freed argv, so
  the program aborted at exit. The `main` parameter takes no mode.
- **`.clone()` on a borrowed function value compiles** (#822). A `peek` or `poke`
  parameter, a `let peek` binding or a `foreach(poke ...)` item of function type was a
  CE0000 crash on `.clone()`. Every deep clone now enters through `copy_out`, and the gate
  `tests/unit/test_clone_entry_is_copy_out.py` refuses a direct `emit_value_clone` call
  outside the clone module.
- **A bare enum variant is a method receiver** (#823). `Sign.Plus.hash()` was CE0019. The
  backend reads the variant's enum as the receiver type. The four struct resolvers in
  `expressions/structs.py` are one, and no module under `backend/expressions/` catches
  `InternalCompilerError` any more (gate
  `tests/unit/test_backend_expressions_catch_no_internal_error.py`).
- **A function body that reaches its end with no `return` is CE0107 for a `~` function
  too** (#824). `fn say() ~:` with a body of one `println` compiled, and the call answered
  `Result.Err` in silence. It is refused now. The default return and the user `main` build
  the function's DECLARED `Result@(T, E)`, so a large `| E` payload is no longer a CE0000
  crash, with or without a fall-off.
- **`main` takes `string[] args` or no parameter, and nothing else** (#825). `fn
  main(string[] argv)` got an empty array, `fn main(peek string[] args)` crashed at run
  time, and any other list was accepted. Every other parameter list is **CE0138** at the
  parameter. CE0065 is retired with the zero-fill loops it guarded.
- **A wide literal beside a wide operand takes the operand's type** (#826). `x ==
  3000000000` with `x: u32` was a false CE2070. The literal is typed from its sibling
  before validation, with no stamp left behind; a literal that does not fit the sibling is
  still CE2073.
- **`min` and `max` on an unsigned integer compare as unsigned** (#817). `max(200 as u8, 3
  as u8)` answered `3`: the emitter picked the signed callee from the LLVM width alone. It
  now reads the signedness from the semantic type of the argument.
- **A sleep with a duration that is not valid answers `Result.Err`** (#818). `sleep(-1)`,
  `msleep(-1)` and a `nanosleep` with too many nanoseconds answered stack garbage inside
  `Result.Ok`. A failure that is not EINTR is now `Result.Err(StdError.Error)`, and the
  remaining time after an interruption saturates at the `i32` maximum.
- **A failed `setenv` answers `Result.Err(EnvError.InvalidValue)`** (#819), not
  `Result.Ok(-1)`. `<time>` and `<sys/env>` build their result through one seam: a negative
  status is the `Err` arm, and the `Ok` arm comes from `build_ok_variant`, not a hand-built
  block.
- **An `Own@(T)` local inside a nested block compiles and is destroyed at its block's end**
  (#820). It was a CE0055 crash in an `if`, a `while` or a `foreach` body, and a shadowing
  `Own@(T)` leaked the inner value.
- **Every scope exit destroys locals in reverse declaration order** (#821). A `return`, a
  `??`, a `break` and a `continue` destroyed each registry in turn (structs, then strings,
  then arrays), so the order depended on the kind and not on the declaration. One walk,
  newest first, now serves the block end and all four early exits. It also closes a double
  free: an early exit from a block that shadows a dynamic array freed the inner array twice
  and never freed the outer one.
- **A `Maybe` or `Result` method on a field or an element reads its own payload type**
  (#815, #769). With no stamp on a `Maybe` call, the backend chose the receiver's type by
  comparing LLVM layouts, and `Maybe@(i32)`, `Maybe@(i64)` and `Maybe@(f64)` share one: a
  `Maybe@(i64)[]` element printed `705032704` for `5000000000` in some builds and not in
  others, by the hash seed, and an `f64`/`i64` pair stopped with CE0017. The backend now
  reads the receiver's semantic type and never a layout; a receiver with no known type is
  the internal CE0019.
- **A consumer type that a binary library keeps private is CE3011** (#761), not a cascade of
  CE2027/CE2028/CE2106 located in the library's template. The analysis stops after it.
- **CE0004 or CE3011 on a library's type is not followed by CE2106** (#738) on the binary
  generic, the source generic and the source concrete paths: the member-read rule steps
  aside for a contested name.
- **A pack element that fails its perk constraint is one CE2090** (#797). `many(5, true)`
  against `fn many@(...Ts: Named)` answered a cascade before the CE2090, because the copy
  was made first and its body checked with `bool`. The one constraint check now reads every
  type parameter, a pack's elements included, refuses the copy, and answers CE2090 with the
  relational note. A `Hashable` pack no longer answers a false CE2090 for `i32`, and a
  leading refusal no longer hides a pack refusal in the same program.
- **A built-in method miscount is CE2009** (#799). `List`, `HashMap`, `Own`, `Maybe` and
  `Result` methods answered four codes for one fault. Each family has one arity table, read
  before its validator. **CE2016, CE2053 and CE2502 are retired**; CE2051 goes with the
  unreachable arm that was its only emitter.
- **A diagnostic in a perk implementation body on a generic target prints once** (#800),
  not once per instance of the target.
- **A user generic may take the name of a stdlib function** (#798). `now`, `copy`, `setenv`
  and 45 more names were intercepted by bare name before a declaration was asked; the
  stdlib rows now apply only when no declaration takes the name and the unit imports the
  module.
- **A mutating method on a constant array is CE2096** (#791). `A.push(4)`, `pop()`,
  `destroy()` and `free()` on a `const i32[3] A` answered CE2023; `clear()` already
  answered CE2096. "This method changes its receiver" is one table,
  `semantics/method_effects.py`.
- **A `Maybe` whose payload nests a user type is interned like a `Result`** (#793). `let
  Maybe@(Point[]) m = l.get(0)` stopped with the internal CE0126: the Maybe seam resolved
  its payload one level deep and had no guard. One seam, `intern_wrapper_enum`, now interns
  both wrappers; the payload is resolved recursively, and an abstract `Maybe@(T)` is no
  longer stored in the enum table.
- **A function type in a `List@` or `HashMap@` type argument is read correctly** (#794).
  `List@(fn(i32) -> i32)` stopped with CE0022 and a HashMap with CE0050, because the element
  types were cut out of the interned name and the `->` arrow broke the cut. The readers now
  read `generic_args` and resolve each argument recursively; one splitter remains.
- **A function-typed HashMap key is refused** (#789) with CE2054: a function value has no
  hash and no equality. A `Maybe@(i32[])` key stays legal, because the key equality compares
  the array element by element.
- **A variadic or lambda call inside a generic body compiles** (#795). Five copies of
  leading type-argument inference disagreed, and the monomorphize walk read the template
  body, where `T` is not bound. One solver, `solve_leading_type_args`, serves all five
  positions, and the walk reads the substituted copy.
- **A wrong argument count on a generic call is CE2009 before inference** (#790), not
  CE2060; a call behind an alias quotes the name as written (`ap.pair`); and the Result
  texts spell `Result@(T, E)`.
- **A wrong type-argument count is CE2062 at every position** (#796): a `let`, a parameter,
  a return, a field, a payload, a nested argument, an extension target and a perk
  implementation target, with a note at the declaration. It was an unlocated CE2001 plus a
  CE2008 cascade, the internal CE0096, or silence on an extension target.
- **A match payload of a generic enum that nests `T` is substituted in full** (#801). A
  payload of `List@(T)`, `T[]` or `Maybe@(T)` was substituted one level deep, and the call
  in the arm answered a false CE2061.
- **The HashMap key rules are read at the written type, once** (#773). `let
  HashMap@(i32[], string) m = HashMap.new()` printed CE2058 twice, at the annotation and at
  the construction, while a struct field, a parameter, a perk contract or a nested
  `Maybe@(HashMap@(i32[], ...))` with an array key compiled clean when no construction
  reached it. CE2058, CE2054 and CE2055 are now judged once at every WRITTEN
  `HashMap@(K, V)`, through `validate_type_name` and one walk over the type, and
  `HashMap.new()` checks only its arity. A field's or a parameter's refusal now points at
  the field or the parameter, not at the construction or the argument.
- **A generic call's arity error names the function the user wrote** (#766), `pair`, not
  the instance symbol `pair__i32`.
- **Every built-in array method miscount is CE2009** (#764). `extend`, `extend_range`, `s`
  and `ss` answered the internal CE0023. CE2009's text is now `wrong number of arguments:
  '<name>' expects N, got M`: it never calls a method a function, and it reads correctly
  for a count of one.
- **A constant-rooted `match` is one fault** (#784). `match TONES[0]:` with a `poke`
  binding answered CE2404 where `match TONE:` answered CE2400, and `match BOX.s:` printed
  both. Each is CE2400 alone now.
- **A bulk write is a write** (#785). `extend` and `extend_range` sat in no mutating set, so
  `r.extend(b)` through a `peek` parameter changed the caller's array with no diagnostic,
  and a bulk write did not freeze a live `let`-borrow. They are CE2408 and CE2412 now, like
  `push`. The borrow pass holds one `METHOD_EFFECTS` table -- mutates, consumes its
  arguments, bulk-writes -- in place of three name sets that overlapped.
- **A copy of an explicit `Result@(T, E)` local freed its payload twice** (#775).
  `let Result@(string, StdError) r2 = r` compiled clean and aborted at exit. The declared
  type reached the backend as a `GenericTypeRef`, the backend resolver looked it up by a
  name it does not have, and the value was classed PLAIN, so `r` was never marked moved.
  The resolver finds it by its interned name now, and #781 makes the ownership predicate
  answer the same cell correctly on its own.
- **A `poke self` call reaches an array element** (#776). `xs[0].bump()` was a false CE2404,
  while `let poke Counter c = xs[0]; c.bump()` compiled. Opening the gate alone would have
  been a silent wrong value: the backend spilled the element to a copy and the method
  wrote the copy. The receiver now takes the element's bounds-checked address. The same
  arm corrects `ls[0].push(5)` on a container element, which wrote a copy and leaked.
- **One temporary receiver, one diagnostic** (#777). `make()??.bump()`,
  `Counter(3).bump()` and `mko()??.inner.bump()` printed CE2404 and CE2429 for one fault.
  CE2429 speaks alone, and its note now points at the boundary: a chained call spanned the
  whole chain, so the note of `c.clone().bump()` sat on the primary span. CE2404's text no
  longer names the retired `&`.
- **A lambda parameter of a named owning type is CE2094** (#778). `|File h| 1` and a
  struct that holds a string compiled, while `|i32[] b|` was refused: the check did not
  resolve the parameter type.
- **CE2431 reaches a container** (#770). `List@(File).clone()` compiled and two lists
  closed one descriptor. The refusal is asked before a container claims `clone`, for
  `List`, `HashMap`, `Own`, `T[]` and `T[N]`; a perk implementation still answers the call.
- **A `nom` binding nested in `Own(...)` is CE2434** (#783). It was a false CE2432 whose
  help asked for the `match nom` already written. The take cannot be made legal -- the cell
  would have nothing to free it -- so it reads the code the direct `Own(nom x)` form reads.
- **A generic call reads the same argument check as every other call** (#747).
  `passes/types/calls/generics.py` held a near-verbatim fork of the canonical
  `validate_call_arguments`, and the fork had lost two behaviours. A bloom spread in a
  position that is never variadic got no diagnostic from that path, where a plain call
  answers **CE0120**. A parameter-mode mismatch emitted a bare CE2006, where a plain call
  adds the help that names the fix, ``borrow it at the call site: `peek x` ``. The fork is
  gone and the generic path calls the one check, so both behaviours reach a generic call.
  This is the drift the duplicate register warns about: one rule, two homes, and the copy
  already behind.
- **Each match-pattern fault has its own code** (#741). CE2048 answered FOUR faults over
  seven emit sites, and three of them filled its quoted type slot with a whole sentence, so
  a user read `got 'Own(...) pattern requires Own@(T) type, got i32'`. Two of the four
  printed a statement that was false: an arm naming `Other.Alpha` against a `Shape`
  scrutinee read `match scrutinee must be an enum or integer type, got 'Other'`, and `Other`
  is an enum. CE2048 now carries the SCRUTINEE's rule alone. **CE2107** is an arm or a
  nested pattern that names an enum the value is not, relational, with the scrutinee's type
  in a note; **CE2108** is a nested pattern over a payload that is not an enum; **CE2109**
  is an `Own(...)` pattern over a value that is not an `Own@(T)`. Every slot takes a type
  and only a type.
- **A consumer's type name against a binary library's export is refused, once** (#739). A
  consumer declaring `struct Crate` beside a binary `.slib`'s public `Crate` lost its own
  declaration in silence and then heard CE2027 about a field count it never wrote, plus
  CE2106 about a field it had written correctly. The cause was upstream of the diagnostic:
  the library registry was handed the LIVE struct and enum tables so it could parse manifest
  type strings, and its `update()` overwrote the consumer's type in place -- one call before
  the "a local declaration wins" guard could see the name. It parses against one shared copy
  per build now, and the clash reads a single **CE3011**, at the declaration. No cascade
  follows, because the consumer keeps its own type. The enum twin went from three
  diagnostics to one. A SOURCE `.slib` was measured and is unchanged: CE0004 for a public
  type, CE3011 for a private one.
- **One `??` in `main` warns once** (#743). CW2511 had two emit sites for one rule, and the
  second was at the wrong span: `return Result.Ok(compute()??)` pointed one warning at the
  `??` and the other at the whole `Result.Ok(...)`, which carries no `??` at all. The
  statement-walk copy is gone, and `check_propagation_in_expression` with it.
- **One bad array element is refused once** (#757). CE2013 was printed FOUR times for one
  mismatched element of a fixed-array `let`, and twice in a `from(...)` argument and in a
  `foreach` iterable. The inference side reads the element types and judges none now; the
  validating side is the one speaker, the way the inference side already handled the runs.
  Four positions the report never named -- a `const`, a struct argument, a `return` and a
  `var` initializer -- were printing three or four and answer once as well.
- **The borrow help spells a borrow the way the parser reads it** (#744, #759). Four
  diagnostics told the user to write `&peek x`, and `&peek x` is CE6001 `unexpected token
  '&'`: the `&` was retired when borrow-by-default landed. The CE2006 call-site help, the
  CE2092 function-value help, the CE2411 declared-borrow note and CE2418's own registry text
  all print the bare `peek` / `poke` now. `SUSHI_SPELLING_GATE` holds it: the gate refuses a
  retired borrow spelling in a head, a note and a help alike, beside the interned-name
  pattern it already carried.
- **No argument in the language is numbered from zero** (#746, #758). A foreign call
  reported `argument type mismatch at position 0` where every other call counted from one,
  and `f64.from_bits` did the same. `_validate_external_call_args` also moved out of the
  facade into `externals.py`, where the rest of the FFI signature rules live.
- **A built-in bool method answers the language's bool** (#737). `extend Maybe@(i32)
  is_here() bool: return self.is_some()` crashed the compiler with an LLVM parse error --
  `ret i1` against a function typed `i8`. A `bool` is an `i8` everywhere in Sushi, and the
  built-in emitters for `Maybe`, `Result` and `HashMap` handed back the comparison's raw
  `i1`. `List.is_empty()` was the control that said which side was wrong: its emitter already
  extended, so the same extension on a list was clean. The rule now has one home, and the
  four dispatchers that each wrote a version of it call it -- an `i1` for a condition, an
  `i8` for a value. `HashMap` was broken the same way and no report named it; it is fixed
  too, because leaving it would leave the crash reachable by one more spelling. **This was
  the third internal compiler error a user could reach.**
- **A qualified perk constraint is measured against its binding** (#733). `fn use_it@(T:
  h.Vec)` -- a STRUCT behind an alias, written where a perk belongs -- compiled, linked, ran
  and printed its answer, and the constraint was inert. The bare spelling `@(T: Vec)` has
  always been CE4003, and the qualified path already enforced a REAL perk, so the hole was
  exactly the non-perk one alias out. The constraint checker no longer skips a qualified
  site; it reads the binding's kind, and CE4003 names what the user wrote (`h.Vec`). An
  unbound alias still reads CE2001 first, because the qualifier's own rule runs before this
  one.
- **A binary library's generic types are seeded before the collect pass** (#728). A consumer
  could not extend a generic type that a BINARY `.slib` exports: the collect pass classifies
  an extension target before the library pass had filed those types, so the base name looked
  like nothing. The concrete spelling `extend Crate@(i32) weight()` had been refused with
  CE2001 since #698 and nobody noticed; the template spelling `extend Crate@(T) tag()`
  survived only because the base was never checked. Both work now: a library's generic types
  are seeded beside its perks, before the collect loop, which is where the same problem was
  already solved for a perk contract. A HYBRID `.slib` was measured and behaves like the
  binary one. With the seed in place the template arm takes the base check its concrete twin
  has had since #698, so a target whose base names nothing is one CE2001 at the declaration
  in both spellings. A consumer that declares a generic type name a binary library also
  exports now reads CE0004, the documented one-type-per-program rule, in place of silently
  winning.
- **A diagnostic spells a generic type the way the source does** (#734). `extend List@(i32)
  with Show:` twice in one file answered "type `List<i32>` already implements perk Show",
  with the source line printed directly underneath it. Angle brackets are the compiler's
  INTERNAL identity spelling and a user can neither write them nor read them back, so a
  diagnostic that prints one contradicts the line it points at. Eleven emit sites render
  through `display_type()` now, over six codes and three unrelated families -- CE4002 for a
  duplicate perk implementation, CE2045 for an unknown variant, CE2027, CE2080 and CE2082 for
  a struct's fields, CW5001 for an FFI return, and CE0091 for two stdlib call sites that also
  named the wrong type. The table KEY is untouched: it stays the internal name, because
  `--lib-info` splits it on `"<"` and rendering it would key an array target on the wrong
  name (#393). A new gate refuses the internal spelling in a rendered message, a note and a
  help alike; it is armed by `SUSHI_SPELLING_GATE` and the test runners arm it, because a
  cosmetic fault is never worth a user-facing crash. Measured over 1007 error fixtures and
  2048 diagnostic lines: zero trips.
- **A lambda's body shape is read from the body** (#711). `Lambda` carried both a
  `Union[Expr, Block]` body and an `is_block_body` flag that described it, so the two could
  disagree and nothing said they could not. The flag is retired: a block body is a `Block`,
  which is the same question, and the lifter narrows on it. `Lambda.resolved_type` is typed
  as the function type every reader already assumed, which took the lifting pass from 27 type
  errors to one.
- **A qualified perk constraint carets the name the user wrote** (#729). `@(T: nope.Loud)`
  put the CE2001 caret on `T`, the one name in that constraint the user cannot change. #706
  moved CE4011, CE3010, CE4003 and CE2001 onto the constraint's own span, but this reader
  was not on that seam: it walked the declarations itself and re-implemented the zip over
  the names and the qualifiers, which made it a FOURTH reader of a fact that has one walk.
  It reads `signature_constraints()` now, so it moved with the rest. One diagnostic goes
  with the move: `perk Quiet@(T: nope.Loud):` answered CE4010 and CE2001 together, and
  answers CE4010 alone now -- the same as the bare `perk Quiet@(T: Nope):` always did,
  because CE4010 refuses the declaration whole.
- **A generic called with the calling unit's own private type compiles** (#725). `use
  "gen"` and then `first_of(Point(1), Point(2))` on a plain `struct Point` answered CE3005
  twice, with the caret on the TEMPLATE in the other unit, and exit 2 -- and private is the
  DEFAULT for a struct, so this is what an ordinary two-unit program looks like. A
  monomorphized copy is parked in the unit that DECLARES the template, which it must, so the
  copy's body was validated as that unit's and the fence asked whether that unit may name
  the caller's type. It no longer reads a synthesized body, the guard its sibling
  `reject_out_of_scope_type` already carried. Nothing is lost: the type argument came from
  the CALL SITE, and a unit that cannot name the type is still refused at its own call.
- **A chained `.clone()` on a `Maybe` works** (#721). `a.get(0).clone().realise(...)` read
  `CE2515: 'clone' is not a method of 'Maybe@(Cell)' -- the call before it returns a channel
  that is still unhandled`. A `Maybe` carries no channel, so the reason was false and no
  `??` could have helped. `Maybe@(Cell)` HAS `clone`; the lookup missed because the instance
  carried no derived clone, and the "no such method" path then fell through to the channel
  explanation. The bound spelling always worked, which is what pinned it to the chain.
  CE2515's own rule is unchanged and still answers a real unhandled channel.
- **A cycle through a generic instance carries a location and its written spelling** (#700).
  `recursive type 'Box<i32>' has infinite size: Box<i32> refers to Box<i32>` printed the
  file name alone -- no line, no caret -- and showed the internal `<...>` name. The
  monomorphizer stamps the TEMPLATE's span and file on an instance now, because an instance
  has no source of its own, and the report renders the name and every chain hop through
  `display_type_name`. It reads `Box@(i32)` with the caret under `struct Box@(T):`. A MIXED
  cycle is still reported at the first STRUCT, because the walk's roots are every struct and
  then every enum; that is recorded where the walk is and pinned by a fixture.
- **A constraint that names no perk answers CE4003 whether or not the function is called**
  (#703). `fn need@(T: Nothing)(T x) u64:` read CE4006 "type i32 does not implement perk
  Nothing" when it was called -- naming a perk that does not exist -- and CE4003 when it was
  not. The constraint validator asks whether the perk EXISTS before it asks who implements
  it, so the instantiation can no longer answer first. One fault, one code, both ways.
- **A perk a library declares privately reads CE3011** (#705). A consumer declaring
  `perk Quiet:` beside a library's private one heard CE4001 "duplicate perk definition",
  with a note into a file the visibility rules say it cannot see. A private library STRUCT
  of the same shape already answered CE3011, and the perk follows the type's rule now. The
  substance is unchanged -- one perk name per program, as one type name per program --
  and CE4001 keeps the case it was written for, two declarations the consumer CAN see.
- **CE4011 and CE3010 caret the perk name** (#706). Both put the caret under the type
  PARAMETER, because a `BoundedTypeParam` stored its constraints as bare strings with no
  span each, so two constraints on one parameter got one location twice. Each constraint
  carries its own span now, index-aligned with the names the way the namespaces already
  were, and the type parameter stays the fallback for a constraint the source did not write.
  One seam, so CE4003 and CE2001 moved with them. No grammar change was needed.
- **An alias collision cannot render a note with no location** (#714). `_names_declared_by`
  was typed `Dict[str, Span]` and stored `name_span or loc`, so a span-less declaration
  would have given CE3013 a note with no `file:line:col` -- the shape a relational
  diagnostic must never take. It is typed honestly now, and a missing span gives a `help`
  instead of a located `note`, which is what the `unsafe external` arm beside it already
  did.
- **Arithmetic reads its operands, and a readable zero divisor is refused in a body**
  (#709). The typecheck pass asked nothing about an operand of `+ - * / %` or of the unary
  minus, so everything reached the backend: a `bool` or an unhandled `Result` / `Maybe`
  beside a number became a CE0000 out of `emit_arithmetic`, a `string`, a struct, an enum
  or an array operand failed the LLVM IR parse with the same code, and `-true` compiled
  and printed `true`. One rule answers the whole group now -- **CE2518**, pointed at the
  first operand that is not a number, and it names `??`, `.realise(default)` and `match`
  when that operand is a wrapper. `+` with a `string` operand stays CE2509, the one
  carve-out, and a mixed numeric pair stays CE2510. A divisor the compiler can read and
  that holds zero is **CE0112** in a body exactly as in a constant -- a literal, a
  constant and a fold alike, where `10 / 0` used to emit `sdiv i32 1, 0` and print
  whatever the optimizer left behind. CE0112 no longer says "in constant expression",
  because it now answers in both positions. A computed divisor is untouched.
- **A compiled library that calls into a compiled dependency builds** (#645). A `--lib-kind
  binary` or `hybrid` build whose unit called a function of a loaded BINARY `.slib` was
  CE0000 -- `KeyError: 'unknown function'` out of the call dispatcher, exit 2, no library
  written. The front-end hand-off carries the resolver, the registry and the shipped perk
  implementations now: the program path took them as arguments and the library path took
  none, so no prototype was declared for the dependency's symbols. A method whose perk
  implementation the dependency ships was the same fault in a second position, and read
  CE0024 from the same guard. A `source` build escaped because it compiles no bitcode.
- **A generic instance at the caller's private type is not a leak** (#702). A public
  generic instantiated at the calling unit's own private struct answered CE3009, with the
  caret on the `use` line for a library template. The leak fence reads the WRITTEN
  declarations alone now, through the `is_written` predicate: a monomorphized instance
  promises nothing, no unit can name it, and the template it was cut from is fenced where
  it is written. The `ptr` quarantine keeps reading both, because the instance is the one
  position where a quarantined pointer in a public signature can be seen. The fault was
  wider than the `.slib` path: a public generic declared in the SAME unit and instantiated
  at that unit's private type read the same three CE3009s.
- **A `let` reference through an alias reads the borrow rule** (#712). `use "other" as o`
  and then `let poke i32 r = o.ALIAS_CONST` answered `CE0056 cannot determine type for
  variable: o`, with no location, and called the namespace a variable. The walk down a
  member chain stopped at the leading name; it stops one step above the alias now and
  hands back the member plus the unit it is written in, so the same seam answers that the
  bare and the argument spellings already read.
- **One constant fault gets one diagnostic** (#710). `const i32 X = missing` answered
  CE1002 "assignment to undeclared variable" from the evaluator, which is the wrong words
  for a READ, beside the scope pass's CE1001 at the same token. The evaluator is silent on
  a name that reaches nothing now: the pass owns what kind of name it is and answers
  CE1001, or CE2105 for a type. A cycle gets one CE0109 and not one per member -- the SET
  of declarations in the loop is the cycle, which is how the `finite-types` pass tells one
  type cycle from the next.
- **The entrypoint pass holds main's whole rule** (#674). The rule had three homes: the
  pipeline asked whether `main` exists (CE3007) and whether a `--lib` build declares one
  (CE3501), the collect pass asked whether it returns an integer (CE0106), and the pass
  NAMED for the rule set one bool and checked nothing. The four checks run in the pass now,
  in that order, and the pass reads the one `is_integer_type` predicate where the collect
  pass spelled the set inline. CE3007 reaches the reporter during the analysis, one step
  earlier than before, and it no longer fires a second time on a build whose compilation
  order cannot be resolved -- that build reports its own fault. The caller-less single-file
  twin is deleted, and `check()` no longer takes the program it ignored.
- **A merged symbol table could answer with a record the collect pass had replaced**
  (#672). The analyzer merged the collector's tables into a second set once per unit, and
  every merge arm was first-wins while the collect pass OVERWRITES in two places: an
  extension method of one name, and a consumer's `extend X with P` over a library's. So
  the merged table could hold what the first unit's merge saw where the collector held the
  current record. There is now one set of tables, which the two cannot disagree about.
- **A struct field of function type kept an unresolved name** (#678). The resolve pass had
  its own four-arm resolver with no `FunctionType` arm and no cycle guard, so `fn(Node) ->
  i32` in a field kept `UnknownType("Node")` where every other reader had the table entry.
  Two spellings of one interned name is the hazard the intern seam exists to prevent.
- **An `Own@(T)` pattern was refused and bound by two tests that disagreed** (#680). The
  typecheck pass read the payload twice -- once to refuse a pattern, once to bind its
  names -- and the first accepted any struct while the second matched the interned prefix.
  Both read the pointer FIELD now, never the name. The two CE2048 texts, "Invalid Own@(T)
  type arguments" and "Invalid Own@(T) type structure", are one text: a reader cannot tell
  the two apart and the fault is the same.
- **A borrow of a constant is refused by one gate, and the gate asks what the name means
  HERE** (#685). A `poke self` method call on a unit `var` was refused, and one on a
  constant was permitted, when another unit declared a private name that agreed: the
  check read a program-wide, first-wins view of the constant table, and the permitted
  program wrote read-only memory. A write into a constant through an indexed assignment
  read the same view (CE2096). A `poke` PATTERN binding into a constant
  (`match TONE: Shade.Dim(poke r) -> r := r + 1`) was checked by nothing and is CE2400 now.
  A borrow behind a `use ... as` alias is reported once; a call argument was walked twice.
  The seam is `reject_borrow_of_constant` in `semantics/constant_borrow.py`, with a matrix
  gate; a `peek`/`poke` argument, a `let peek`/`let poke`, a `poke self` call, a `poke`
  pattern binding and a `poke` foreach item all ask it, and an index borrow stays CE2404.
- **A bare name in an extension target's argument position is classified by one
  predicate on every path** (#653). A declared generic's name
  (`extend Box@(Cage) with Show`) and a perk name (`extend Box@(Show) g()`,
  `extend Show[] g()`) constrain now, where one of the two collectors read the name as a
  fresh type parameter that shadowed the declaration: the implementation applied to
  every `Box`, and the extension compiled and ran. The `known_types` view the perk
  collector read is gone with it (#690).
- **A constant's operator diagnostic carets the expression, not the declaration** (#682).
  A bitwise, shift, logical, comparison, string `+`, unary, cast, index, name or call
  fault at the top of a `const` initializer was reported under the whole line; it sits on
  the node now, as a body's does, and CE2509 in a constant carries the help line the body
  path gives.
- **The smallest signed value `% -1` is refused** (#681). The remainder overflows where the
  quotient does; the evaluator answered 0 where LLVM calls the `srem` undefined and x86
  traps. It reads CE2077 now, like `/ -1`, in a constant and in a body.
- **A lifted-lambda name clash reports itself** (#687). The lambda lifter's registration
  guard raised a bare `RuntimeError`, which reached the user as CE0000 with no
  explanation. It is **CE0137** now, whose text names the function and whose `doc`
  carries the #402 aliasing it guards against.
- **A member read on a `Maybe@(T)` printed the enum tag** (#666). `pts.get(0).x`
  compiled clean and answered 0 where the element held 11. The read reached the back
  end, which unwrapped the receiver to its payload struct and read field 0 -- the tag --
  and no pass said anything about it. `tests/array/test_struct_array.sushi` had frozen
  the wrong number in an `EXPECT_STDOUT_EXACT`.

  #661 gave every fieldless receiver a located CE2106 and left the ENUM receiver alone,
  because the answer was a scope decision. It is settled now: an enum carries variants,
  not fields, so every name behind an enum value's dot is **CE2106**, at the read. A
  `Result@(T, E)` and a `Maybe@(T)` are ordinary interned enums and read the same rule;
  the help says to take the value first, with `??`, `.realise(default)` or `match`, and
  a user enum is told to read a payload with `match`. There is no implicit unwrap: no
  other wrapper in the language has one, it reads against the rule that a condition is a
  bool and nothing else (#522/#532), and the `None` arm has no answer.

  The refusal also closes the three tier-1 codes the read used to reach: CE0031 off a
  name, CE0029 through a wrapper the back end had already unwrapped, CE0067 off a call.
  Each rendered with no file, no line and no caret, under the note that says the fault is
  a bug in Sushi and not in your program.

- **A type name where a value belongs reached the emitter and blamed the compiler**
  (#600). `let i32 x = Color`, with `Color` an enum of the program, passed all eighteen
  semantic passes and died in the LLVM emitter as CE0055, "unknown variable or
  constant", under the note that says the fault is a bug in Sushi and not in your
  program: no file, no line, no caret, and the blame on the wrong person. A STRUCT name
  in the same place got as far as CE1001, "use of undeclared identifier", about a type
  that IS declared -- the answer CE2102 already retired for the receiver position, on the
  grounds that the fault is the POSITION and not the name.

  The cause was two ladders. `docs/design/unit-namespaces.md` section 8 gives a bare name
  one ordered walk over the KINDS it can reach, and the scope pass and the typecheck pass
  each carried their own copy of it. Neither had a rung for a type name: to the scope
  pass it was "not a variable, so not my fault", and to the typecheck pass it was "no
  type to infer". The order lives in one module now (`semantics/name_ladder.py`), each
  pass answers one question per rung with its own unit-scoped lookups, and the type rung
  answers **CE2105**, `'Color' is a type, not a value`, with a location and the spelling
  that IS a value: `Color.Red` for an enum, `Point(...)` for a struct.

  One ladder means one answer in every position: an initializer, an interpolation hole, a
  `return`, an argument, an operand, an index, and a borrow -- where an enum name used to
  read CE2400 and a struct name CE1001 -- for all four kinds of type name (a struct, an
  enum, and either one's generic form). A struct's dot in a MEMBER position (`Point.x`)
  is a value position too and joins them; it used to reach the emitter as CE0056. Every
  WRITTEN-name position is untouched: an annotation, a constraint, a variant
  construction, a static call and a match arm all still take the type name, and a local
  named after a type still wins over it (#296).
- **A `foreach` with a bare user type in the item position stopped the compiler** (#595).
  `foreach(Point p in ps.iter())` answered CE0002 -- an internal error, for a program the
  reference documents -- while `foreach(i32 p in ...)`, `foreach(Maybe@(i32) m in ...)`
  and the qualified `foreach(geo.Point p in ...)` all compiled. `TYPE_NODE_NAMES`, the set
  that answers "is this child a written type", did not hold `name_t`, and `name_t` is what
  the grammar makes of a bare name. Seventeen readers asked that question: sixteen added
  the missing member by hand, in five different spellings, and the `foreach` reader used
  the set alone. The set now holds every alias the grammar's `?type` and `?atom_type` rules
  make, and `is_type_node()` is its ONE reader, so a reader cannot forget a member again.
- **A library exported the declarations of every module and library it imported** (#594).
  A `use <io/fs>` injects the bundled module as an ordinary compilation unit, and a
  `use <lib/other>` over a source library injects its units the same way, so both reached
  the manifest generator beside the library's own files. A library that declared one
  function shipped eleven, plus the structs and the perks of `<io/fs>`, `<io/path>` and
  `<io/contracts>`, and a consumer that imported the same module read a second definition
  of each name -- CE4001 against the STDLIB source, for a program that named none of it.
  The `units` index and the source section filtered them; the six extractors did not.
  `own_units` now reads `Unit.provenance`, the field that already answers "did the author
  write this unit", so one predicate covers a bundled module and an imported library
  alike and every index of the declared API reads it. `dependencies` keeps the transitive
  set: it says what a consumer's build must be able to provide, not what the library
  declares.

  The bitcode was the other half, and it predates the source-stdlib modules: a compiled
  library links every stdlib module it imports into its own bitcode, so a MULTI-UNIT
  consumer of the same module read duplicate symbols from `ld` -- 39 for a library over
  `<collections/strings>` alone, 90 for one over `<io/fs>`. The monolithic consumer path
  never showed it, because `TwoPhaseLinker` resolves a duplicate by symbol source. A
  compiled library stays SELF-CONTAINED, so the copy is weakened rather than dropped:
  `weak_odr` on every definition a foreign unit contributed and on every symbol a stdlib
  `.bc` brought in (`backend/library_linkage.py`), the answer the perk-impl seam and the
  monomorphized extensions already take. `ld` keeps one copy, a consumer's own strong
  definition wins, and a consumer that imports none of the module still links.
- **`List@(T).debug()` stopped the compiler on the second call, and read a string past
  its end** (#592). The format-string global was made inside an `except KeyError`, and
  the pointer into it was made there too: the first call took the branch, the second
  call found the global, skipped the branch and read a name that was never bound. The
  compiler stopped with CE0000. A string element printed through `"%s"`, and a Sushi
  string is a fat pointer with no terminator, so the write ran on to the next zero byte
  and a two-element list read `[0] "onetwo"`.

  The cause is that `emit_debug_print_value` existed TWICE -- one copy for `List@(T)`,
  one for `HashMap@(K, V)` -- and the copies had drifted. Both are gone. One
  `emit_debug_value` in `backend/generics/debug_output.py` writes every element now, and
  it renders through the writer `print` and `println` use, so the last route to
  descriptor 1 outside `emit_console_write` is closed. Three more faults went with the
  copies: a `List@(i8)` element widened without its sign, so -3 printed as 253; a
  `List@(u8)` element had no branch at all and printed `<value>`; and a HashMap key or
  value of any type outside i32, string and bool printed `<value>`, where a List printed
  the number. A float now reads as `println` writes it -- `3.14159`, not `3.141590`.
- **A binding cannot be rebound, and the rebind that was legal double-freed** (#590). A
  `match` or `foreach` binding is a read-only view: a write THROUGH it has been CE2414
  since #253, and a write to the whole NAME passed every gate. `Box.Full(s) -> s :=
  "rebound"` compiled and the program aborted, because the compiled binding is a SHALLOW
  copy -- the store frees what sits in the slot, and what sits in the slot is a payload the
  scrutinee still owns. The same held for a `foreach` binding, for a `let` bound from a
  field read or an index (CE2426), and one rebind LAUNDERED the binding: `reinitialize()`
  cleared `is_borrowed_binding` and `is_let_borrow`, so a field write that was refused on
  one line passed on the next. The gate now answers two POSITIONS -- a write through the
  name, and a rebind of it -- and the position is one field on the existing table row
  (`refuses_a_rebind`) rather than a second check beside it, which is what the retired
  hand-rolled CE2408 was. The split is a rule, not a list: **a name with storage of its own
  may be rebound** (a local, a unit variable, and a parameter, a borrow parameter included,
  whose slot is the callee's own), **a name that views another value's storage may not**
  (CE2414 a binding, CE2426 a `let`-borrow, CE2408 a `peek` reference). `reinitialize()`
  keeps the three storage facts and clears only the value facts.

  This RETRACTS the allowance in `docs/design/borrowing.md` mechanism 4 and
  `ownership-conventions.md` S8 -- that `n := 99` re-initializes a local, the Rust `Some(mut
  n) => n = 99` shape. Rust's binding either moves the payload out or is a reference; a bare
  Sushi binding is neither, and the modes added since #253 spell both intents already. Three
  escapes, all of them one keyword: `poke` to write through to the owner, `nom` to take the
  payload where the match owns its scrutinee, `.clone()` for a value of your own -- and a
  plain `let` off the binding borrows again, so the copy has to be asked for. CE2414 and
  CE2426 now read "cannot write to", which covers both positions.
- **A loop no longer grows the stack frame on every pass** (#589). A `foreach` inside
  another loop, and a `HashMap.get` in one, stopped with a segmentation fault after a few
  hundred thousand passes: the backend made the stack slot where the loop stood, so the
  slot was made again on every pass and LLVM releases a frame only at the return. It was
  not an optimizer question -- `mem2reg` and SROA promote a slot in the ENTRY block alone,
  so the fault was the same at `--opt none`, at the default and at `O2`. Every stack slot
  now comes from one seam, `entry_alloca` in `backend/memory/allocas.py`, which finds the
  entry block from the BUILDER rather than from a field the caller keeps in step -- 164
  sites across the backend and the generated standard library, where five had the rule and
  the rest wrote it out by hand. Two gates hold the line:
  `tests/unit/test_allocas_are_in_the_entry_block.py` reads the SOURCE for a call that
  bypasses the seam, and the emitted IR for a slot outside an entry block. The compiler
  stops carrying `entry_block`, `alloca_builder` and `entry_branch`, and CE0011 and CE0012
  go with them.
- **A named argument is refused where it names nothing.** `p.shifted(dx: 5)` compiled and
  the compiler read the arguments by position, so `p.moved(dy: 5)` against
  `(i32 dx, i32 dy)` wrote the wrong slot on a program the compiler accepted (#563). A
  name in an argument list names a FIELD, and a struct construction is the only
  declaration that gives a name to each position, so every other callee answers CE6104: a
  function, a method, a built-in method, a stdlib function, a generic function, an
  indirect call through a function value, an enum variant and a call behind a `use ... as`
  alias. The rule is read once, after the call is validated, because only then is the
  callee known -- a struct construction SPENDS its names, and names still on the node
  belong to a callee with no field names to match. The AST builder dropped a method call's
  names entirely; it carries them now, to be refused.
- **A `match` arm's inline body takes a rebind.** `Maybe.Some(v) -> kept := v` was
  CE6001 "unexpected token ':='" while the same line under an indented arm compiled: the
  inline body accepted a call, a `print`, a `return`, a `break`, a `continue` and a bare
  expression, and a rebind is none of those (#552). It takes one now, so
  `Result.Ok(nom rows) -> kept := rows` -- a move out of a temporary the match owns --
  is a one-line arm. The target is any place a rebind takes: a name, a field, an array
  slot. A `let` still needs the block form.
- **An unhandled `Result` in a `let` answers CE2505, once.** The general CE2002 ("type
  mismatch: cannot assign X to Y") was asked first and names no fix, so a call
  right-hand side printed both codes at one location and a channel method
  (`let i32 x = c.read_one()`) printed only the unhelpful one (#535). The Result
  question is asked before the compatibility question now, and it reads every
  right-hand side the same way: a `Result` constructor, a call, an extension or perk
  method with an unhandled `| E` channel. The exclusion that skipped every method call
  is gone -- `.realise()` and `.clone()` answer the UNWRAPPED type, so neither ever
  reaches the diagnostic. Ruling 5's assignment row in
  `docs/design/ufcs-combinators.md` was already CE2505; the compiler agrees with it.
- **A generic call's result is inferable as a generic function's argument.** The
  typecheck pass types a call through the callee's concrete signature, and a generic
  callee has none until its instance is built, so `show_it(wrap(nom "towel").realise(Box("none")))`
  was CE2060 "cannot infer type arguments" while the same value bound by a `let` or a
  `match` arm inferred (#556). A generic call is typed from its SUBSTITUTED signature
  now -- one derivation, shared with the instantiate pass, which already read it for a
  `match` scrutinee -- so `.realise()`, `??` and any method chained on a generic call
  carry a type into the outer call site. A `Result` whose payload names an instance the
  monomorphize pass has not built yet is handed back and kept OUT of the enum table,
  beside the abstract-payload rule, so an early answer cannot park an unresolved
  payload under a name whose resolved form arrives later.
- **A local or a constant named `PI`, `E` or `TAU` is what it says.** The three math
  constants were asked before every local and every constant, in the scope pass, the
  inference visitor and the back end, so `let i32 PI = 3` printed 3.14159 and a unit's
  own `const f64 E = 1.5` read as 2.71828, with no `use <math>` needed (#560). A stdlib
  constant is a name the module brings now, at the rung of the name ladder a flat import
  occupies: a unit that did not import `<math>` has no `PI` (CE1001), a unit's own
  declaration wins, `use <math> as m` keeps them behind the dot, and a `const`
  initializer folds `PI / 2.0`. The registry constant carries its value, and one
  scope-aware lookup answers every reader.
- **A constant reaches another unit.** A `const` initializer could not name another
  unit's constant (CE1002), a qualified constant, constructor or variant (CE0108), or a
  qualified type (CE2001 with a help line naming an import the unit already had) (#561).
  All of it works now, flat and behind an alias: `const sh.Shape SMALL = sh.UNIT`,
  `const i32 D = sh.SIZE * 2`, `const sh.Point O = sh.Point(y: 0, x: 0)`,
  `const sh.Shape T = sh.Shape.Circle(2)`, and a `var` initializer alike. A private
  constant is CE3005 as in a body, a call behind the alias stays CE0108, and the other
  unit's initializer is folded in its own scope, so a name inside it never reads as this
  unit's. Two declarations of one name are two constants and no longer a false cycle
  (CE0109). A named struct construction behind an alias used to land positionally in a
  body too, because the builder dropped the names on the method-call parse; it keeps them.
- **A generic enum's constructor works behind an alias.** `slot.Slot.Filled("x")` with
  `use "slot" as slot` reached the backend as a CE0113 compiler bug -- "semantic
  analysis should have set resolved_enum_type" -- and so did the bare `slot.Slot.Empty`.
  Propagation stamps a generic enum's constructor with the instantiation its position
  declares, and it read the receiver as a bare name only; the fold that turns the alias
  into `Slot` runs later, during validation. Propagation now reads the enum's name
  through the alias for itself, so both qualified spellings take the type of a `let`, a
  return, a struct argument, a call argument and a rebind exactly as the bare ones do.
  Found under #545.
- **A late instantiation gets its generic-target templates.** A type named only inside a
  generic body -- `let Box@(T) b` in `outer@(T)`, or the return of a generic it calls --
  exists only once that body is substituted, after the extension and perk-implementation
  copies were cut, so `b.show()` and `b.label()` were CE2008 on a `Box@(string)` that
  plainly existed (found under #555). Three gaps in the same path closed with it: a copy's
  body walk bound no `let` local, so a generic called with one was never collected
  (CE2061); a `let` annotation's instantiation lived in the substitutor's cache and was
  never interned (CE2008 on the type itself); and a `@(S: Show)` constraint on a late type
  depended on the order the copies were cut in. Every instantiation the tables hold with
  no copy yet is cut after the functions, to a fixpoint, and the constraint check reads
  the templates beside the registered copies.
- **A generic call's substituted signature reaches the instantiation collector.**
  `match buf_reader(nom f, 4096): Result.Ok(nom r) -> r.into_inner()` was CE2008
  "undefined function" while the `let BufReader@(File) r = ...` form compiled (#549), and
  `wrap(nom "x").show()` over `fn wrap@(T)(nom T v) Box@(T)` with `extend Box@(T) with
  Show` was the same CE2008 (#555). The instantiate pass recorded a generic call's
  `Result` wrapper and nothing else, through a substitution that rewrote a top-level type
  parameter and left `Box@(T)` untouched -- so an instantiation named only by a generic's
  return or parameter never reached the set the generic-target extension and
  perk-implementation copies are cut from. The pass now walks the whole substituted
  signature, and a `match` over a generic call types its arm bindings from it (the
  typecheck pass's inferrer has no monomorphized copy to read yet), so a generic called
  with such a binding is collected too.
- **A bare `Maybe.None` on a generic enum constructs the value.** A payload-free variant
  spelled without parentheses parses as a field read on the type name, and only the
  parenthesized spelling reached the typecheck pass. On a MONOMORPHIZED generic enum
  the bare spelling then carried no type -- the borrow pass looked `Maybe` up by its
  bare name where the table holds `Maybe<string>`, read the initializer as a borrow, and
  moving the binding was CE2411 (#545); a program that never moved it reached the
  backend and was a CE0056 internal error. The hole was wider than the report: a bare
  variant of a PLAIN enum skipped the variant check, so `Shape.Nope` compiled. The bare
  spelling now takes the same path as `Maybe.None()`: propagation stamps the interned
  instance on it, validation checks the variant (CE2045), and the borrow pass and the
  backend read the stamp. Every position that hands a value its type is covered -- a
  `let`, a `return`, a constructor argument, a call argument, a rebind.
- **An empty `from([])` takes its element type from the position, everywhere.** As a
  `.realise()` default and as a bare extension's `return` it reached the backend with no
  element type and was CE0000, a compiler crash on ordinary syntax (#544). Three
  positions -- a `let`, a `Result.Ok` payload, a struct argument -- worked only because
  each derived the element type for itself in the backend. The typecheck pass now stamps
  the position's `T[]` on the `from([])` node, exactly as it does for `new()`, and the
  one emitter reads it; the payload and struct derivations are gone. A `.realise(from([]))`
  over a `Result@(u8[], E)` or a `Maybe@(T[])`, `return from([])` in a bare or a channel
  extension, and `count(from([]))` against a `u8[]` parameter all compile and run.
- **A generic-target perk implementation travels through a binary `.slib`.**
  `extend Box@(T) with Show` is a template, and the manifest walked the monomorphized
  copies and exported it nowhere -- and a perk shipped only when a generic constraint
  named it, so a public contract with a concrete implementation was invisible too
  (#543). Every public perk now ships, the template ships as source in a new
  `generic_perk_impls` record (templates schema 6; a schema-5 library is refused with
  CE3512 and must be rebuilt), the consumer files it through the collect pass's own
  perk collector and cuts one copy per instantiation, for the library's own
  `Box@(i32)` and for a `Box@(string)` the bitcode never saw alike. The library's
  copies stay out of `perk_impls`: a copy's source slice is the template's. Under the
  same issue, a binary library's function SIGNATURES are now read for instantiations:
  `fn make_box(i32 v) Box@(i32)` is a manifest record no unit walk sees, so `Box<i32>`
  was never interned and the backend answered CE0020 for any consumer of it, perk or
  no perk.
- **A binary `.slib` keeps a function's error channel.** The manifest wrote
  `error_type` beside `return_type` and the consumer never read it: two `FuncSig`
  builders read the return alone, so `fn risky(i32 x) i32 | MyErr` was typed
  `Result@(i32, StdError)` at every consumer and `risky(4)??` inside a `| MyErr`
  function was CE2511 (#541). The registry's `_parse_functions` is now the one reader
  of a manifest signature and reads the channel; the analyzer's and the backend's
  fallback builders are gone. The typecheck pass and the backend derive a call's
  `Result` from a signature through one function, `signature_result_arms`, so an
  explicit `Result@(i32, MyErr)` return is not wrapped again on the binary path either
  -- it used to arrive as `Result@(Result@(i32, MyErr), StdError)`. A manifest type
  string that names an instantiation the consumer has not interned (`Box<i32>`,
  `Result<i32, MyErr>`) now reads back as the generic reference it was written from.
- **`??` over a named `Result` or `Maybe` local spends it.** `let Result@(string, E) r =
  make()` then `let string got = r??` gave `got` the buffer and left `r` registered to
  free it as well: one buffer, two frees, and the printed value was garbage (#548). The
  unwrap moves the payload out of its wrapper, so `??` is now a consuming position of its
  own (`ConsumingUse.TRY`): a wrapper the function owns is marked moved at the `??`,
  before the propagation path's cleanup -- the Err arm travels too -- and a later mention
  of it is CE2405. A wrapper that owns nothing stays usable; a BORROWED wrapper (a
  parameter, a binding) is read through, so the `let` binds a borrow and consuming it is
  CE2411. The `foreach` `??` binder is the same rule: a protocol iterator's item is a
  value the iteration owns, the generated `let T x = <item>??` spends it through the
  ownership seam, the body may hand a protocol item away, and the backend's no-owner
  special case for the item is gone. Design record: `docs/design/borrow-model.md` §10d.
- **An interpolated string in an argument position has exactly one owner.** An
  interpolation always builds a fresh buffer, and in argument position no binding names
  it, so who frees it is the compiler's decision. Two seams were each making that
  decision alone, and which one fired depended on whether an enclosing `println(...)`
  had a temp frame open: inside one, the #141 registry claimed every buffer the
  interpolation built, including a buffer built for a NESTED call's argument that the
  call site had already given an owner — two frees, and `println(look("{tail}!"))`
  aborted with exit 133 on a HashMap key, a declared borrow parameter and a `nom`
  parameter alike. Outside one, nothing claimed it: `own_temporary` reads the argument's
  type and `infer_expr_semantic_type` had no answer for an interpolation, so a stdlib
  call marshalling a C string freed the marshalled copy and leaked the string it copied
  from. An interpolation now emits inside a frame of its OWN — it frees each intermediate
  as the next concat copies its bytes, an early exit out of a later part still frees what
  the earlier ones built (#295), and the RESULT belongs to the position it lands in.
- **A bool prints as a word wherever it is printed.** #514 moved the interpolation hole
  to `true`/`false` and left `println(flag)` on `%d`, so the two spellings disagreed
  about one value; both go through the bool formatter now. A hole holding a plain
  function call was a second half of the same defect: the typecheck pass stamped its
  return type on a method call but not on a plain one, so `{exists(p)}` and
  `{not exists(p)}` fell back to the integer rendering and printed `1` and `0`. Every
  call carries the stamp now, which also gives the backend a truthful answer for the
  signedness of a call result.
- **An `<io/files>` failure names its reason.** Every utility function used to
  return a zeroed Err payload, which reads as `FileError.NotFound` whatever
  happened; errno is now read and mapped, so `mkdir` on an existing path answers
  `AlreadyExists` and `rmdir` on a full directory stops claiming NotFound. The
  mapping table is shared with `open()` and takes the platform value for
  `ENAMETOOLONG`/`ELOOP`, which also corrects `open()`'s mapping on Linux.
- **The stat offsets know the architecture.** `st_mode` sits at 16 on glibc
  aarch64, not 24, so `is_file`/`is_dir` read `st_uid` in an arm64 Linux
  container; the offsets are keyed on (os, arch) now and probe-verified. On
  macOS x86_64 the bare `stat` symbol is the legacy 32-bit-inode layout, so
  `stat`, `lstat` and `readdir` select their `$INODE64` names there.
- **Two bundled source modules can share one program.** The compiler-emitted
  string helpers (`llvm_strlen`, `llvm_string_is_empty`, `llvm_strcmp`) carried
  external linkage in every unit that needed them, so the second source-stdlib
  unit collided at link; the bodies are `linkonce_odr` now.
- **A generic function's error channel survives the call.** `fn f@(T)(T v) i32 |
  IoError` was typed `Result@(i32, StdError)` at the call site, so `??` answered
  CE2511 (#538).
- **A generic called inside a `match` arm is instantiated.** It used to be CE2061
  (#539).
- **A local named `open` is credited with its uses.** The scope pass exempted four
  names before the local-wins check, so `let i32 open = 4` warned CW1001 on a
  variable the program reads (#536). The exemption went with the keywords.
- **Monomorphization keeps a receiver's mode.** A `poke self` method on a generic
  target was copied without its mode, twice over -- #253's shape on a generic target.

- **The dead code in the backend, the packager and the internals is deleted** (#916): two
  modules, about forty functions, methods and constants, three attributes that were written and
  never read, one unused parameter, and the second-round orphans the deletion left. The program
  IR and the stdlib bitcode are identical.
- **A gate refuses new dead code** (#918). `tests/unit/test_no_dead_code.py` runs `vulture` over
  `sushi_lang/` with one whitelist of the names that live by a reflective path (each with its
  reason; the five platform ABI constants by name) and a ratchet that may only get shorter.
  `vulture` is in the `dev` extras; a missing `vulture` fails the gate, it never skips.
- **Every stdlib extern goes through `declare_extern`** (#911). The last nine files with
  hand-written declarations moved onto the accessor, the gate's ratchet is gone, and the gate
  also refuses a declaration written beside a definition. The IR is byte-identical.
- **The dead code in the semantic analysis is deleted** (#917): the four test-only template
  deserializers and `_reconcile_type_params` (by ruling), two scope helpers, two registry
  helpers, three AST fields with no reader, and `NOT_A_VALUE`. The program IR is identical.
- **One accessor for a stdlib extern declaration** (#910). `declare_extern` in
  `libc_declarations.py` replaces the hand-written guard-and-declare shape in the libc module and
  the POSIX platform modules; a gate refuses a new hand declaration and ratchets the rest down.
  Two duplicate declarations (`strlen`, `isatty`) are gone. The IR is byte-identical.
- **The stdlib builder is one table** (#912). The nine `build_*` functions are one row each in
  `STDLIB_BITCODE_UNITS`; `build_all` is one loop. The bitcode is byte-identical.
- **One errno-to-tag emitter** (#913), `errno_tags.py`, for the file and the network error
  families; the `io/files/results.py` re-export shim is gone.
- **The line reader helpers take one frame** (#914) instead of 15 and 17 positional parameters.
  The design prose of the descriptor layer moved to `docs/design/stdlib-syscall-layer.md`.
- **One string search skeleton** (#909). `contains`, `find`, `count` and `find_last` were four
  copies of one byte loop; they are one emitter with hooks now. `count("")` stays `0`. The IR is
  byte-identical.
- **One forwarder for the libc math functions** (#906). `asin`, `acos`, `atan` and `atan2` go
  through `_forward_f64`, as `sinh`, `cosh`, `tanh` and `hypot` do. The IR is byte-identical.
- **The stdlib registry reads the signature rows** (#908). The hand-shaped `common_names` table,
  the per-module special case and the reflective wrapper lookup are gone; a gate checks that every
  generated `sushi_*` function has a row.
- **The dead code in the stdlib generators is deleted** (#915). 13 unused libc declarations, the
  array-type matchers, the whole `type_converters` module, the unused type getters and IR
  builders, three string intrinsic declarations and `build.create_module`: 444 lines. The
  generated IR and the built bitcode are byte-identical.
- **One semantic reader of the `Drop` set** (#791, row 1). `semantics/drop_set.py:drop_type_names`
  serves the typecheck and the borrow pass; the gate holds one reader per layer.
- **One seam computes a `T[]` descriptor field address** (#878). The `LLVMTypeSystem` trio is
  gone; every descriptor field GEP -- 32 facade call sites and 12 raw-index sites, four of them
  in files the ticket did not name -- goes through `gep_utils`. The facade calls only public
  members of its collaborators. A gate compiles a probe and records every GEP on the
  descriptor shape. The IR of all 3229 fixtures is identical.
- **The dead backend constants and stdlib validators are gone** (#879, #851). 40 unused names of
  `backend/constants` (with `indices.py` and its wrong layout comments), and the seven
  `validate_<module>_function_call` functions the stdlib registry required but never called.
- **One `fill`, one `reverse` and one `get` for both array kinds** (#876). The receiver kind
  decides only `(data_ptr, count)`; `emit_array_method` is split into a fixed half and a
  dynamic half, and an unknown method is an internal error. `fill`, `reverse` and the dynamic
  `free` are counted walks. With the argv loop (#877) and the earlier moves, every hand loop
  left in `KNOWN_HAND_LOOPS` has its reason (#852).
- **An index slot is a closed set** (#877). `emit_element_pointer` tests the slot type once;
  any other type is an internal error, never an unchecked GEP.
- **The optimizer pipelines and the primitive `to_str` generator read one table each** (#882,
  #883). O3's duplicate `global_dead_code_eliminate` is gone and an unknown mode is an internal
  error; the twelve `to_str` wrappers are one loop, and `core/primitives.bc` is byte-identical.
- **One growth block, one memmove, one checked Maybe for List and arrays** (#874).
  `emit_grow_to_fit` (the policy -- double or exact -- a parameter) serves `List.push`,
  `List.insert`, `List.reserve`, `T[].push` and `T[].extend`; `emit_memmove_bytes` beside
  `emit_memcpy_bytes` serves the List shifts; `expressions/memory.py` is the only module that
  declares an `llvm.mem*` intrinsic (new gate). `emit_checked_maybe` holds the bounds check and
  the Some/None merge once, for `get` on both array kinds and `List.get`/`List.remove`; no
  Maybe is built with a numeric tag. `emit_bounds_check` takes an inclusive bound for `insert`.
  The List debug print and the dynamic-array clone are counted walks now.
- **The List and HashMap emitters are tables** (#875). One `name -> emitter` row per method,
  built once at import, in `backend/generics/container_table.py`; the bool answer is in the
  row, the static names come from `BUILTIN_STATICS`, and a gate holds each table's key set
  equal to the semantic arity table's.
- **No backend invariant is an `assert`** (#880). The nine became `raise_internal_error`
  with a code each (CE0141 is new, for an unknown lifecycle kind); a gate refuses a new one.
- **The console format strings are one table** (#881). A dict keyed by name, one text per
  name from `FORMAT_STRINGS`; the dead bool slots and the misleading `"%.6f"` are gone.
- **One HashMap key hash and one key lookup** (#872). `get`, `remove` and `contains_key` share
  `emit_find_key`; `get` and `remove` build their result through the Maybe seam; `free` and
  `destroy` share one body; a resize walks its old buckets with `emit_container_walk`.
- **`enum_utils` reads the one payload layout** (#873). The second offset walk and three
  helpers with no caller are gone; `unpack_*` reads `payload_field_offsets`. The two HashMap
  array-equality loops are counted walks now.
- **A spelled `Result@(T, E)` return is interned in the `resolve` pass** (#857). It reached
  the backend as the written `GenericTypeRef` with unresolved payload names, and the backend
  had two readers for it. The pass now stamps the interned enum on the declaration
  (`resolved_result`), and `declared_result_of` is the one reader. The emitted IR does not
  change.
- **A relational note takes a span** (#731). `DiagnosticBuilder.note(message)` is prose only,
  and `note_at(message, span)` is the relational note, with a span that is not optional
  (the same split on `SushiError`). 52 call sites in 26 files moved; where a span can be
  missing, the caller decides -- a note that says "here" is dropped, a note that states a
  fact stays prose. The rendered output of every diagnostic fixture is unchanged (gate
  `tests/unit/test_relational_note_takes_a_span.py`).
- **"Is this method built in" has one home** (#812). `builtin_method_exists` asks
  `METHOD_TYPE_REGISTRY.answers`; each family carries an `answers` hook, and the perk
  override is subtracted in `claims`. The gate compares behaviour over a receiver-by-name
  matrix instead of two spelled lists.
- **One leading type-argument solver** (#809). The static-target solver and the method-level
  solver of a generic extension call `solve_leading_type_args` (`partial=True`); a lambda
  argument is typed in one place, and a gate refuses a `unify_types` call outside the solver.
- **`LLVMCodegen` generates code; `LLVMDriver` compiles and links** (#841). The seven
  compile and link methods moved to `backend/driver.py`, the print-frame stacks are one
  `PrintFrames` object, both build paths share one declare-and-define walk, and six
  forwarding properties with no reader are gone (`codegen_llvm.py` 1180 -> 726 lines). The
  IR and the per-unit objects are unchanged over every fixture and every library helper.
- **The clone-state maps are declared with the destructor twins** (#836), not made at first
  use, and a multi-unit build saves and restores them the same way.
- **One extension symbol** (#832). The perk-method call and the library templates spell the
  symbol through `extension_symbol` (gate `tests/unit/test_extension_symbol_is_one.py`).
- **The function manager takes no callbacks** (#837). The three collaborators read each
  other through `codegen.functions`; one `emit_main` builds both `main` shapes with one
  exit-code tail, and the user `main` and every other function share one body emitter.
- **The operators refuse a width mismatch** (#840). The comparison and bitwise emitters
  widened or squeezed mixed-width integers on a path the typecheck pass already closes (0
  hits); a mixed pair is now the internal CE0139.
- **No dead merge block, and no fake default return** (#849). An `if` or `match` whose every
  arm returns no longer leaves a merge block that nothing reaches. Such a block used to be
  closed with a declared-type `Result.Err` that no source line produced; now there is no
  block, and `emit_default_return` is an internal error that no program reaches (0 calls
  over the corpus, 1025 before). A statement after an all-returning `match` was emitted
  into that dead block; it is not emitted now (#854 asks for a diagnostic).
- **`match` reads the scrutinee type from its stamp alone** (#838). The fallback that
  derived it from the expression and three lookups by base enum name had no hit; a missing
  stamp is the internal CE0121.
- **One loop frame** (#839). The five loop emitters share `loop_frame`, which pushes and pops
  the loop entry and the scope and runs the exit actions; one `_emit_block` is left
  (gate `tests/unit/test_loop_frame_is_one.py`).
- **The method-call dispatch is two handler tables** (#830), and the four call tails share
  `emit_checked_call`, so a perk method call has the CE0026 arity guard too.
- **One container-method emitter, and no rebuilt `MethodCall`** (#831). The HashMap and
  List paths are one body; the nine throwaway `MethodCall` copies of an incoming call are
  gone, and an AST gate refuses a call node built in the backend (eight element-hash sites
  are a shrink-only list, #855).
- **One stdlib emitter table** (#829). `STDLIB_EMITTERS` names the emitter per module path,
  and a gate holds it equal to the registry.
- **The stdlib emitters read signature rows** (#827). `<time>`, `<sys/env>`, `<random>`,
  `<math>` and `<sys/process>` call `emit_registry_call` over their rows; `exit` and `run`
  are the two named special cases. `abs`/`min`/`max` read a family row per argument type,
  chosen from the semantic type. A `bare_ok` row keeps the negative-status-is-`Err` contract
  of `<time>` and `<sys/env>`. A gate checks that the LLVM type of every row is the function
  the generator builds.
- **One row per string method** (#828). `MethodSpec` holds each method's parameter types and
  its return type; the return-type reader and the backend declaration read the row, and the
  21-arm emitter ladder is gone (gate `tests/unit/test_string_method_rows_are_one.py`).
- **The scope manager keeps its state private** (#835). Thirteen dead members are gone,
  `track_local` registers a local, `emit_scope_cleanup` has no `cleanup_type`, and CE0062 is
  retired (gate `tests/unit/test_scope_manager_state_is_private.py`).
- **A `let` of an owning value goes through `register_owning_value`** (#833), and an argument
  temporary through `own_temporary` (gate `tests/unit/test_owning_binding_uses_the_router.py`).
- **The array destructors walk their elements with `emit_container_walk`** (#834), and
  `u8[].to_string()` is one `memcpy`. A shrink-only gate lists the loops still written by hand.
- **One interned generic name** (#805). `interned_name(base, args)` in
  `semantics/generics/interned.py` spells every `Base<...>` name, and "is this an instance of
  X" reads `generic_base` through `generic_base_of` / `is_instance_of` in
  `semantics/type_predicates.py`. A gate refuses a hand-built name.
- **The early passes write no inference stamp** (#806). The instantiate pass and the
  monomorphizer infer through `ReadOnlyInferrer`, which restores every node it touched;
  1,278 stamps at the entry of `resolve` are now 0.
- **One copy of an extension or perk signature** (#803). `substitute_signature` in
  `generics/extensions.py` copies the declaration with every field kept; the copies lost
  `self_mode_span`, a parameter's `loc` and `nom_span`.
- **The derived `hash` and `clone` are registered through one mechanism** (#804).
- **A nested `Own(nom x)` take is refused in the AST builder alone** (#791, CE2434), and the
  compiler driver reads the drop set through `drops_of` (#791).
- **A named type is terminal in type substitution** (#802). `TypeSubstitutor` rebuilt a
  struct or an enum it met and lost `generic_base`, `generic_args` and `home_module`; it now
  returns the table's type, as `substitute_type_params` does. Measured over 1,407 fixtures:
  no exit code and no diagnostic changed.
- **One walk finds the root of a place** (#784). `semantics/places.py:walk_place` is a
  `match` over the closed step set with a backstop, and the ten hand-written root walks in
  the borrow pass, the typecheck pass and the scope pass read it; an alias, a namespace and
  a call boundary are parameters of the walk, not second walks. A totality gate and a
  ratchet refuse a new hand-rolled walk. Proved over every error and warning fixture: one
  output changed, the constant-element `match` above.
- **The borrow marker is read in one place** (#779). `semantics/param_modes.py` holds a
  strict `borrow_mode()` and a `ParamMode.borrow_mode` property; eighteen hand-written
  `== "poke"` / `== "peek"` reads across both passes, the scope pass and the backend are
  gone, one of them inverted, and a gate refuses a new one. A marker that spells no mode is
  now an internal error instead of a silent `peek`.
- **The borrow pass reads its call fields by name** (#785). `CallLike` and `MethodLike` type
  the helpers, 32 `getattr` reads of declared fields became attribute access, and `mypy`
  over `passes/borrow/` fell from 251 errors to 148. `consume()` loses a parameter it never
  read, and three `tables is None` guards dead since #780 are gone.
- **A missing perk table stops at construction** (#780). `LLVMCodegen`, `BorrowChecker` and
  `TypeQueries` require the table. Three providers answered an empty `Drop` set when it was
  missing -- the one answer the "no default" rule of `owns_resource` exists to prevent.
- **One ownership walk** (#781, #724). `walk_named_types` takes a `stop`, a `resolve` and a
  `struct_type_args` hook, and `owns_resource`, `holds_declared_resource` and
  `contains_unresolvable_unknown_type` are one `any()` each over it. Measured at the seam
  entry over the corpus: 43 of 12,192 ownership cells moved, every one an unresolved
  `Result<...>` that now owns what it holds; 0 of 8,512 unresolvable-name cells moved.
  `resolve_type_args` was measured and kept.
- **The borrow pass reads a container's element type from the instance** (#782). Its own
  bracket parser, the table adapter and a bare `except` are gone.
- **A payload binding reads one `ScrutineeKind`** (#783), not two booleans with an
  impossible fourth combination.
- **One answer to what a WRITTEN type names** (#755). The question had seven homes in the
  typecheck pass, all ending at `semantics/type_resolution.py` by different routes. Two
  were closed by #745 in Wave 1; of the five left, four now call
  `utils.resolve_declared_type` and the fifth states in one line why its question is
  different (`compatibility.resolve_generic_type_ref` stays narrower because
  `compare_resolved_types` reads two `UnknownType`s by NAME and resolves a one-sided one
  itself). A new `utils.intern_declared_wrapper` collapsed FOUR hand-written copies of the
  "which interned `Result@(T, E)` or `Maybe@(T)` does this spelling name" arm, and
  `TypeResolver` is named nowhere in the pass. `resolve_variable_type` drops from 56 lines
  to 23; `_resolve_generic_to_semantic_type` is deleted; `_materialize_stdlib_return_type`
  goes from 26 lines to 11.
  **A depth change was measured and REFUSED.** Replacing `resolve_declared_type`'s body
  with a plain `resolve_type_recursively` answered differently **2051 times in 119,872**:
  the deep walk replaces a `GenericTypeRef`'s type ARGUMENTS with their interned entries, so
  the two are not equal even when they spell the same. The function keeps two depths on
  purpose -- name-level for a name (#240's RecursionError), a walk for a container (#284) --
  and the docstring now says why. That is the #716/#717/#718 trap, and it was live here.
  Every move that WAS taken was measured first: eight candidates, each instrumented against
  its exact replacement over the whole 2856-fixture suite, every one agreeing 100% with a
  counter proved to fire.
- **The typecheck pass drops its dead code and its small duplicates** (#756). Five dead
  sites: `validate_if_statement` and `validate_while_statement` (the visitors re-implement
  them inline), `detect_mixed_args` (no caller in the repository), `ListMethodInferrer`'s
  unreachable arity block with its own table -- a third CE2053 emitter -- an `else: pass`,
  and an `isinstance` arm followed by the same `return False`. Nine local numeric-type set
  literals read `type_predicates.BUILTIN_*` instead, and `arrays.py` stops redefining
  `is_integer_type` privately. `check_stdlib_function`'s `-> Optional[any]` named the
  BUILTIN `any` FUNCTION, evaluating to `<built-in function any> | None`; it answers
  `Optional[Tuple[str, Any]]`. `visit_print` and `visit_println` were byte-identical, and
  `visit_unaryop` had four branches returning three answers. `validate_try_expression` was
  133 lines at complexity 22 and is a 22-line orchestrator over five named helpers.
  `__init__.py`'s forwarding block loses 21 of its 28 pure forwarders -- the callers name
  the module function -- and the three that stay each say why in one line: an outside
  caller holds only the validator. The pass goes from 9909 lines to 9750, `__init__.py`
  from 376 to 250.
  **No step needed a new fixture**, which is what the ticket asked be proved: a step that
  needs one is a step that was not dead.
- **A method family is decided in one table, not in two dispatchers** (#751). One closed set
  had two dispatchers that had to agree by hand: INFERENCE went through
  `method_registry.py`'s ten registered checkers, VALIDATION through a twelve-arm `if/elif`
  chain in `calls/methods.py`. Nothing held them in step but comments, and the comments said
  what the drift would cost -- a perk implementation that wins at validation and at code
  generation but not at inference types the call as the built-in's return while the backend
  calls the perk, which is a MISCOMPILE. `MethodTypeRegistry` carries a `validate` hook per
  family now; both halves read the one table and the twelve arms are gone. The measurement
  that allowed the full merge rather than a gate: all twelve arms are pure dispatch, the
  arity work the ticket warned about living inside the family validators instead. A second
  measurement is the stronger result -- **the families claim PAIRWISE DISJOINTLY**, so at
  most one answers any (receiver kind, method name) and the dispatch ORDER cannot decide an
  answer. That is why the two orders never diverged, and a gate now holds it over a space
  proved to reach every family.
- **`validate_method_call` is 52 lines at complexity 11** (#752), from **266 lines at
  complexity 60**. It held four jobs: the family dispatcher, a per-family arity checker, a
  perk arm that was the same twenty lines as the extension arm, and the extension-resolution
  ladder. The perk arm and the extension arm read one checker now, and the two argument loops
  read the `check_arguments` seam #748 built. **The C901 gate falls from 60 to 41**: this
  function WAS the threshold, and the repository worst is now `emit_array_method` at 41.
  One measured behaviour change, kept deliberately: the CE2006 borrow help now reaches a
  METHOD argument, so `k.take(v)` against a `peek string` parameter says
  ``help: borrow it at the call site: `peek v` ``. It was absent there, which is exactly the
  #747 argument for the seam -- a behaviour the compiler had on one path and had lost on
  another.
- **A dot-call is answered by one ladder with one stamp set** (#753). "What does `X.Y(args)`
  name?" was answered twice in `visitor.py`, and the two halves copied back a different
  number of stamps: the validating half seven attributes in five blocks, the inferring half
  two. Three of the five carry a comment recording a past miscompile -- a lost `poke self`
  receiver (#326, #327), a `nom` parameter made inert, a call to the wrong monomorphized
  symbol. One `resolve_dotcall` in the new `calls/dotcall.py` answers a tagged union and both
  halves read it; `_dispatch_dotcall` goes from 100 lines to 15 and the inference half from
  57 to 20. **The ticket's premise was wrong in one respect and the measurement says so**:
  the two halves walked the same rung ORDER, not different ones. What differed was the arm
  bodies, a validation-only CE6102 gate, and the stamps. Seven fixtures pin the stamps, and
  five of the seven are proved to REDDEN when their copy is broken.
- **The three typecheck visitors have a module each** (#754). `visitor.py` was 1304 lines
  holding `StatementValidator`, `ExpressionValidator` and `TypeInferenceVisitor`; the two
  dot-call ladders were the reason the three sat together and the reason they should not. It
  is `visit/statements.py`, `visit/expressions.py`, `visit/inference.py` and
  `visit/helpers.py` now, with the shared ladder in `calls/dotcall.py`. `visitor.py` stays as
  a 24-line facade, because it has SEVEN outside readers and not the one the ticket claimed;
  every existing import line is unchanged.
- **One argument check for every call shape** (#748). The shape "check the arity, then walk
  the pairs, propagate, validate, infer, compare and emit" was written THIRTEEN times under
  the typecheck pass: 19 CE2006 emit sites and 34 CE2009 emit sites over seven modules, for
  two rules. What legitimately differs between them is a four-tuple -- the callee's display
  name, the parameter list, the arity code and the mismatch code -- and everything else was
  accidental. The accident had already cost behaviour twice (#747 and #746). One seam,
  `passes/types/arguments.py:check_arguments`, now serves the canonical loop, the two
  variadic prefixes, the stdlib plain path, the generic call, a static call, an enum
  constructor's tail loop, the FFI extern check and `f64.from_bits`; 12 CE2006 and 25 CE2009
  sites remain outside it, over three modules, and CE2049/CE2050 have none. A ratchet gate
  holds the count, and refuses an emit that hides its code behind a value where the count
  cannot read it. **The unification converged five behaviours, all widenings**: the bloom
  spread refusal now reaches a generic call, a static call, an enum constructor, a stdlib
  call and `from_bits`; the CE2006 borrow help reaches every converted path, where it was on
  exactly one of the 19 sites, and it now names a MEMBER CHAIN as well as a bare name
  (`peek b.inner.label`), where a member argument got no help at all; every path resolves the declared type before it compares; the
  stdlib plain path no longer stops at a wrong count, so it may now also report a type
  mismatch for the arguments that line up; and three paths that asked the inference a second
  time read the validation's own answer instead.
- **One table for the built-in array methods** (#750). `passes/types/arrays.py` spelled the
  method set three times -- a literal set of 24 names, an 18-arm `elif` chain of 143 lines,
  and a 15-arm return-type chain -- and validated it with twelve near-identical functions,
  ten of which were the same five lines with a different name string. `to_string_checked`
  was in two of the three lists and absent from the third, which was patched by a special
  case in `method_registry.py`. One `_ARRAY_METHODS` table now carries the arity, the
  receiver kind, the argument rule, the return rule and the constant-receiver gate per row;
  the two chains are one lookup, the twelve validators are nine argument rules, and the
  special case is gone. 21 of the section's 34 CE2009 sites were in this file and one
  remains. `validate_builtin_array_method` drops from a McCabe complexity of 39 to 5, the
  module from 528 lines to 456, and its 40 `Any` annotations to none. A totality gate holds
  every row to a return type and pins the table against the BACKEND's array dispatcher, so
  a name added on one side and forgotten on the other fails a test instead of dying as a
  `NotImplementedError` at code generation. No behaviour change, proved over 2304 cases --
  24 methods by 8 receiver kinds by 12 argument shapes -- whose diagnostics are identical
  before and after.
- **The propagation seam is reached once per position** (#749). `passes/types/utils.py`
  carried two wrappers over `propagate_types_to_value` that were byte-identical apart from
  one word of a docstring, and NINE positions called both of them, back to back, on one
  argument -- 20 calls in all, four of the paired positions outside the typecheck pass
  entirely. The propagation therefore ran twice at each of them. Both wrappers are gone and
  every position calls the seam itself. The idempotency guard stays and is now documented as
  live rather than left over: measured over 2931 fixtures, it fired 9372 times before and
  7565 times after, so 7565 of those firings answer a genuine re-entry and not the duplicate.
- **A pattern's type name resolves through one seam** (#742). `passes/types/matching.py`
  resolved an `UnknownType` by hand ten times, naming the struct and the enum table at every
  one of them, behind seven local imports of a name the module header already held. One
  `_resolve`, one `_resolve_through_tables` that names the two tables once, and one
  `_walk_arm_body` for the three copies of the arm-body walk. No behaviour change.
- **A struct construction's field arguments are checked in one place** (#745). The named and
  the positional constructor held a 48-line copy of one check, differing only in the error
  code (CE2083 against CE2028) and one keyword. One `_check_field_arguments` takes both as
  parameters, and the field type resolves through `utils.resolve_declared_type` instead of a
  third and fourth inline copy. Both codes keep their own text and their own fixtures.
- **One rule names the entry unit** (#736). "The first unit with an AST that says
  `is_entry`, else the first unit with an AST" was written twice in the analyzer, once
  answering the unit and once answering its AST. It is `_entry_unit()` now, and the two
  callers read what each needs off it. A third reader in `generics/synthesis.py` deliberately
  stops where this one scans on, so it keeps its own rule and a comment that says why.
- **One home for the derived pair at a late intern** (#730). A type interned AFTER the derive
  pass needs its hash and its clone supplied at the intern, and the `Result` seam and the
  `Maybe` seam each held their own copy of that. Both call one supplier now. The `HashMap`
  `Entry` struct joins them, which is what makes `e.hash()` and `e.clone()` work on an entry
  at all -- both answered "undefined function" before, in every position. A closure's
  environment struct stays outside, with the reason written beside it: it carries its own
  clone and drop through the closure fat pointer, and its name cannot be spelled, so no
  reader of the derived table can reach one.
- **One home for the numeric type sets in the constant evaluator.** The evaluator held its
  own integer and float tuples and three private predicates beside
  `semantics/type_predicates.py`. It reads the shared ones now; the members were measured
  equal first, and one of the three predicates turned out to have no caller at all.
- **The empty "public when unmarked" set is retired.** `UNMARKED_IS_PUBLIC` was an empty
  frozenset, so the predicate that read it has answered its `marked` argument alone since the
  set was emptied, and an entry in it would contradict the private-by-default rule. The rule
  now stands in the predicate's own docstring, and the gate that holds it in both directions
  is unchanged.
- **The whole-program analyzer is one method per named pass.** `_check_multi_file` was 424
  lines at cyclomatic complexity 38: the collect loop, the shadowed-implementation pruning,
  docs, externs, the library calls, namespaces, ffi-clash, entrypoint, instantiate, six
  stages of monomorphize, resolve, finite-types, derive, shadowing, effects, the per-unit
  loop and the array fixpoint, in one body. It is 49 lines now -- the guards, one call per
  stage, and the two stops -- with 21 stage methods under it and none above complexity 7.
  No pass moved and no diagnostic changed. `SemanticAnalyzer.check()`'s docstring stays the
  authority on the ORDER and now names the method per stage, and the split showed a gap in
  it: `_register_monomorphized_extensions` sits between `derive` and `shadowing`, is NOT a
  pass, and had no row. It has one now, with a note that both ends of its placement are
  load-bearing.
- **The scope pass dispatches its expressions from a table.** `_check_expression` was 148
  lines at cyclomatic complexity 44, the worst in the semantic layer. It is a class-keyed
  table now, the shape #686 gave the STATEMENT half of the same file, with the same located
  CE0130 backstop and a totality gate that reads the table against the `Expr` union. The
  three gates that read the `match` through `ast.parse` are replaced by gates that read the
  table: the rule they held is stronger, because agreement is now checked on class objects,
  so an arm naming a renamed class can no longer read as covered.
- **The predefined types are data, in one module.** 221 lines of the collect pass built the
  nine predefined enums and the built-in generics inline -- and four of the five generics
  were built by hand while `HashMap` came from a factory, an intended factoring applied to
  one of five. `semantics/predefined_types.py` holds the nine as records and all five
  generics come from one place. `collect/enums.py` goes 393 to 195. Every `home_module`
  stamp is unchanged, and `PREDEFINED_ENUM_HOMES` is derived from the one table instead of
  written beside it. Six dead declarations, three forwarding wrappers and six copies of the
  duplicate-type-name rule went with it; the rule is one function now, and its diagnostics
  are byte-identical.
- **One seam supplies a derived clone** (#720). An instance interned during the `typecheck`
  pass got a derived hash and no derived clone, because the `derive` pass runs before
  `typecheck` and the interning seams derived a hash alone. The missing clone was then
  repaired -- or not -- by a whole-table walk a later round happened to run, which is two
  producers for one fact where the second is an accident of loop order. Measured over
  **1,915 programs**: 76 type names end analysis with a hash and no clone and every one is a
  built-in generic, with `List`, `Own` and `HashMap` deliberately excluded at both ends and
  `Maybe` and `Result` genuinely missing. Exactly ONE type depended on the wide window. Both
  intern seams derive the clone beside the hash now, the monomorphizer's publish step does
  too, and the late interner's two windows collapse to one -- so the window is a performance
  choice again and not a correctness dependency. The deliberate `List`/`Own`/`HashMap`
  exclusion is written down where the next census will read it.
- **One arm table answers both directions of the type walk** (#716, #717, #718).
  `walk_named_types` and `resolve_type_recursively` walked one structure for one reason,
  and only the walk was total: thirteen arms against four. A name nested in a `peek`/`poke`
  reference, in a pointer or in an iterator came back UNRESOLVED, while the same name in an
  array came back as the table entry -- two spellings of one interned name, which is what
  the intern seam exists to prevent, on the path every struct field, enum payload and
  constant type takes. One table names each composite kind and the attributes that carry
  the types it holds; the walk yields through it and the new `map_named_types` rebuilds
  through it, so a kind added tomorrow is answered in both directions at once and one gate
  covers them together. `resolve_type_recursively` is one call into the map, and its
  `visited` parameter is gone: the map stops at a declaration, because type identity is
  nominal, and the guard fired 0 times in 124,238 calls measured over the unit layer and
  two compile chunks. The backend's `resolve_generic_type_ref` is `require_generic_instance`
  now -- the name said nothing about which of two opposite contracts applied, where the
  sibling `require_named_type` says it.
- **The libraries step records a shipped private type under its own kind** (#707). A
  private GENERIC type lands in neither concrete table, so the record said enum for a
  struct. One table names the snippet tables, the kind each makes, and which arm registers
  the type. The manifest-parse branch of the same step went with it: a probe over the
  library, namespace, visibility and FFI fixtures and 1115 unit tests never reached it, and
  the invariant that makes it unreachable is pinned by a test now.
- **A library's bitcode is reproducible** (#708). Two builds of one binary library named
  the global of one string literal differently, because the name carried a Python `hash()`
  of the process. One stable digest answers for the string constants and for the debug
  writer alike, and a gate builds one library twice under two hash seeds and compares the
  bytes.
- **A late intern resolves and derives the names it interned** (#676). The typecheck pass
  discovers a generic instance late, and the seam that picks it up re-ran the two resolve
  entry points and the four derive ones over the WHOLE struct and enum tables, once per
  round of a loop bounded at eight. The six take an `only` parameter now, the shape
  `_check_monomorphized_extensions` already used, and one selector in the collect pass
  narrows them all. Measured on a synthetic program with four late instances: 336 type
  visits against 28 with a 25-name table, and 1616 against 28 with a 105-name table -- the
  cost was linear in the table and is now constant in it. The reach is narrower than it
  sounds on today's corpus: the seam returns early when a call interns nothing, so a
  representative program reaches the re-run rarely (one stdlib fixture calls it 133 times
  and re-runs none), and the fixtures that do reach it hold tables under 20 names.
  Resolve and derive take every name interned since they last ran, not this round's alone:
  a `Result` interned during the typecheck pass derives a hash and no clone, and the wider
  window is what has been supplying the missing clone.
- **One walk tells a monomorphized copy from a written declaration** (#657). A generic
  perk implementation's monomorphized copy goes home to the unit that declared its
  template, which it must -- the copy's methods take that unit's symbol prefix -- so a walk
  over the unit's declarations met one WRITTEN declaration once for every instantiation.
  `ExtendWithDef` carries `is_synthesized` now, the field a monomorphized `FuncDef` already
  had, and `ast_walk.is_written` is the one predicate: `declarations()` and `bodied()`
  answer with the written declarations alone. `signature_types()` yields both on purpose,
  because a generic's own signature names type parameters that are in no table and the
  declared-type check reads the name off the instance instead -- filtering there would drop
  a real CE2001. Nothing reports differently today: a copy carries its template's spans, so
  every diagnostic it raises is identical and the channel collapses the repeat. The trap was
  the next rule written over that seam.
- **One resolver answers what a written type is** (#678, #679). The resolve pass had a
  four-arm resolver of its own beside `resolve_type_recursively`, and the two had
  complementary blind spots. The pass calls the shared one now, so a struct field, an enum
  payload and a constant type all get the `FunctionType` arm, the nominal cycle guard, and
  the `dataclasses.replace` that keeps a function type's parameter modes and captures. The
  work the pass repeated is gone with it: it built three lookup dictionaries per analysis
  (two more per late intern) where it now reads the two tables live, it resolved every
  constant twice because a record sits in both views of its table, and it rebuilt every
  array-bearing struct's frozen field tuple on every run. The 14 builtin names the deleted
  lookup carried resolved nothing: measured over 2,639 fixtures, the arm never fired.
  `walk_named_types` gained an `inline_only` parameter, so the `finite-types` pass asks
  the one walk for inline containment instead of keeping a private copy, and the totality
  gate covers it. The backend's homonym `resolve_unknown_type` is renamed
  `require_named_type`: one name covered two opposite contracts at the call sites, and the
  strict one is for a caller about to emit.
- **One predicate answers whether a type is an `Own@(T)`** (#680). Three lived in
  `semantics` and a fourth in the backend, and they disagreed: an `UnknownType("Own<T>")`
  was an `Own` to two of them and not to the third. The home is
  `semantics/ownership.py:is_own_type`, which strips a reference first, and the four sites
  call it.
- **The collect pass fills one set of tables, and the analyzer takes them** (#672, #673).
  `symbol_merger.py` is deleted, 153 lines. The collector's tables were never reset between
  units, so the analyzer merged the accumulated set once per unit and the cost was
  triangular in the unit count; the merger also copied 13 of `SymbolTables`' 19 fields,
  with one field repaired by a direct assignment beside it. The analyzer no longer carries
  every table twice either: the eleven `Optional[...] = None` shadows, the rebind block and
  the guards that could not fire after it are gone, and every read is `self.tables.X`. The
  back end is built through one typed hand-off, `codegen_for(analyzer)`, where two
  byte-identical blocks of seven `getattr(..., None)` lookups would each have answered
  `None` for a table the analyzer stopped carrying.
- **The AST builder folds a fixed array's size on one table per unit** (#684). The builder
  is the third caller of the constant evaluator -- it reads a size while the unit is parsed
  -- and it built a fresh `ConstantTable`, re-declared every constant of the unit into it,
  and constructed an evaluator with a throwaway reporter on EVERY size. A unit with three
  constants and four sizes built four tables and four evaluators; it builds one table and
  one evaluator per distinct name. The three callers are named in the `check()` docstring
  and in `docs/internals/semantic-passes.md`.
- **The extension collector is a header reader and one collector per target kind** (#693).
  `_collect_extension_def` was 203 lines at cyclomatic complexity 28, the worst in the
  package, beside two 12-parameter near-clones that held the same inner conversion and the
  same 18-field construction. It is ten callables and one `_ExtensionHeader` record now,
  complexity 4, with one build of a `GenericExtensionMethod` and one five-type target
  guard that the two readers outside the package share. Both hand-rolled `UnknownType`
  arms call the real resolver. A characterization probe over 40 declarations -- every
  target kind, every refusal code, statics, channels, modes -- recorded byte-identical
  diagnostics and tables before and after each step.
- **The collect pass reads a declared field as a field** (#694). 109 `getattr(node,
  "field", default)` reads over declared dataclass fields became field reads, and the
  package went from 138 to 6; every survivor reads a union arm or a variable attribute
  name. A renamed AST field is a type error now instead of a silent default, which is what
  #596 shipped as. Three faults the habit hid: the three `Param` rebuilds dropped
  `is_pack`, and are one `dataclasses.replace` seam whose gate walks the field list, so a
  field added tomorrow is covered without anyone remembering; three type-parameter
  comprehensions carried arms that no producer can reach, one of which would have passed a
  `TypeParameter` where a `str` was declared.
- **The collect tables share one two-view home** (#695). `declare` was copied three times
  and `view_for` twice across `FunctionTable`, `GenericFunctionTable` and `ConstantTable`,
  with a docstring in two of them stating the copy as a design note. They subclass
  `UnitOwnedSymbols` now, which reads the unit off the value through one hook, so no
  caller can name a unit that disagrees with the record.
- **Integer operators have one compile-time home** (#681). The backend no longer folds
  `+ - * & | ^ <<` over two constants; the instruction is emitted and LLVM folds it. Gate:
  `tests/unit/test_integer_operator_semantics_agree.py`, the evaluator against a
  JIT-compiled copy of the emitted instruction.
- **One signature table per stdlib layer, and every reader takes its row from it.** The
  `<net/socket>` function list was spelled in four Python places beside its own name
  list -- the registry's parameter specs, the backend's Ok type and error enum, the
  interned `Result` the instantiate pass asks for, and the emission special cases -- and
  `<io/files>` spelled its own names in three if/elif chains inside one file. A name
  missing from one of them answered CE2008 for a function the compiler can emit (#550).
  `SOCKET_SIGNATURES` and `FILES_SIGNATURES` are now the one spelling of what each
  primitive takes and answers, beside their generators, and the arity, the return type,
  the registry spec, the interned Result and the whole of code emission are derived from
  them. A parameter carries its Sushi type AND whether it crosses as a C string, because
  one type crosses two ways: `fd_open` takes a PATH and `fd_write_str` a string VALUE.
  The backend gained one seam that turns a row into an LLVM signature and emits the call,
  so the two layer emitters are a table lookup and a symbol prefix -- 372 lines net came
  out. `tests/unit/test_stdlib_signature_tables.py` is the gate: 250 checks that every
  name in a table has a row in every reader. `<time>`, `<sys/env>`, `<sys/process>` and
  `<random>` keep their own shape and are the follow-up.

### Fixed

- **The cache key hashes the text that was compiled** (#1062). It read the unit's file again
  after the analysis, so a file that changed during a build stored the old object under the
  new key, and later builds linked stale code. A cache entry and a source-library unit are
  written atomically. A unit with no source text is the internal error CE0142.
- **`nori.toml` is read from the working directory only** (#1066). `sushic --lib`, a program
  compile and `nori` looked in the source directory and every parent. A present manifest must
  be valid: a bad value is CE3517 now (it was skipped), and a manifest that cannot be read is
  the new **CE3518**, with the reason from the system. A `[files]` entry that leaves the
  project is NE2008.

- **A generic instance reached only through substitution is interned** (#577). A `Box@(B)` field
  that became `Box<string>` at monomorphization was never interned, and the `derive` pass gave
  CE0128, a false CE2052, CE2008 or a backend KeyError. A `from([...])` literal given to
  `.extend()` takes the element type of the receiver (#576).
- **A predefined enum has a home module** (#574). `fs.FileMode` behind `use <io/fs> as fs` was
  CE2001. The import now gates the bare name of each of the nine predefined enums but
  `StdError`. A built-in static with no stamp is CE2060 and not an internal error (#570).
- **A constraint violation is one located diagnostic** (#579). CE4006 has a file and a line, and
  the analysis stops after it, so the extension copies give no second CE2008. The four
  load-if-pointer sites are re-instrumented and the dead ones are gone (#553).
- **`HashMap.insert` over an existing key destroys what it replaces** (#591). The old value and
  the consumed key leaked on the update path.
- **The cache key reads a dependency's full interface** (#593). A struct's fields, an enum's
  variant order and the VALUE of a public constant were outside the digest, so a dependent kept
  a stale object. A type reached through a `public use` is in it.
- **A constant folds once** (#597). A chain of 22 constants that each name the previous one twice
  took 59 seconds. The table holds the folded value, keyed by unit and name.
- **One hashability walk per type** (#598). `can_struct_be_hashed` copied its visited set for
  each field and the `derive` pass asked twice. 13 structs of fan-out 4 went from 28.5 s to 0.45 s.
- **An FFI diagnostic names the unit that holds the fault** (#599). CE5009, CE5003 and CW5001
  from a second unit printed the entry file. A Unit holds its own source text.
- **The derived hash and clone belong to one compilation** (#601). The table was module-global,
  so two programs in one process with a `Point` each shared an emitter.
- **The substitution walk is total** (#602). A cast, explicit call-site type arguments and a
  lambda annotation inside a generic body kept their type parameter (CE2014, CE2035, CE2061,
  CE2002 on a legal program).
- **One walk finds every instantiation a type names** (#603). A generic instance reached only
  through a `peek` or `poke` parameter or a function type was CE2001.
- **Four dispatch holes closed** (#625, #624, #610, #618). A lambda expression body reads the
  declared return type; the typecheck stamp names the struct of a receiver; a field read's
  receiver owns what nothing else names; a type kind with no hashability answer is refused.
- **A container's hash reads what it holds, and the map is refused** (#628). `Own@(T)` and
  `List@(T)` hash their contents; four programs that ended in an internal error are diagnostics.
- **A lambda body is walked once** (#629). Every fault in it was reported twice. Lift owns the
  body; the typecheck pass keeps the function type and the capture rules (CE2094).
- **An unknown field is answered where it is written** (#630). It was CE0029 with no location;
  it is CE2106 with a caret.
- **One report per generic function** (#648). Each instance carried the template's spans, so a
  fault in the body printed once for every instance. The io/error example is fixed (#649).
- **One error-type rule for both spellings of a Result** (#668). `T | E` and `Result@(T, E)`
  both require an enum. A user's generic enum is legal in the short form.
- **An unknown error type is one diagnostic at the channel** (#662, #663). On a free function,
  `fn f() i32 | NoSuchError` put the CE2001 caret on the return type and added a CE2084,
  where an extension method gave CE2001 alone. The caret is on the channel type now, and
  both declaration kinds give CE2001 alone.
- **The AST builder and its walks, S1 frontend batch** (#631-#643, #654, #655, #658, #664).
  A generic perk implementation is in the declaration walk; top-level declarations dispatch
  from one table; the parameter, loop-tail, import-path and member-name rules each have one
  reader; the AST walk is total and a miss is a located CE0136; the builder reports eight of
  its rules through a `Reporter` and goes on (CE6006, CE2071, CE2099, CE2418, CE2424, CE2434,
  CE2425, CE6103); nine dead branches and two stale doc references are deleted.
- **Containment of the AST and of llvmlite.** Every dataclass in `semantics/ast.py` is
  `slots=True`, so a write to an undeclared attribute raises. llvmlite appears only in
  `backend/` and `sushi_stdlib/`.
- **The `<io/files>` generators share their frames.** The four syscall wrappers are one
  function and the Result Ok-payload build is written once. No symbol or layout moves.

- **A generic function value in a generic body is solved** (#1036). `apply_c(gen)` inside
  `fn inner@(U)` was CE2093 although the parameter type `fn(i32) -> i32` solves `gen`; each copy of
  a generic body is now walked for the function values it holds, for a function, an extension and
  a perk implementation alike.
- **Every span in an interpolation hole is a file position** (#1038). Only `loc` and two member
  spans were moved, so CE2062, CE2427, CE6102 and CE5009 in a hole pointed at the hole's own
  column (often line 1). Every `Span` field is now moved through one walk, and the offset reads
  the stripped hole text and the line of a literal that runs across lines.
- **A malformed `nori.toml` under `sushic --lib` is the new CE3517** (#1040). A file that is not
  TOML or UTF-8, or that has a table or a field of the wrong TOML type, was skipped with no report;
  the build now stops and names nori's code (NE1002, NE1003, NE1010, NE1011). A missing file stays
  silent.

- **A diagnostic in an argument of a generic call is printed once** (#1037). The argument-count
  check walked every argument and the check of the solved instance walked it again, so
  `id(5 / 0)` printed CE0112 two times (a misplaced spread printed CE0120 two times). The count
  check now reads the count only; a call with no solved instance walks its arguments once.
- **The CE2408 and CE2422 helps read the type** (#1039): a write through a `peek` reference or a
  by-value method parameter of a resource type is no longer offered `.clone()` (CE2431); it is
  offered `.share()` when the type has one.

- **A store through a `poke` reference after its owner changed is CE2412** (#1026). `r := v`
  through a `let poke` or a `poke` pattern binding, after the owner was rebound or its payload
  replaced, compiled and wrote into freed storage. The field, index and method writes were
  already refused; the plain store now reads the same predicate.
- **A `foreach(poke x in ...)` item beside a live reference of its owner is refused** (#1027):
  CE2403 beside a `poke`, CE2407 for a `peek`/`poke` mix, the rule of the pattern binding. An item
  over an owned temporary is not checked.
- **CE2430 in a loop is printed once** (#1032). Every borrow diagnostic goes through the pass's
  reporter now, so the dry run of a loop body tells nothing.
- **The CE2414 and CE2426 helps read the type** (#1033): a resource type is no longer offered
  `.clone()` (CE2431), and the CE2414 tail is right for it.
- **An `expand` loop variable is named as written** (#1031): a borrow diagnostic printed the pack
  element's hidden name once per copy, and a foreach item, a pattern binding or a lambda
  parameter in an `expand` body warned once per copy.
- **A generic function value to a generic callee is solved in two steps** (#1029). `apply(gen, 3)`
  was CE2060 + CE2093; the callee's type arguments come from the other arguments first, then the
  value is solved against the substituted parameter, and the program prints `7`. A value the
  substituted type does not solve stays CE2093; a callee solved only by the value stays CE2060.
- **A member access and an index access locate the whole expression** (#1030). `c.GREETING` was
  underlined from the dot and `xs[0]` from the bracket; a diagnostic about the read now marks
  `c.GREETING` and `xs[0]`. CE2106 and CE2045 still mark the member alone. Many diagnostics move
  their column; no text changes.
- **A diagnostic renders the same text painted and plain** (#997): Unicode mode wrote two spaces
  after the bar when colour was off. **The last note's close guide ends under its tick** (#998).
- **nori checks the TOML type of each `nori.toml` field** (#1025). An integer name crashed nori and
  a string in a list field was read per character; both are the new **NE1011**. A listing that
  skips a manifest prints its code.

- **A `peek`/`poke` pattern binding takes a place** (#788). `match b.s: Shade.Dim(poke r)` over a
  field or an element of a local or a constant was CE2404 "no stable address", and `let poke`
  took the same place. A reference pattern binding now takes the places `let peek` / `let poke`
  take: the root is frozen for the arm (CE2412), one `poke` at a time (CE2403, CE2407 -- which a
  bare-name pattern binding did not check either), a constant root refuses only `poke` (CE2400).
  CE2404 stays for a scrutinee that is not a place.
- **A constant or `var` behind an alias is never moved out of** (#1016). `return Result.Ok(c.GREETING)`
  was the internal error CE0129, and `let string s = c.GREETING` compiled; both are CE2436, as the
  flat name is.
- **Inside an `expand` body a diagnostic names the written local** (#1022): a borrow error printed the
  copy name (`#s_x0`) once per copy, and a shadowing `let` gave no CW1002.
- **The CE2411 help offers `.share()` only for a type that has it** (#1023): it offered `l.share()`
  for a `List@(File)`, which is CE2008.
- **An output that cannot be written is a coded error** (#1010). An `-o` that names a directory was
  CE3008 from the linker, and an unwritable output, `.slib`, object or cache directory was CE0000.
  All are the new **CE3020** ("cannot write '<path>': <reason>"), checked in the one home of the
  output path before code generation; CE3500 moved into the same check.
- **A library's warnings stay with its author** (#1007). A consumer showed every lint of a binary
  template or a source library and exited 1. A warning located in a library unit is not reported
  and does not change the exit status; errors still show; the stdlib gates still see the stdlib.
  There is no template check at `--lib`: a template is checked when code instantiates it.
- **A generic function value is legal in every position its type is solved** (#1021): an argument, a
  rebind, a `return`, a field, a payload, a `.realise()` default -- it was legal only in a `let`, and
  elsewhere only when another call happened to make the instance.
- **A nested generic `.realise()` chain as an argument no longer crashes** (#1028): the solver was
  handed a table object where it needs the name dict (CE0000).

- **A generic enum constructor with no declared type takes its type from the payload** (#1005).
  `match Maybe.Some(1):`, `Maybe.Some(1).is_some()`, `Maybe.Some(5)??`, a `foreach` over one, an
  interpolation hole and a generic argument reached the backend with no instance and stopped
  with an internal error (CE0113, CE0055, CE0124, CE0015, CE2060). The payload now gives the
  instance (`Maybe.Some(1)` is `Maybe@(i32)`). An arm that nothing gives -- the error type of
  `Result.Ok(1)`, the type of `Maybe.None()` -- is the new **CE2112**, whose help asks for a
  declared type; there is no `StdError` default. Where a declared type reaches the constructor
  and does not fit, the position's own mismatch is the one diagnostic (`f(Maybe.None())` against
  an `i32` parameter was CE0055 and is CE2006).
- **A refused written type gives one diagnostic** (#991). After CE2001, the `let`, rebind,
  argument and return checks compared values against the unknown type and added a second error
  (`cannot assign Iterator@(i32) to Iterator@(i32)`). A refused type now compares equal to
  everything, through the one compatibility seam, and gives no instance to a constructor.
- **A generic function behind an alias is a function value where its type is solved** (#1017):
  `let fn(i32) -> i32 f = l.gen` was CE2093, and the bare form worked.
- **A `let` in an `expand` body is unique over the instance** (#1018). A nested `expand` over the
  same pack, and two sibling `expand`s, that declared one local name gave CE0000 (duplicate
  local). An unused `let` in an `expand` body gives ONE CW1001 with the written name (#1019); it
  gave one per copy, each with the compiler's copy name.
- **A `foreach` over a temporary copy does not freeze the original** (#1014): `foreach(x in
  a.clone().iter())` with `a.push(5)` in the body was CE2412, for the iterator and for an item
  that views an owning element. A place and a get-out receiver still freeze.
- **The borrow flow models `break` and `continue`** (#993). A change or a move followed by
  `break` in a loop over the container's iterator was CE2412, and a move then `break` gave a
  false CE2405; the same shape with `return` compiled. The break paths now join the state after
  the loop, so a move before a `break` is still seen there.
- **A `nom` move of the container under its iterator is one diagnostic** (#995): it was CE2405
  and CE2412 at one place.
- **A borrow help never offers `.clone()` for a type that owns a resource** (#994). The CE2412
  help under a `foreach` offered `l.clone().iter()` for a `List@(File)` (CE2431), and named the
  root, not the receiver (`h.clone()` for `h.items.iter()`); the two `let`-borrow CE2412 helps
  and the CE2401 help offered `.clone()` on a resource too. One clone test decides every help.

- **A string temporary in a comparison is freed, and so is a condition's temporary on each
  evaluation** (#1004). An owning string operand of `==`, `!=`, `<`, `<=`, `>` or `>=` got no
  owner and leaked, in every position. An owning temporary in a `while` condition had one owner
  in the enclosing scope, so every evaluation but the last leaked. Each `if` test and `while`
  condition now has a scope of its own, closed before the branch. This also closes a read of an
  uninitialised stack slot: a temporary made in an `elif` test was freed at the join from the
  paths that never made it.
- **A hidden local can no longer collide with a user name** (#1001, #1015). The compiler named
  its hidden locals with legal identifiers (`__fe_item0`, `__fe_discard0`, `__fe_iter0`,
  `__closure_env`, a pack element `args_0`, an unrolled `expand` local `t__x0`). A user variable
  of that name read the loop item (a silent wrong value), gave CE0000, or gave a false
  diagnostic. Every such name is now made by one helper, `hidden_name`, with a `#` the grammar
  refuses, and a gate refuses a new synthesized name outside it.
- **A bare function value names the unit's own function** (#1003). With an imported generic of
  the same name, `let fn(string) -> i32 f = pick` took the import: the wrong function ran, or
  the program was refused (CE4006, CE2093). The call and the value positions read one helper.
- **A function of another unit is a function value** (#1013), bare (`plain`, CE1001 before) and
  behind an alias (`l.plain`, CE2008 before), from a source unit, a `public use` re-export and a
  library alike. A private one is CE3005 ("cannot take the value of private function"), an
  ambiguous bare name CE3012, and a generic one CE2093.

- **An `-o` path whose directory does not exist is CE3019** (#1006). It was the internal error
  CE0000 (`FileNotFoundError`, `NotADirectoryError`) for a program, a `.ll` and a `.slib`, and a
  misleading CE3008 "linking failed" for a two-unit build. One check in the one home for the output
  path names the directory, before code generation.

- **A library keeps every payload type of a variant** (#966). The manifest kept the first payload
  type only, so `--lib-info` printed `Blue(string)` for `Blue(string, i32)`, and a consumer of a
  binary or hybrid library that bound both payloads was refused with CE2044. The variant record
  now carries `data_types`, a list; a library built before this change is refused by the manifest
  check (CE3512, "missing required field ... data_types") and must be rebuilt. Two constraints on
  one type parameter print joined with ` + `, as they are written, in both report halves.

- **`--lib-info` and the consumer check a library's shape once** (#977, #978, #967). A damaged
  `.slib` gave a Python traceback and exit 1 from `--lib-info`, blank fields from the `slib-info`
  tool, or CE0000 `KeyError` in a consumer; a syntax error in a library's template was reported
  at the consumer's `use` line. `library_format.py` now holds one manifest schema (`MANIFEST_SCHEMA`,
  `check_manifest`) that both `--lib-info` halves and the consumer read, and `<toolchain/slib>` has
  the same rows (`check_manifest`, `read_library`, `SlibFault`). A missing or mistyped field, a
  template that does not parse or holds more than one declaration, is CE3512 naming the library
  and the field. The reader checks the magic first, then the 1 GiB limit before any read, then
  every declared length against the bytes left. A missing file is CE3515, a name that does not end
  in `.slib` is the new CE3516, and `--lib-info` runs inside the CE0000 guard. `module_merger` no
  longer writes a dump to `/tmp`.
- **A unit's own function beats an imported generic of the same name** (#963). The typecheck pass
  chose the unit's own function for a bare call, but the instantiate pass still recorded the
  imported generic and judged its perk constraint (CE4006). Both passes now ask one predicate.

- **A source that is not UTF-8 is CE3017, not the internal error CE0000** (#979). The main source
  and every imported unit go through one reader, and the diagnostic names the file and the byte
  (`byte 0xff on line 2 is not valid UTF-8`) or the system reason (`Is a directory`). A run with no
  source is CE3018. A failed `--write-ll` is the warning CW0002 and the build exits 1; it printed a
  bare line and exited 0.
- **A flag that has no effect is the warning CW0003** (#980): `--docs` without `--lib-info`,
  `--lib-kind` or `--lib-version` without `--lib`, `--keep-object` with `--lib` or on the
  incremental path (which writes no program object), and `--write-ll` on the incremental path.
  `--write-ll` on a program of two or more units now exits 1.
- **`UdpSocket.close()` consumes the handle** (#961), as `TcpStream.close()` does: a use after the
  close is CE2435. The shared close helper is the public `close_socket` in `<net/error>`.

- **The compiler works in the user's directory** (#976, #974, #971). The `sushic` wrapper changes
  into the checkout, and the compiler read the checkout where it meant the user's directory: a
  `.slib` next to the program or in `.sushi_bento/` was not found (CE3502), a relative
  `SUSHI_LIB_PATH` entry resolved against the checkout, and a bare `--clean-cache` REMOVED THE
  CHECKOUT'S OWN CACHE. The compiler now changes into `SUSHI_CWD` once, at the top of `main()`, and
  the second mechanism (`get_effective_cwd`) is gone. A relative `--cache-dir` lands in the user's
  directory (#974), and one `CacheManager` per run holds a source library's units too, under
  `--cache-dir` and not next to the program (#971).
- **The CE0006 note for a type a binary library ships names the library** (#972). It said "defined
  by the compiler". The loaded manifest now carries the `.slib` path, and the note reads
  `declared by the library <path>`.
- **`nori` follows the colour rules of `sushic`** (#986): `NO_COLOR`, `CLICOLOR_FORCE` and the new
  `--color {auto,always,never}` go through the one styling seam, and the banner names Nori.
- **`nori` errors name their file** (#987). A bad `nori.toml` or a bad archive names the file (and
  the line and column where TOML gives them) and exits 1; an internal error exits 2 with a bug
  note, and `--traceback` appends the Python traceback. `extract` takes the archive's top
  directory from the manifest, not from the first member.

- **A `foreach` over a container iterator freezes the container's storage** (#956). A body that
  pushed onto the list it walked (`foreach(x in l.iter()): l.push(x)`) compiled, and the loop read
  freed memory after the push reallocated. While the loop walks `c.iter()`, `.keys()`, `.values()`
  or `.entries()`, a change that can move or free the storage -- `push`, `insert`, `extend`,
  `pop`, `remove`, `clear`, `truncate`, `reserve`, a rebind, a `poke` or `nom` of the container --
  is now **CE2412**, with the loop header in a note. An in-place write (`fill`, `reverse`, an
  indexed assignment) stays legal, as it was ruled for a plain item; the item freeze still refuses
  it where the item views an owning element. The fact is `moves_storage` in
  `semantics/method_effects.py`.

- **A struct that loses its name to an enum no longer cascades at its uses** (#921). A consumer's
  struct refused with CE0006 also gave CE2001, CE2008, CE6104 and CE2106 at every construction,
  named argument and field read of it. A contested type name now stops the cascade at every use.

### Testing

- **The runner tests run one instance at a time, and only when the runner changes** (#1071).
  `pytest` excludes them by default (`-m runner` selects them); CI runs them serially, only
  when a runner file changes or on a push to main. The checkout lock and the
  `writes_the_checkout` marker are gone, and a runner test on an xdist worker fails at once.
- **The mypy ratchet and the fresh-tree gates agree with the primary checkout** (#529, #530).
  `follow_imports = "silent"` stops a fresh environment from reporting 2954 errors outside the
  named packages.
- **The test harness cannot report a pass it did not earn** (#604, #605). A fixture is identified
  by its path, and a skipped leak assertion fails the run.
- **An interpolated string in argument position has one owner** (#521).
- **Agent skills configuration** is added under `docs/agents/`.

- **One home per pytest property** (#1051): three duplicate checks deleted, five split properties
  merged (one shared `tests/unit/expr_dispatch.py` for the dispatch-totality gates, one registry
  check over all seven signature tables), `test_diagnostic_coverage.py` renamed
  `test_error_fixtures_name_their_code.py`. `test_backend_has_no_assert.py` is now the ruff rule
  `S101` (backend and driver), and `test_llvmlite_containment.py` the ruff rule `TID251`.
- **The pytest layer holds no dead residue** (#1052): the dead `needs_sushic` guard, three vacuous
  operand tables, eight tombstone tests and about 60 empty section comments are gone; vulture now
  scans `tests/unit/` too, with its own whitelist.
- **20 redundant fixtures are deleted** (#1049), and four twins now test what their header claimed:
  the enum-first CE0006 order, the CE2002 note, and the CE0108 and CE0111 spans.
- **Success fixtures assert their value** (#1050): 17 fixtures whose only assertion was a short
  `CONTAINS` now assert the exact stdout, 14 exit-0-only fixtures check what they compute, and a
  text gate refuses a success fixture whose every stdout assertion is 3 characters or fewer.

- **Every fixture lives in a feature directory** (#1054-#1058). The 1,377 fixtures that sat flat at
  an area root (40% of the corpus) and the issue-numbered `tests/bugs/` directory are moved to
  `tests/<area>/<feature>/`; `tests/bugs/` is gone. A move changed the path only: a dump of every
  fixture's parsed directives and body hash is equal before and after (3473 fixtures).

- **The test runner compiles through a fork-server** (#1059). One server process imports the
  compiler and builds its grammar once, then forks one child per compile; each child runs the real
  CLI entry with the fixture's arguments, directory and environment. `--fresh-processes` keeps a
  fresh `sushic` per compile, and the `test-linux` CI job runs that way. The rebuild and
  `STDLIB_MODULE` fixtures always get a fresh process. A runner test compiles a fixed sample in both
  modes and requires the same exit code, stdout, stderr and leak result. An error fixture's compile
  fell from about 270 ms to 34 ms.

- **The runner tests share one harness** (#1053): `tests/unit/runner/_harness.py`, a `runner`
  marker on every module (`pytest -m "not runner"` is the fast loop), and a `-n 4` run in CI with a
  lock for the tests that write the checkout. The two green halves that repeated a corpus step are
  deleted. The runner layer fell from about 193 s to about 80 s.
- **`tests/perf/` is deleted** (#1048): it was never collected, and its regression half started the
  compiler inside pytest.

- **A header line that looks like a directive is one the runner knows** (#1041). An unknown name
  (`EXPECTED_OUTPUT`) or a valued name with no `:` (a bare `EXPECT_STDERR_EMPTY`) was dropped with
  no message; it now fails its fixture. The eight bare `EXPECT_STDERR_EMPTY` lines assert now, the
  125 dead `EXPECTED_*` lines are gone, and prose in a header no longer starts with a capital
  directive-shaped word.
- **`TEST_TYPE` is gone** (#1043): nothing read it; 632 header lines are deleted.
- **The output gate sees a write through a console handle** (#1042) and has a stderr row: a
  success fixture that writes stdout or stderr on its normal path asserts that stream. Four
  fixtures that asserted nothing about their output now do.
- **The runner has no weaker mode** (#1045): `--mode` is deleted, and results are keyed by the
  fixture's path under `tests/`.
- **A test run writes no cache into the source tree** (#1044): every compile of a run shares one
  cache directory in the run's temporary directory, and the pre-run purge is deleted.
- **The helper libraries build in parallel, and a narrowed run builds only the ones it needs**
  (#1047); a filtered run of 22 fixtures fell from about 24 s to 7 s.

- **`BUILD_LIB_BINARY: x.sushi`** builds a fixture's own library as a binary `.slib`.

- **`OUTPUT_PATH: <relative path>`** lets a fixture name its `-o` path inside its own copy, which
  also lets a fixture build a library (`COMPILER_FLAGS: --lib ...`); four CE3019 fixtures use it.

- **The runner gates the report lines** that #966 fixed: a runner step builds one library in each
  kind and checks both `--lib-info` halves and a consumer that binds both payloads.

- **The runner gates the library readers.** A runner step builds a hybrid and a binary library,
  damages copies of them (truncated, bad magic, oversize length, a manifest missing a field), and
  runs `--lib-info` in both halves and a consumer over each copy; every case must report its code.

- **The runner reads a fixture as bytes** (#979). A fixture whose directive block the runner could
  not decode passed WITHOUT its directives checked; it now fails. The corpus gates read through one
  reader (`corpus_files`, `corpus_text` in `tests/test_metadata.py`) that yields files only, and a
  file that is not UTF-8 is allowed only beside a `test_err_` fixture that declares CE3017.

- **The runner states paths in the user's directory**: `BUILD_LIB_AT: <src> -> <target>`,
  `FIXTURE_CACHE_DIR: <rel>`, `EXPECT_PATH_EXISTS` / `EXPECT_PATH_ABSENT`,
  `EXPECT_PATH_EXISTS_BEFORE_CLEAN` and `THEN_CLEAN_CACHE: bare|source`. A bare clean that removes
  the checkout's own cache fails the fixture.

- **The runner tests have one home, `tests/unit/runner/`, and a gate keeps the compiler out of every
  other pytest test** (#959 steps 1-4). A pytest test outside that directory that parses Sushi, runs
  the semantic analyzer, generates code or starts `sushic` fails, and a control proves the gate
  fires. Every `EXPECT_*` directive has a red and a green runner test, and the new
  `EXPECT_ERROR_CODES_EXACT: CE1001, CE2002` compares the exact set of codes a compilation reports.
- **The runner tests the incremental cache again** (#988). A fixture directory with a `v2/`
  subdirectory is compiled, then overwritten with `v2/` and compiled again with the same cache;
  `EXPECT_REBUILT` / `EXPECT_CACHED` name the units the second build reports, and
  `EXPECT_STDOUT_EXACT_BEFORE_REBUILD` the first binary's output. `RUN_IN_FIXTURE_DIR` starts
  `sushic` in the fixture's own directory, `BUILD_LIB` builds a source library first, and
  `STDLIB_MODULE` registers a Sushi-source stdlib module. Nine fixtures under `tests/cache/` pin a
  dependency's struct shape, an enum payload, a `public use` chain, a constant, a source-library
  edge and a stdlib-source edge.

- **The test runner gates the stdlib doc blocks.** A full run and `--compile-only` compile one
  program that imports every Sushi-source stdlib module with `--warn-missing-docs` and the internal
  variable `SUSHI_STDLIB_DOC_GATE=1`, which makes the `docs` pass check the bundled stdlib units too
  (a user's source library stays unchecked; unset, nothing changes). A missing or malformed block
  in a stdlib module fails the run.

- **One test runner, and every flag selects** (#760, #765). `tests/run_tests.py` carried a
  second runner beside `enhanced_test_runner.py` that compiled every fixture and checked the
  compiler's EXIT STATUS alone. It read no `EXPECT_*` directive -- a `test_err_` fixture
  passed it whatever diagnostic the compiler printed, so five fixtures whose expected codes
  were ALL absent once reported five of five passed. It was documented as "compilation
  only", which reads as "it will not run the binary"; but an error CODE is a compile-time
  fact, and the runner already had the stderr carrying it.
  The measurement retired it rather than the wording: over `tests/diagnostics/`, where 4 of
  45 fixtures run a binary, the weaker runner took 6.95s against the enhanced runner's
  6.85s. It was not the compile HALF of the suite, it was the whole suite with the
  assertions turned off, and it bought no speed for them. `run_tests.py` is now the front
  end alone -- the stdlib, helper and interposer builds, the cache purge, the spelling gate
  and the argument parsing -- and every run is the full run. `--enhanced` is accepted and
  does nothing, so the CI lines and a typed habit keep working.
- **`--compile-only` selects the fixtures that never execute a binary** (#760). 1033 of the
  2847, every `test_err_` and most `test_warn_`, asserted IN FULL: it is a selector like
  `--leaks-only`, never a weaker check. ~150s against the whole suite's ~380s, and it is the
  gate that matches a change to a diagnostic. The rule is `should_run_runtime_test`, which
  the runner already used to decide whether to run a binary -- the split existed, it simply
  could not be asked for.
- **A run that selects no fixture fails** (#765). The enhanced runner answered an empty
  result dict, which `main` counted for failures and read as "nothing failed", so
  `--enhanced --filter <typo>` printed `No test files found!` and exited **0** -- while the
  same empty selection exited 1 without `--enhanced`. A chunk that ran nothing was
  indistinguishable from a chunk that passed, in the mode CI and the wave protocol trust,
  and the flags compose so an empty selection has more than one way to happen. It exits 1
  now in every spelling, and says which selection was empty. Same rule as #605's skipped
  leak assertion: a run that asserted nothing is not a pass.
- **`select_fixtures` is the one selector** (`tests/test_metadata.py`, beside
  `collect_fixtures`). `--filter`, `--leaks-only` and `--compile-only` narrow one list in
  one place, so a flag cannot select a corpus the gates have never seen.
- **The leak fence on a generic extension is pinned** (#656). A generic EXTENSION that hands
  out a private type was refused only by a predicate shared with the perk-implementation
  path, and nothing held it there. Three fixtures now cover the return type, a parameter and
  the error arm.
- **The statement totality gate reads the declared classes** (#735). Two of its own tests
  failed when the file ran on its own and passed in the full suite, and the message accused a
  missing fixture for `continue`, which was never the fault. `@dataclass(slots=True)` cannot
  add slots in place, so it builds a second class and drops the first -- and the dropped one
  is already in `__subclasses__()`, reachable only through its own `__mro__` cycle. All
  thirteen statement kinds are such phantoms at birth; whether one survives to the gate
  depends on how much the process has allocated, which is why the file alone failed. The gate
  keeps only a class its own module holds under its name, so it no longer depends on the
  collector at all. Measured with the collector disabled, where all thirteen phantoms are
  present: the gate passes.
- **The docs sweep compiles the FILES too, and there are 109 of them.** A third
  collector, `--only files`: nothing compiled a `.sushi` file under `docs/` before it,
  because one collector reads fences out of Markdown and the other compiles fences OUT OF
  a file (#547). Three files had been broken for two phases of the handles epic before
  anybody noticed. Two rules make the whole corpus pass with no marker on a single file: a
  file with no `fn main(` at the start of a line is a LIBRARY and is built as one
  (`--lib`), so "no main" is a category and never drift, and every library of a directory
  is built BEFORE that directory's programs into a temporary directory the programs get on
  `SUSHI_LIB_PATH` -- which is what checks the tutorial's `use <lib/guidelib>` page end to
  end, against the library the page ships. A file is compiled and never run, exit 1 is a
  PASS as everywhere else in the sweep, and the escape hatch is the same vocabulary in a
  comment of the file's leading block (`# docs-sweep: skip (reason)`,
  `# docs-sweep: error CExxxx`). Every page's `--8<--` snippet include is checked and
  COUNTED, so a page naming a file that is not on disk fails and the summary says the
  check ran. Output and cache go to a temporary directory, so a sweep leaves the tree
  clean. The attribute vocabulary now has ONE reader that the fence and the file both
  call.
- **A release no longer waits for the cross-platform suite, and one gate decides for
  every job.** `pyproject.toml` and `uv.lock` are inside the workflow's code filter and
  have to be -- a dependency, a ruff rule, `requires-python` and the hatch packaging
  table each decide whether the compiler still builds and still passes. A release PR
  touches exactly those two files and changes exactly the version, which decides nothing,
  so it was paying for the full Linux and macOS suites to re-prove the commit it was cut
  from.

  `.github/scripts/version_bump_only.py` tells the two apart. It parses both sides,
  sets the version aside, and asks whether anything is left, so a reordered table or a
  new comment rides along and any real edit does not. It fails closed: a file that will
  not parse, a base blob git cannot produce, or a manifest with no version all answer
  "run the suite". A push to main and the merge queue are never skipped, so main is still
  proved in full and the badges still read the run that gated it.

  The path filter itself was written out six times, once per job, each deciding for
  itself; it is one `changes` job now whose output the others read.

## [0.12.0] - 2026-08-29

Two libraries written in Sushi itself, and the distribution form that carries them:
a `.slib` is now Sushi source plus an index, so one library file works on every
platform, and `use <compression/zlib>` is a complete DEFLATE codec with no C behind it.

And a unit can now keep something to itself. `public` reaches every declaration that has
a name, private is the default, and a public signature may not hand out a private type --
so a library exports what it means to export and nothing else.

A unit is also a namespace now. `use "math" as m` puts what the import brings behind a
dot, a unit sees what it imported and no further, and two units may each declare one
`helper` -- so a name says where it came from, and one program's names stop crowding
another's.

A declaration can also carry its own documentation. `##: ... :##` is part of the
declaration, the compiler checks it against the signature it describes, and
`--lib-info --docs` prints it -- so a library says what it does in the file that
defines it.

### Added
- **A static call composes through an alias.** `use <collections/hashmap> as hm` gates
  the name, so the static obeys it like the type does: `hm.HashMap.new()` is the
  qualified form, and the bare `HashMap.new()` behind an aliased import is refused
  exactly as the bare type is, with the same help line. A flat import changes nothing,
  and `List.new()` and `f64.from_bits(b)` stay bare, because nothing imports those
  names.

  ```sushi
  use <collections/hashmap> as hm

  fn main() i32:
      let hm.HashMap@(i32, string) m = hm.HashMap.new()
      m.free()
      return Result.Ok(0)
  ```

- **A constant can interpolate.** A string constant takes holes, and a hole takes any
  constant expression -- another constant, arithmetic, a cast. Each hole prints exactly
  as the same expression prints at run time, an integer at its declared width and a
  float as `%g`, so a constant and a body never disagree about a value's text. A call in
  a hole is still CE0108, like a call anywhere else in a constant.

- **A library that extends a type it does not declare is told so.** `CW3003`, at `--lib`
  build time only: the method name is claimed on that type for every consumer, and a
  second library claiming it makes the two unusable together. A builtin target is not
  exempt -- `i32` is the most collidable type there is -- and a perk implementation never
  warns, because the consumer's own implementation is the sanctioned override. An
  extension inside an ordinary program stays silent. The manifest records the claims as
  `foreign_extensions`, and `--lib-info` prints them under `Foreign Extensions`. When two
  UNITS extend one type with one method name, `CE0101` is relational now: a note names
  each unit, and no side is blamed.

- **`public` reaches every declaration, and private is the default.** The marker used to
  reach one declaration out of six. A `const`, a `struct`, an `enum` and a `perk` carry it
  now, and each of the five is private to the unit that declares it unless it says
  otherwise. `public const` was a parse error; it is the spelling.

  ```sushi
  public const i32 MAX_DEPTH = 32     # another unit may read it
  const i32 SCRATCH = 4096            # this unit only

  public struct Point:                # another unit may name the type
      i32 x

  enum Cursor:                        # this unit only
      Start
  ```

  An enum VARIANT carries no marker: it is as visible as its enum, because a private
  variant would make a total `match` unwritable across a unit boundary. An extension and a
  perk implementation carry none either -- each is exactly as visible as the type it is
  attached to, so nothing is threaded into method resolution and `extend i32 squared()`
  stays public because `i32` is. Writing `public` on an implementation method is
  **CE6103**.

  A private PERK hides the contract, not the method. Another unit may not implement it and
  may not constrain a type parameter with it (**CE4011**), while a method it provides stays
  callable on any type you publish.

  **A public thing may not hand out a private one.** A public signature that names a
  private type is **CE3009**, and a public constraint that names a private perk is
  **CE3010** -- covering a return, an error arm, a parameter, a constant's type, a public
  struct's field and a public enum's variant payload. A single-unit file never notices any
  of this: an extension on a builtin inherits no marker, so it promises nothing.

  A `.slib` exports what it marks. Three manifest extractors had no gate at all, so a
  decoder detail shipped as frozen API and `--lib-info` printed its whole field layout;
  `zlib` goes from 19 exported names to 7. What a library keeps is NAMED, so a consumer
  writing the name hears "private struct, defined in that library" and not "unknown type".
  A private type a public generic's body needs still travels, in the export closure, and
  the consumer still cannot name it. The manifest protocol is 2.1, so an older `.slib` is
  rebuilt.

  Closes #466. The design and the reasoning for each ruling are
  `docs/design/visibility.md`.

- **A range element in an array literal, and a run-time count in `from()`.** An element can
  already fill more than one slot with `value; count`. It can now be a RANGE, and the count
  no longer has to be readable at compile time.

  ```sushi
  let i32[6] table   = [0..=5]           # 0 1 2 3 4 5
  let i32[]  down    = from([5..0])      # 5 4 3 2 1, the direction `foreach` uses
  let i32[]  mixed   = from([-1, 0..3, 99])

  fn zeros(i32 n) i32[]:
      return Result.Ok(from([0; n]))     # a length known only at run time
  ```

  **Where a count must be readable depends on the position, not on the element.** A fixed
  array's length is part of its TYPE and a constant's evaluator needs the values, so both
  still need a count the compiler can read. A `from()` array carries its length in its
  descriptor, so a count or a bound there may be any `i32` expression. A bound that is not
  readable where it must be is **CE2019**, and so is a readable range that yields nothing;
  a range carrying a repeat count is **CE2020**. A run-time count that is negative is
  clamped to zero and gives the same empty array a zero count gives.

  A readable count never pays for the run-time mechanism. llvmlite does not fold, so a
  short readable range emits literal stores with no arithmetic, a longer one walks a
  constant trip count, and only an unreadable one computes anything.

- **A bulk array copy: `.extend()`, `.extend_range()` and `.ss()`.** Copying a range of one
  array into another had no spelling, so every site wrote an element loop and paid a bounds
  check, a capacity check and an amortized realloc per element.

  ```sushi
  out.extend(body)                  # append all of body
  out.extend_range(src, pos, len)   # append a range, no temporary
  let i32[] part = src.s(2, 5)      # a fresh array, by exclusive END index
  let i32[] same = src.ss(2, 3)     # the same, by LENGTH
  ```

  Four spellings over ONE emitter: `extend` is `extend_range(src, 0, src.len())`, `s(a, b)`
  is `ss(a, b - a)`, and `.ss()` is a fresh array of a run-time length plus the same range
  copy. `.s()` and `.ss()` are named for `string.s(start, end)` and
  `string.ss(start, length)`, which already mean this for text.

  A range outside the source is CLAMPED, exactly as it is for the string twins: a start
  before the beginning becomes 0, a start past the end gives an empty array, a run past the
  end stops at the end, and an end before the start gives an empty array. That is unlike
  `arr[i]`, which traps -- an index names ONE element and either has it or does not, while a
  range asks for what overlaps and can always answer.

  The source is a **borrow**, and every copied slot takes its own `copy_out` -- one value
  and N slots, or N values and N slots, is the same rule. A plain element type copies with a
  `memcpy`. The destination grows once, to exactly the length it needs. A source that
  aliases its destination is **CE2430** -- growing the destination may reallocate the buffer
  the copy is reading.

  `compression/zlib` loses 30 lines of hand-rolled loops, five copies and two fills.

- **A binary library's public constants reach the consumer.** `--lib-info` printed them
  and nothing could read them: the manifest carried a name and a type, and a constant has
  no body to link, so `LIMIT` next to a linked binary library was `CE1001`. Each published
  constant now carries its own declaration source, and the consumer registers it exactly as
  the export closure's private constants have always been registered.

  ```sushi
  # lib.sushi, built with --lib-kind binary
  public const i32 LIMIT = 100

  # main.sushi
  use <lib/lib>
  println("{LIMIT}")                  # 100
  ```

  A consumer's own constant of the published name is **CE0105**, the answer a source
  library gives for the same program. A constant the library KEEPS is **CE3005** and no
  longer `CE1001`: the manifest records the name, so "not yours" is the true sentence and
  "no such name" was not.

- **`use ... as`, a qualified name, and a scope that stops at the import.** A `use` put a
  whole unit into one flat namespace for the whole program, and nothing could say which
  unit a name came from. An import binds a namespace now, and the unit that wrote the
  `use` is the unit that sees it.

  ```sushi
  use "geometry" as geo
  use <math>

  fn area(geo.Vec v) i32:                  # a type, and `let geo.Vec v = ...`
      let geo.Sign s = geo.Sign.Plus       # a constructor
      match s:                             # and a match arm
          geo.Sign.Plus -> return Result.Ok(v.x * v.y)
          geo.Sign.Minus -> return Result.Ok(0)
  ```

  `as` decides WHERE the names land: an aliased import puts nothing into the flat scope,
  so a unit may declare `sin` beside `use <math> as std_math` and call both. The dot works
  in every position where a name is written -- a type, a constructor, a match arm, a perk
  constraint, a value and a call. The one refusal is a fixed array's size (**CE2099**),
  because a size is read while the unit's own AST is built.

  A `fn` and a `const` carry the unit that declared them, so **two units may each declare
  one `helper`**, and each unit's call answers itself. Two units may also export one name:
  writing it bare with two candidates is **CE3012** at the use, with a note at each
  candidate, and an alias is the answer. A unit's own declaration always wins, `use <math>`
  included, so your own `sin` is the `sin` your unit calls. A TYPE is still one name for
  the whole program.

  New codes: **CE3012** (two candidates), **CE3013** (the alias is taken), **CE3014** (a
  `use` below a declaration), **CW3004** (`as` bound an empty namespace). **CE3003**
  retires: two libraries that both export `sine` are usable together now, and the refusal
  stands at the ambiguous use instead of over the whole program. **CE3011** narrows to a
  TYPE, so a consumer may declare a function beside a library's private one.

  Closes #490, #487 and #503. The design is `docs/design/unit-namespaces.md`.

- **`--color=always|never|auto`, and one colour decision behind it.** Everything the
  compiler prints to a terminal -- a diagnostic, the version banner and the `--lib-info`
  report -- now reads one ladder: the flag, then `NO_COLOR` (present at any value, which
  is no-color.org's rule), then `CLICOLOR_FORCE`, then `TERM=dumb`, then whether the
  stream is a terminal.

  Three sites is what made this a seam. The diagnostics implemented three of the five
  rungs and the banner implemented one, so `NO_COLOR` silenced every diagnostic and left
  the banner above them painted.

  **The `--lib-info` report is coloured**: a section header and a symbol name bold, a
  count and a size dim, a tag keyword blue and a parameter name cyan, and prose left
  alone. Sixteen colours only -- the report has seven kinds of thing in it, so
  256-colour buys nothing and `COLORTERM` needs no reading. Colour changes no text:
  strip the escapes and the plain report comes back byte for byte.
- **`is_terminal()` on `stdin`, `stdout` and `stderr`.** A program can ask whether a
  stream is attached to a terminal, which is what a tool needs before it decides to use
  colour. The answer is about that stream alone: output piped into a pager still leaves a
  terminal on `stderr`.

  It returns a bare `bool`, because the question has no failure -- `isatty` answers 0 for
  "not a terminal" and sets `ENOTTY`, which is the same answer. The name is `is_terminal`
  and not `is_tty`: "tty" abbreviates teletype, a device file and an era, and the plain
  word matches the `is_empty` / `is_ok` / `is_err` shape the rest of the library uses.

  This is the first stdio method valid on all three streams -- the rest of the table is
  split, with `stdin` reading and the other two writing -- so the validator, the generator
  and the emitter each resolve it before the split rather than three times over.

  A free `isatty(i32 fd)` was rejected. The language hides file descriptors completely, so
  a function taking a raw fd would be the only place a number stands for a stream.
- **The compiler understands documentation blocks: `##: ... :##`**. A doc block is part of
  the declaration, not a comment near it: the grammar sees it, the AST carries it, and the
  compiler checks what it says against the declaration beside it.

  One construct serves three positions -- above a declaration, first in a body, or first in
  a file, where it documents the unit. A block attaches to the declaration on the NEXT line,
  which is Go's rule; a blank line or a `#` comment breaks the attachment, and a block that
  attaches to nothing is **CW7001**. The text is dedented and not reflowed, so a block
  written inside a body renders flush and a fenced example keeps its own indent.

  The delimiters are asymmetric on purpose, and that is what lets the compiler say which
  mistake was made: an opener with no closer is **CE6011**, a closer with no opener is
  **CE6012**, and a line-initial `##:` inside a block is **CE6013**, reported at the inner
  opener with a note on the outer one. The closer is line-initial or the block is a
  one-liner, so a lazy match can no longer swallow the declarations between two blocks.

  Four tags are recognised, each an ordinary Markdown list item: `- Parameter <name>:`,
  `- Returns:`, `- Errors:` and `- Example:`. A new `docs` pass checks them: a tag that
  names no parameter of this callable is **CE7001**, one parameter documented twice is
  **CE7002**, a second `- Returns:` or `- Errors:` is **CE7003**, and a keyword within two
  edits of a real one is a typo rather than prose, **CE7004** with the tag it meant. A block
  in a body that is not the first item is **CE7005**, and a declaration documented both from
  above and from inside its body is **CE7006**.

  **A library carries the text.** Every `.slib` record that names a symbol an author can
  document gains an optional `doc` key -- a public function, a public constant, a struct and
  each of its fields, an enum and each of its variants, a generic function, struct or enum, a
  perk, a perk implementation and each of its methods -- and a `unit_docs` map beside `units`
  carries each unit's own block. The record holds the block in parsed parts: `summary`,
  `body`, a `params` map keyed by parameter name, `returns` and `errors`. Every field is
  optional and the whole key is absent when a symbol has no block, so the container version
  does not move and an undocumented library grows by nothing.

  **`--lib-info --docs` prints the block** under the symbol it documents, indented two
  spaces, in both implementations -- the Python fallback and the Sushi-written
  `toolchain/bin/slib-info` -- and the two are locked byte for byte in both modes. The
  blocks are opt-in because prose is what makes a report long: a library of forty
  documented functions runs to ten screens with them and one and a half without, so a
  plain `--lib-info` is the API surface and `--docs` is the manual. The switch is spelled
  the same at both ends and travels through the delegation as itself, and the tool answers
  `--help` on its own.

  **The documented report has room to breathe.** A blank line before the first tag, one
  between tags, one closing each record, and a hanging indent under a wrapped tag's TEXT
  rather than under its dash. Measured on a realistic library -- 40 documented functions,
  8 structs, 16 fields -- the report is ten terminal screens with no blank line anywhere
  between one symbol and the next, and whitespace is the only thing that makes a stream
  that long scannable. Nothing is reflowed: a tag wraps where the author wrote a newline
  and nowhere else, which is what keeps a fenced example intact. A symbol with no block
  still prints as one bare line, so the plain report stays exactly as dense as it was.

  **Inline Markdown renders, and an example finally prints.** On a terminal `` `code` ``
  is cyan, `**bold**` is bold and `*italic*` is italic, each with its marks removed; a
  captured report keeps every mark, so nothing piped into a file loses the signal that
  `` `spin_up` `` is a symbol. The subset is closed and everything outside it -- a link, a
  table, a heading, a nested list -- prints as it was written, which is what every
  construct did before. The scanner leaves prose alone: a mark that never closes is
  punctuation, an empty span is punctuation, and `2 * 3 * 4` stays arithmetic.

  An `- Example:` prints last, with the tag's own text as its caption and the code
  indented under it and dim. The caption is new in the index -- the library carried the
  code alone -- and it pairs with its code by position.

  Parameters print in DECLARATION order, and not in the order the block documents them. The
  report also gained a second thing, which prints either way: a parameter's `nom` mode now
  shows beside its type. That is the one mode a type cannot spell; `peek` and `poke` were
  always part of the type string.

  Two things do not travel in the index: an extension has no manifest record of any kind,
  and a private symbol carries no doc because it is not part of the documented API.

  The index is bigger for it, and that is expected rather than a cost to weigh. Measured on a
  stdlib-sized library of 83 documented symbols, it grew from 5,787 to 22,578 bytes -- about
  200 bytes a symbol, of which 35 is msgpack framing. The metadata blob is plain text and
  uncompressed today; compressing it is its own change.

  **The toolchain runs the examples.** An `- Example:` tag introduces a fenced code block,
  and `python tests/docs_sweep.py` compiles and runs it -- an example that stops compiling
  is documentation that has drifted, and this is what says so. The sweep grew a second
  collector for it and a `--only {all,docs,examples}` selector; it stays a by-hand tool and
  deliberately not a CI job.

  The block is now PARTITIONED before its tags are read, which removes three silent
  defects: a line-initial `- Returns:` inside example code was read as a tag and truncated
  the example there, a blank line inside a fence ended the tag that introduced it, and the
  fold that joins a tag's continuation lines destroyed the indentation a program needs. An
  example is its own structure, kept verbatim, and many `- Example:` tags are legal.

  Two new codes, both always on, because each is a claim that contradicts itself: a tag
  with no fenced block after it is **CE7007**, and a fence a block's own `:##` truncates is
  **CE7008**. An example that is merely ABSENT stays a matter of policy.

  A snippet with no `fn main(` is wrapped -- two lines of intent stay two lines. It goes
  into a helper and a generated `main` matches on the result, so an example whose `??` fails
  exits non-zero without a bare `??` in `main` to warn about. Every `use` line is hoisted,
  because a `use` inside a body does not parse. A snippet that declares its own `main` is
  compiled as written. The instruction to the harness rides on the fence itself, because a
  `.sushi` file cannot carry an HTML comment: ` ```sushi ` runs, `no_run` compiles only,
  `skip (reason)` does neither, and `error CExxxx` must exit 2 and name every code.

  An example is compiled from OUTSIDE the unit it documents, the way a Rust doctest links
  its crate. Two things are then out of reach and each is a printed, counted SKIP rather
  than a failure: a private declaration, which the generated file cannot call, and a unit
  that declares `main`, which cannot be imported beside a second one. An example that calls
  what a reader cannot call is not documentation, so the answer to the first is `public`
  and not a second mechanism.

  A `.slib` carries the code. The `doc` record gained an `examples` array -- the code of
  each example in source order, the fence attributes left behind, because an attribute is a
  harness instruction and not documentation. Measured on a three-example library: 184 bytes,
  of which 148 is the code the author wrote and 36 is framing, 12 bytes an example.
  `--lib-info` prints none of it; a fenced program inside a plain dump would bury the
  signature the reader came for.

  Two fixes came with it. A doc-block mistake in a bundled Sushi-source stdlib module was
  reported in every program that imported the module, against code the user never wrote --
  measured with a `CW7001` in `collections/iter.sushi`; the module now carries a
  provenance, like a source library's unit, so the diagnostic reaches us and not a user.
  And the syntax highlighter had no rule for a doc block at all: `#.*$` took the opening
  `##:` line and the code rules took the rest of the block.

  **`--warn-missing-docs` says what is missing.** Every check above is always on, because
  each one finds a claim that CONTRADICTS the declaration beside it. What a block leaves
  OUT is policy, so it waits for one opt-in flag, and a codebase that has not been
  documented yet does not become a wall of warnings on the day the feature lands.

  Five warnings behind the switch. A declaration with no block is **CW7002**; a documented
  callable with a parameter no `- Parameter` tag names is **CW7003**; a documented callable
  that returns a value with no `- Returns:` is **CW7004**; a documented function that
  declares `| E` with no `- Errors:` is **CW7005**; and a unit with no block of its own is
  **CW7006** -- a unit block travels in the `.slib` as `unit_docs`, so a library whose units
  say nothing is the first hole a reader meets.

  A private declaration warns too. The `public` marker is not the test, because an internal
  API is documented surface as much as an exported one. A struct field and an enum variant
  are each asked on their own, because each carries its own `doc` key in the manifest and
  `--lib-info` prints each one under its owner.

  Two exemptions, and nothing else. `fn main()` is nobody's API, and a library cannot
  declare one at all. An `unsafe external` block and the declarations inside it carry
  `because "..."`, which acknowledges the contract that matters at that seam.

  A block lint presupposes a block: CW7003, CW7004 and CW7005 fire only where a block
  already exists, so a declaration with none collects CW7002 and stops. One omission stays
  one diagnostic. A library's units are never linted, either way.

  A `.sushi` test fixture can turn a compiler flag on now. The runner gained a
  `COMPILER_FLAGS:` directive, which appends to the `sushic` command line; a flag the runner
  owns -- `-o`, `--lib`, `--lib-info`, `--clean-cache`, `--build-stdlib`, `--cache-dir` --
  is refused. Without it a flag-gated diagnostic had no fixture at all.

  `docs/documentation-blocks.md` is the reference and `docs/design/documentation.md` carries
  the phases that follow.
- **An array literal element may repeat: `[value; count]`** (#446). A table of one value
  no longer has to be spelled out or built at run time. The form is an ELEMENT form, so
  runs mix with plain elements and repeat within one literal: `[0; 19]`, `[1, 0;3, 9, 7]`,
  and the RFC 1951 fixed literal code as `[8;144, 9;112, 7;24, 8;8]` on one line. It works
  in a `const`, in a fixed local, and inside `from(...)`.

  The count is a positive integer the compiler reads: a literal in any base, an integer
  constant, or an expression of them. Unlike a fixed array's SIZE, it is read at the
  typecheck pass rather than while the AST is built, so it may name a constant of another
  unit. A count that is not a count -- zero, negative, or unreadable -- is **CE2017**.

  The value is evaluated once and copied, so the element type must copy. Repeating a type
  that owns heap memory would need a deep copy per slot and `.clone()` is the only deep
  copy in Sushi, so it is **CE2018**.

  A long run emits a counted loop, never a line of stores: `from([-1; 32768])` is 223 lines
  of IR with one store in it. **CE2011** now compares the EXPANDED count, and when a literal
  has runs it lists each one with the absolute span it fills. That listing is what the count
  form otherwise lacks -- a literal one element short gives the compiler no way to know
  which run is wrong, since either could be, so it prints what it does know and the reader
  matches a boundary against it.

  Ruled in `docs/design/compile-time-evaluation.md`. The measurement behind the ruling: every
  long table in the repository is a run of one value, so this closes them all and Sushi needs
  no constant function or compile-time loop yet.
- **`<`, `>`, `<=` and `>=` order two strings, and a comparison now decides its operands**
  (#449). The four order operators read the UTF-8 bytes, which is what Rust and Go do:
  `memcmp` over the common prefix, then the length as the tiebreak, so `"apple" < "apples"`
  is true and `"Zoo" < "apple"` is true because a capital is a lower byte. This is a byte
  order and never a collation -- it does not normalize, so the two spellings of `é` are
  neither equal nor adjacent, and a list a person reads still needs a locale-aware
  comparison. Both a variable and a literal work on either side, and a constant folds the
  same answer a body computes.

  The crash this closes was one hole in a wider one: the typecheck pass never asked what a
  comparison may compare, so every pair it did not look at reached the backend and tried to
  compare a string, a struct, an enum or an array value as an `i32`. `"a" < "b"` was
  **CE0000**, and `string < i32`, `struct == struct`, `enum == enum` and `i32[] < i32[]`
  were each **CE0017** -- four internal errors telling the user to report a compiler bug for
  ordinary invalid code. One closed rule now answers all six operators: equality takes the
  numeric types, `bool` and `string`, an order takes the numeric types and `string`, a mixed
  pair is **CE2513** and a type carrying no such comparison is **CE2514**, which names the
  escape (`match` for an enum, the fields for a struct). Two numeric widths keep CE2510.

  A `bool` deliberately loses its order. It compiled quietly before and answered
  `false < true`, where the code almost always meant `!=` or a missing `and`. Rust and Go
  both accept it; Sushi does not.

- **A constant can index an array constant, and can compare two bools or two strings** (#441).
  `const i32 SMALLEST = PRIMES[0]` folds, because every element of an array constant is
  already an evaluated value. A bound is checked while compiling -- a constant cannot trap --
  so past the end is **CE2012** and a negative index is **CE2056**. `==` and `!=` on two bools
  and on two strings fold as well; both work at run time and only the constant evaluator
  refused them. Ordering two strings was still rejected here, and #449 has since made it
  work in a constant and in a body alike.

  `+` on two strings in a constant now reports **CE2509**, the code the rest of the language
  reports, in place of CE0110 "arithmetic on non-numeric type". Sushi has no concatenation
  operator anywhere -- interpolation is the way to combine strings -- so the old wording read
  as a constant-only limit rather than the language rule it is. Interpolation inside a
  constant is still not evaluated (#447), and there is still no compile-time loop, so a
  generated table has to be spelled out (#446).

- **A fixed array's size may be written in any base, or name a constant** (#439, #440). The
  grammar took a decimal literal and nothing else, so `u8[0x100]` came back as
  `CE6001: unexpected token '0x100'` while `u8[256]`, the same size, compiled. Every base a
  numeric literal has now works, with the underscore rule (CE6006) and the C-octal rule
  (CE2071) applying exactly as they do to a literal anywhere else, because the size goes
  through the same token seam.

  A size may also name an integer constant, so a size that repeats across declarations can
  be written once: `const i32 MAX_BITS = 15` then `i32[MAX_BITS]`, in a local, a struct
  field, a parameter or a return type. The constant may be an expression
  (`HALF * 2`) and may name another constant, because the real constant evaluator reads it.
  It must be declared in the SAME unit: a size is read while that unit's AST is built, long
  before any pass holds a program-wide constant table, so a constant next door is reachable
  as a value but not as a size. That limit is now in the Known Limitations list, where #440
  asked for it.

  A size that cannot count elements is **CE2099**, one code carrying the reason: an unknown
  name, a constant that is not an integer, or a zero. A zero used to leave the type unbuilt
  and surface as CE2007, a missing type annotation on a line that has one. A zero-length
  array stays illegal -- ruled, not overlooked.

- **`use <compression/zlib>`: DEFLATE and the zlib container, written in Sushi.** No C
  library and no FFI -- the whole codec is Sushi. `zlib_compress` and `zlib_uncompress`
  handle the RFC 1950 container with its Adler-32 trailer; `deflate_raw` and
  `inflate_raw` handle a bare RFC 1951 stream; `adler32` is the checksum on its own.
  Errors are values: `ZError` carries the byte offset, the symbol or the two checksums
  that explain the failure, and `zlib_error_text` renders any of them as one stable line.

  The decoder is complete -- stored, fixed Huffman and dynamic Huffman blocks -- so it
  reads anything a conforming encoder writes. It follows puff.c, so a Huffman code is a
  count per bit length plus the symbols sorted by length, and needs only flat integer
  arrays. The encoder emits stored and fixed-Huffman blocks with an LZ77 hash-chain
  matcher, and falls back to stored when coding would make the data bigger, so the output
  never exceeds the input by more than five bytes per 65535. It never emits a dynamic
  Huffman block, so its ratio is short of a full encoder's: about 1.2x `zlib -6` on prose.

  Validated differentially against Python `zlib` in both directions
  (`tests/unit/test_zlib_differential.py`, 318 cases): every stream Sushi writes is read
  back by a real zlib, and every stream a real zlib writes is read back by Sushi.

- **Source is the primary distribution form for a Sushi library.** A `.slib` carries the
  complete source text of its units next to the MessagePack index, and the consumer
  compiles those units and caches their object files. One artifact works on every
  platform, because text has no target triple. No AOT-compiled language ships a portable
  binary library: Rust, Go and Zig ship source, Apple ships per-platform slices, and only
  bytecode ecosystems have portable binaries. Sushi had already crossed half the line --
  a generic can never be pre-compiled, so generics always travelled as source text, and
  the compiler already compiled bundled stdlib modules that arrive as text. The design is
  `docs/design/libraries.md`.
- **`--lib-kind {source,binary,hybrid}`**, defaulting to `source`. Binary distribution is
  the opt-in and keeps the old behaviour exactly: concrete bodies as bitcode, generics as
  source slices. It buys less than it looks: a binary library still carries the source of
  its generics, because monomorphization needs the consumer's type arguments, so only
  concrete bodies are hidden.
- **A library states its own version.** `--lib-version X.Y.Z` supplies it, unless a
  `nori.toml` beside the sources does; the manifest never recorded one before, because
  `library_name` came from the output filename and nothing stated a version at all.
  Neither present is **CE3505**, and so is a `--lib-version` that contradicts the
  `nori.toml` -- silently preferring one would let a package ship under a version it does
  not claim.
- **A library states which compilers can build it.** A source library is compiled by the
  CONSUMER's compiler, so one that built cleanly under 0.11 can fail under 0.12. That is
  the standard cost of source distribution and it is not fixable, only declarable. Every
  build stamps `requires_compiler`, by default `~<major>.<minor>` of the building
  compiler, because pre-1.0 semver makes the minor the breaking unit. A consumer outside
  that range is **CE3503**, a hard error rather than a warning: an incompatibility that is
  only warned about surfaces later as a confusing error inside library source the consumer
  never wrote. The escape is **`--ignore-compiler-version`**, build-wide and obviously
  temporary.
- **`sushi_lang/internals/semver.py`**: `Version` with parsing and ordering, and a
  constraint matcher covering exact, `~X.Y`, caret and comparator ranges. It sits in
  `internals` rather than `packager` because the compiler needs it on the library-load
  path; the Nori resolver reuses it rather than growing a second implementation.
- **`--lib-info` reports the version-4 fields.** The report states the kind, the library
  version, the compiler constraint and the unit index, and prints only the lines the kind
  can answer for: no `Platform` and no `Bitcode` for a source library, no `Source` for a
  binary one. Both readers changed together -- the Sushi tool `toolchain/src/slib_info.sushi`
  and the Python fallback -- and `tests/unit/test_slib_info_parity.py` locks them to the
  same bytes.
- **`slib_sizes` in `use <toolchain/slib>`**, which reads the length of both payload
  sections in one pass and never reads a blob. `slib_bitcode_size` is now one line on top
  of it.
- **CE3506**, the source section's sibling of CE3510 and CE3511. One truncation code per
  section, because the message names which section is short, and that is what tells a
  reader where the file was cut.

### Changed
- **Scope is per unit, and it is not transitive.** This is the one change here that stops
  a program compiling. A unit sees its own declarations, plus what its OWN `use` statements
  bring, and nothing else. An import is not re-exported: `top` importing `mid` no longer
  reaches what `mid` imported, and `use "geometry" as geo` reaches what `geometry`
  DECLARES.

  A registry stdlib module and the built-in generic it activates follow the same rule, so
  `use <math>` in one unit no longer answers a `sqrt` in another, and `HashMap` needs the
  import in the unit that names it. An `unsafe external` namespace is bound in the unit
  that DECLARES the block.

  **To name a type, import the unit that declares it.** A public signature may name a type
  its caller cannot write, and a `let` needs a written type, so the caller adds the import
  the name asks for. A name out of scope is refused as "no such name" -- **CE2008**,
  **CE2001** or **CE1001** -- with a help line that names the import which would bring it.

- **CE2018 retires: a repeated value may own heap memory.** `[towel; 3]` was refused
  because N copies of an owning value would need N-1 deep copies and the compiler never
  inserts one. That stopped being true when `.fill()` gained a per-slot `copy_out`, and the
  language answered one question two ways: `a.fill(towel)` was legal beside
  `from([towel; 2])`, which was not.

  A repeated value is now a **borrow**, as `.fill()`'s argument is, and every slot takes its
  own copy. A run has one value and N slots, so it has no single position to consume into --
  the general rule is that a bulk write borrows its source. A plain element still consumes,
  because it still occupies one slot.

- **A diagnostic that spans a whole construct is rendered without a caret, and a help
  is rendered inside the box.** A caret separates one thing from the rest of its line.
  When the span covers a whole construct there is nothing to separate, and the header
  already carries the line and column, so `CW7001`, `CE7005` and `CE7006` now report the
  location alone. A help used to hang below the box in the plain-text form even when the
  box was drawn; it now sits inside it, wrapped. The label stays, because a note with no
  location is a fact and a help is advice, and inside the box nothing else tells them
  apart. The plain renderer, which is what a pipe and every test sees, is unchanged.
- **A constant's type mismatch marks the assignment, not the declaration.** `CE2002` was
  handed the declaration's own span, where the `let` path hands it the value's, so
  `const str x = "FOO"` marked from `const` to the end of the line. It now marks
  `x = "FOO"`: the declared type is not the half that is wrong, and it already carries a
  note of its own on the same diagnostic.
- **`compression/zlib` is rewritten onto the language it now has.** The module landed
  before four of the fixes in this release and carried a workaround for each. It opened
  with a CAUTION block telling the reader that a bitwise operator truncates in silence and
  to cast every operand -- the opposite of what #438 made true -- and it pointed at an
  untracked working document from a file that ships to users.

  Six fill loops become one repeated element each: the RFC 1951 fixed literal code is
  `from([8;144, 9;112, 7;24, 8;8])` instead of four `while` loops and 288 bounds-checked
  appends, and the encoder's 32768-entry hash head is `from([-1; 32768])`. Since Sushi has
  no module-level state, `zfixed_lit` and `zfixed_dist` run once per fixed block in a
  stream, so this is about 700 appends per block replaced by two allocations and six
  counted fills. Two fills keep their loop, and say why in a comment: their length is the
  input size or a parameter, so no count is readable at compile time.

  The encoder stops scanning for a code. `zlen_index` walked a 29-entry base table
  backwards and `zdist_index` a 30-entry one, once per emitted match. The inverse tables
  are now written directly -- 256 slots in 29 runs for the length code, and the range split
  zlib'"'"'s own encoder uses for the distance code, 256 slots in 16 runs each side -- so a
  lookup is one array read. Both keep their range check and their `ZError` channel, and a
  program compares every table against the scan it replaces across all 256 lengths and all
  32768 distances: no disagreement.

  Five shift counts drop a cast that #438 made unnecessary, since a shift count'"'"'s type is
  free; the operand casts stay, because CE2510 requires them. `zinflate_lengths` reads its
  three repeat symbols with a `match`, the form `inflate_raw` already used for the block
  type. No behaviour changes: 354 differential cases against Python zlib pass in both
  directions, over both containers.
- **An operation the compiler reads computes at the declared width, and a result that
  leaves the type is CE2077** (#446, Ruling 1 of `docs/design/compile-time-evaluation.md`).
  The evaluator held a Python integer of unlimited size and stamped the exact result with
  the type of the left operand, so `const u8 A = 200 + 100` held 300 while the program
  printed 44. Truncation hid that for `+`, `-`, `*`, `<<` and `~`, and exposed it wherever
  something read the held value: `A as u32` was 300, `A > 255` was true, and
  `(200 + 100) / 2` was 150 in a constant and 22 in a body.

  Sushi now follows Rust. The overflow-checked operators are `+`, `-`, `*`, `/`, `%` and
  unary minus, and each reports **CE2077** with the operator, the value and the type;
  division and unary minus have one case each, the smallest signed value. The width-defined
  operators -- `~`, `&`, `|`, `^`, `<<`, `>>` -- compute at the width and never report,
  because the bits that leave the type are lost by design. A cast is the escape and
  truncates. This is a breaking change: `let u8 x = 200 + 100` no longer compiles, and no
  test in the suite of 1782 needed a change for it.

  Two divergences close with it. A held value is now inside its own range, so a right shift
  of an unsigned constant no longer fills from a sign bit the type does not have --
  `~(0 as u32) >> 1` was 4294967295 and is 2147483647, which is what a body always read.
  And a cast in a constant truncates as the machine does, so `300 as u8` holds 44 rather
  than 300. One consequence for #447: a constant now always holds a value its type can
  hold, so interpolation in a constant has nothing left to reconcile.
- **The `.slib` container is at version 4.** `SPARE_1` and `SPARE_2` became `FLAGS` and
  `KIND`, so the fixed 52-byte header did not change size, and a length-prefixed source
  section sits between the metadata and the bitcode. `KIND` states which payload is
  present, so a reader can branch before it unpacks any MessagePack. `FLAGS` bit 0 is
  reserved for source compression and is always written as zero: Nori archives are already
  `tar.gz`, so the wire is compressed regardless. A version-3 file is **CE3509**; there is
  no upgrade shim, because Sushi has no users in the wild.
- **The platform gate applies to a binary library only.** `_check_library_platform` read
  one `platform` field and rejected the whole file, so a library carrying nothing
  platform-bound was refused anyway. **CE3504** is now never raised for a source library,
  and `--lib-info` prints no `Platform` line for one. That single condition is the whole
  cross-platform fix.
- **A bare `./sushic --lib` no longer builds.** A library must state a version, so a build
  with no `nori.toml` and no `--lib-version` is CE3505.
- **A source library's units are ordinary compilation units at the consumer.** They enter
  as `lib/<library>/<unit>`, so they can never collide with a consumer unit name; privacy
  stays the existing unit mechanism, with no new machinery; each one caches its own `.o`
  under `__sushi_cache__/units/lib/<library>/`, with the materialized source in
  `__sushi_cache__/libsrc/`. Four rules make it sound, and not one of them was in the
  plan -- each appeared when real libraries went through the new path: library units are
  COLLECTED first, because
  the compilation order puts dependents before dependencies; a consumer definition SHADOWS
  a library one silently, for functions, generics and perk impls, so `--lib-kind` changes
  distribution and never semantics; a monomorphized instance of a library generic goes
  home to the unit that DECLARED the generic, which makes its call to a library-private
  helper an intra-unit call and is what replaces the export closure; and that instance is
  folded into the unit's fingerprint, because which instances a library unit carries
  depends on what the consumer asked for and its own source hash cannot say so.
- **CE5007 cannot arise on the source path.** It exists because an export-closure private
  shares the consumer's flat namespace; namespaced units remove the shared namespace, and
  the instance-goes-home rule removes the need to ship privates at all.

- **A shift by a count that empties the type answers 0.** The count that CE2512 cannot
  read -- a loop index, a byte from a file -- used to reach LLVM as written, and a count
  at or above the width made the result poison: the program printed whatever the
  optimiser left behind, and on a signed `>>` the arm64 hardware answered with the value
  unchanged. A shift now has an answer everywhere. A count at or above the width moves
  every bit out, so the result is 0; an arithmetic right shift fills from the sign bit and
  leaves it behind, 0 for a positive value and -1 for a negative one; a negative count is
  out of range at the other end and answers the same way.

  This is Go's rule, chosen over the masking that Java and Rust-in-release expose, because
  masking answers `value << 8` on a u8 with the value itself -- a wrong answer that reads
  like a working shift, and one that silently aliases every eighth iteration of a
  byte-assembly loop onto the same result. Sushi now rejects more than any of the five
  languages measured at compile time, and leaves no undefined shift at run time.

  The range is read from the count as written, before it is narrowed to the value's width:
  a u64 count of 256 narrowed to a u8 is 0, which would have answered with the value
  unchanged. The shift itself is given a masked count so LLVM never emits an out-of-range
  shift, whose poison it is free to use. The cost is one compare and one conditional move,
  and nothing when the count is a constant -- a 5 MB zlib round trip measured 0.28s before
  and 0.28s after.

### Fixed
- **A bool in an interpolation hole prints `true`/`false`, whatever the hole holds.** A
  variable, a literal and a logical expression printed `1` while a method-call result
  printed `true`: the rendering followed the expression's SHAPE, because only a stamped
  call routed to the bool formatter. The semantic type decides now, on every path, and
  the constant evaluator renders a bool hole the same way.

- **A double-quoted string inside an interpolation hole is named for what it is.** The
  inner quote closes the outer literal, so the parse failed on a token nobody wrote.
  CE6001 and CE6002 now carry the shape and both escapes: single quotes inside the hole,
  or bind the expression to a local first.

- **Four diagnostics said the wrong thing, and a gate now forbids the class.** A perk
  arity error was emitted as CE2007 with another code's kwargs, an array bulk-copy arity
  error keyed its method name wrongly, and two missing-symbol sites raised CE0027 with
  CE0024's shape. A static check over every emit site now demands that call-site kwargs
  match the registered template exactly, and that no unformatted brace reaches an
  emitter.

- **Two units may each declare a generic function, and every instance knows its home**
  (#495, #494). A generic function now carries the unit that declared it, exactly as a
  concrete function does: two units' `twin@(T)` coexist, each unit's call reaches its
  own, and a monomorphized instance takes its declaring unit's symbol prefix
  (`main$twin__i32` beside `helper$twin__i32`), `internal` when the generic is private.
  Within one unit a duplicate stays CE0101. The same identity fixes a silent wrong
  answer in a binary library: the export closure ships one record per `(unit, name)` --
  two library units may each keep a private `helper` -- and every source-shipped
  template carries a `bindings` map from each free name in its body to the symbol the
  producer resolved, so a template can never call another unit's body. The templates
  schema moves to version 5, and a binary `.slib` built with the old schema is refused
  (CE3512) and must be rebuilt. A private generic in a helper unit, instantiated from
  its own unit, no longer dies with CE0000.

- **Two ordinary units may implement each other's perks.** A perk declared next door and
  implemented at home was `CE4003: unknown perk`, and the same shape across a `.slib`
  worked. Nothing about the perk was wrong: the compilation order puts a dependent before
  its dependency, so the perk table was empty when the implementation was collected. Every
  unit's perk DEFINITIONS are collected before any implementation now, which is the rule
  the library path had all along.

  ```sushi
  # helpers/traits.sushi
  public perk Heavy:
      fn weigh() i32

  # main.sushi
  use "helpers/traits"

  extend Pallet with Heavy:           # was CE4003
      fn weigh() i32:
          return self.crates
  ```

  A private perk next door answers **CE4011** now, which is the contract rule, and not
  "unknown perk". Two units declaring one perk name are still **CE4001**.

- **A contested name gets one diagnostic, and it is aimed at the right unit.** Two units
  declaring one name heard the duplicate AND a second diagnostic measuring the loser's own
  code against the winner's declaration: `CE3005` telling a unit it may not call the
  function it wrote itself, `CE2027` about a struct shape it never spelled, `CE2045` and
  `CE2040` about an enum it did not declare, or `CE2060` about a generic it never wrote.
  The loser of a contested name is recorded now, and no rule speaks about a declaration
  the unit did not write.

  A consumer that declares a name a source library declares PRIVATELY is refused cleanly
  with a new **CE3011**: one flat namespace means it collides with a name it cannot see, so
  renaming is its only move. The branch that used to let it try deleted the library's entry
  and registered no replacement, so the consumer lost its own declaration as well -- which
  is why a program's own `fn map` beside `use <collections/iter>` heard CE2060 about
  `iter`'s generic.

- **A consumer's own declaration answers its own call, and says it shadows.** A program may
  declare a name a library exports; that is the documented symbol priority. The frontend
  did not agree with the linker: every table merges first-wins and library units merge
  first, so the library's signature answered the consumer's call and a replacement with a
  different signature was refused with a spurious CE2009.

  It is safe because a private function has internal linkage -- the two are separate
  symbols, the consumer's call binds to its own definition and the library's body keeps
  calling its own -- and the one combination that could break the link, both public, is
  CE3003 already. A new **CW3002** says the name is shadowed, because it is legal and
  rarely intended.

- **A borrow and a function type reach the type funnel.** `fn look(peek Nope x)` printed
  `CE0020: unresolved type 'Nope' - semantic analysis should have caught this`, telling the
  user their program was a compiler bug; `fn apply(fn(Nope) -> i32 f)` compiled clean. Four
  spellings now give the same `CE2001: unknown type 'Nope'` with a caret. One walk over a
  type answers for every predicate over types, with a gate on it.

- **The public-signature `ptr` fence covers what it always claimed to.** CE5008 read a
  `public fn`'s return and parameters and nothing else, so a public function's ERROR arm, a
  public GENERIC, an extension method and a perk method each carried a foreign `ptr` across
  a unit boundary and compiled clean. One walk over every signature closes all four, and
  the diagnostic says which kind of declaration it refused.

- **A perk implementation checks its target type once.** Two methods and one unknown target
  printed the same CE2001 twice, because the check sat inside the per-method loop. And
  `extend ~ shout()` was CE2032 while `extend ~ with Loud` compiled clean: two copies of
  one validator had drifted, and only one of them refused the blank type.

- **CE5013 now sees a symbol the standard library generates.** An `unsafe external "C"`
  whose link-name is a symbol this build defines is CE5013. The rule read the function
  table, the constant table and the library registry -- and the stdlib GENERATORS emit
  about 146 symbols that live in none of them, so the rule was blind to every one.

  ```sushi
  use <collections/strings>

  unsafe external "C" as raw because "naming a generated stdlib symbol":
      fn slen(string s) i64 = "string_len"   # now CE5013
  ```

  The real declaration is `i32 string_len({ptr, i32, i8})`. Declared as above, three
  things could happen: the program that also called `.len()` got a CE0000 TypeError; the
  program that linked the symbol and never called it BUILT CLEAN and died with a bus
  error; and the program that linked nothing got a linker error late, by symbol name.

  The generators are the only authority on those names, so `--build-stdlib` now writes
  them down beside the bitcode it produced (`dist/<platform>/symbols.json`), and the
  manifest is part of a built platform directory -- a stale one rebuilds. A second, small
  set in `semantics/externs_manifest.py` covers the three the backend emits INLINE into
  the module it compiles (`llvm_strlen`, `llvm_strcmp`, `utf8_char_count`), which no
  bitcode file holds; the backend reads that same set to give them their linkage.

  A generated name is refused whether the program links that stdlib unit or not.
  Otherwise adding a `use` line would break a build that compiled a minute ago. No libc
  name is affected: 140 of the 146 already carry a `sushi_` prefix, and none of them is
  a bare C name, so `= "strlen"` and friends still bind.

- **`.iter()` and `.hash()` on a dynamic array now work through every receiver.** This was
  the half of the fixed-array receiver fix below that the DYNAMIC side kept. `as_array_address`
  already gave a `T[]` one address rule, so a field read hands over a GEP and every other
  method worked; these two arms went looking for their ELEMENT type in the name tables
  instead, and a receiver with no name has no entry there.

  ```sushi
  foreach(x in h.nums.iter())          # a struct field -- was CE0072
  foreach(x in from([1, 2, 3]).iter()) # a temporary    -- was CE0072
  foreach(x in src.ss(1, 3).iter())    # a chained call -- was CE0072
  let u64 h = h.nums.hash()            # the same field -- was CE0056
  ```

  The dispatcher already unwraps the receiver's semantic type once for every dynamic arm,
  which is where `pop`, `free`, `clone` and `fill` read their element type. The two arms that
  looked it up now read it from there, and the check that it IS an array type moved beside
  the unwrap, so no arm repeats it.

  **CE0072 retires.** It only ever refused a receiver whose element type the name tables did
  not hold, so nothing reaches it now. The number is not reused.

- **`new()` is a value in every position, not only a declaration form.** `new()` spells the
  empty dynamic array. It named no element type, so the backend had no descriptor to build
  and emitted a scalar placeholder -- which meant `new()` worked in a `let` and in a struct
  constructor, because both special-cased it, and was broken everywhere else. As an argument
  and as a `.realise()` default it was CE0017; as a `Result.Ok()` payload it packed the
  placeholder, printed a length of zero and aborted at scope exit; a rebind crashed the
  compiler outright.

  ```sushi
  let i32[] taken = mk().realise(new())   # the natural default for an array payload
  let i32 none    = count(new())??
  r := new()
  ```

  The typecheck pass stamps `new()` with the `T[]` its position expects -- the same
  propagation that gives an array literal's elements their declared type -- and one emitter
  builds the `{0, 0, null}` descriptor an empty array is. The struct constructor's own copy of
  that descriptor is gone with it.

- **Every built-in method on a fixed array now works through every receiver.** A `T[N]`
  reached as a struct field, a nested field or an array element had no address rule of its
  own, so nine sites re-derived one and each fell back to a stack COPY of the receiver.
  `b.slots.fill(9)` and `b.slots.reverse()` therefore compiled, ran, and left the field
  unchanged -- no diagnostic was possible, because the store is legal. `.iter()` and
  `.hash()` on a field refused instead, with CE0072 and CE0056, because they looked the
  element type up by NAME and a field has none. Through a `peek` or `poke` parameter every
  method was CE0000: such a receiver arrives as `[N x T]*`, which the dispatch gate did not
  accept, so the call fell through to the user-extension lookup and mangled the type name
  into `i32[3]_len`.

  `as_fixed_array_address` is the one rule now, the fixed twin of `as_array_address`. It
  resolves the address from the AST, and it takes one flag: a READ may spill a value that
  names no storage, and a WRITE may not. That is what keeps a store out of `.rodata` -- a
  constant resolves for a read and to nothing for a write, so no such binary can be built
  even if CE2096 were bypassed. There is no fallback behind the write arm: reaching it means
  a typecheck rejection did not fire, and that is the new CE0132.

- **`.fill()` on an array of an owning element type double-freed and leaked.** The
  emitter stored ONE value into every slot with no copy. That is right for a plain
  element type, where a shallow store IS the value, and wrong for an owning one: two
  slots then held the same pointer and the array destructor freed it twice. A named
  local source was worse, because the local freed it a third time at scope exit. The
  same store also overwrote whatever a slot already held without destroying it, so an
  array of owning elements leaked one buffer per slot. The fixed arm had all three.

  `fill` now copies per slot, through the one deep-clone entry, and destroys the old
  element first -- the shape `arr[i] := v` already used. Its argument is a **borrow**,
  which makes `fill` the one container write that does not consume: it has N slots to
  satisfy and one value, so it cannot take ownership the way `.push()` does. The value
  therefore stays usable, and one string can fill two arrays. An owning element type
  costs one allocation per slot; a plain one copies nothing and emits what it did before.

  The argument also joins the built-in borrow seam, so the temporary behind
  `arr.fill(s.s(2, 5))` gets an owner instead of leaking.
- **`slib-info` printed angle brackets, half a generic's signature, and none of four
  sections.** Four faults in one renderer, so they are fixed in one pass.

  A generic printed `fn pick_bigger<T: Doubler> (template)`. Angle brackets are the
  INTERNAL identity spelling and never user-visible text. The MANIFEST keeps them, because
  a consumer reads every type string back with `parse_type_string` and converting them at
  the producer would break every library already built; the report converts, by the same
  four rules `display_type_name` already applied to diagnostics.

  `(template)` stood where the parameter list belongs, and a generic's record had no
  parameter list at all -- so its `- Parameter` tags were stored by the library and
  rendered by nothing. The record now carries the same three signature keys a concrete one
  does, built by one function, and a template prints the signature a concrete function
  prints.

  Generic Structs, Generic Enums, Perks and Perk Implementations were carried and printed
  by neither implementation. Each has a section now, suppressed when empty, and each
  generic section stands beside its concrete twin.
- **A function's error arm did not travel.** `fn improbability(i32) i32 | DriveError`
  reached the manifest with no error field, so the report printed `i32` and dropped the
  rest. This was not a render fault -- the information was uncarried, and `--lib-info` may
  never read source to recover it. The record gains an optional `error_type`, absent when
  the declaration does not spell one.
- **An owning temporary handed to a built-in method was never freed.**
  `src.contains(src.s(2, 5))` leaked one block a call, and `src.replace(src.s(2, 4),
  src.s(5, 7))` leaked two -- one for each owning argument. About fourteen `string`
  methods took an argument, so every one of them leaked; so did a `HashMap` key lookup,
  a `stdout.write`, a `file.write`, a `run()` command and every C-string callee. The
  workaround was to bind each temporary to a `let` first, which is a rule no author can
  be expected to know.

  Ownership at a call boundary is decided from the argument's provenance, which is what
  #358 built. A DECLARED callee reaches that seam and reads the parameter's mode off the
  signature; a built-in declares no parameters, so its emitter built its own argument
  list and there was no mode to read. `emit_borrowed_arg` is the built-in half of the
  seam and the twin of the receiver's: every built-in argument goes through it, and a
  built-in that TAKES ownership -- `List.push`, `HashMap.insert`, `Own.alloc` -- goes
  through `consume` as before.

  A PERK method was leaking for a different reason. It carries the same declared modes an
  extension method does, and its emitter simply never read them; it now settles its
  arguments through the same function the extension emitter calls.
- **Every diagnostic about a callee rendered as text with no caret.** The builder parsed
  the callee into a `Name` carrying its span, then rebuilt one from the bare identifier
  and dropped it, so `call.callee.loc` was `None` for every ordinary call. The head line
  named the file and stopped there: `shape.sushi: error [CE2009]: function 'add' expects 2
  arguments, got 1.` -- no line, no column, no source line, nothing marked.

  The builder passes the `Name` it already has. Every code anchored to a callee is tier 2
  now, with the caret under the name: **CE2008**, **CE2009** (eight emit sites),
  **CE3005**, **CE2060**, **CE2061**, **CE2062**, **CE2001** and **CE2027**. No emitter
  and no message changed.
- **A call to a function the compiler could not find was judged against a signature it
  invented.** The mode resolver answers `borrow` for a name it does not carry, so the
  borrow pass compared the call-site marker against that answer: `no_such(nom s)` reported
  **CE2008** and then **CE2427**, whose help line said to drop the `nom` -- advice that
  breaks correct code, because the callee it could not find may well declare `nom`. The
  loudest case was a private generic of a binary `.slib`, where the whole reason the name
  does not resolve is that the library kept it.

  The type checker now records that it found no callee (CE2008, CE2092), and the borrow
  pass applies no mode to the arguments of such a call. It says nothing about them, which
  is what it already did for a method call the type checker left unresolved. A callee that
  DOES resolve is judged as before, `open` included -- it carries no signature record, but
  the type checker resolves it.
- **A cross-unit `collect` diagnostic was reported against the entry file** (#473). The
  collect pass is the one whole-program pass that walks every unit's AST through a SINGLE
  reporter; the per-unit passes each build their own. A span is meaningless without its file,
  so a declaration in a non-entry unit was reported against the entry unit: the head line
  named a line the user never wrote, and the caret landed on whatever text sat at that
  column. A duplicate constant inside a helper unit marked `return Result.Ok(0)` in the entry
  file, and a `CE5001` in a helper marked a correct `println(...)` -- for a declaration in
  another file, which the diagnostic never mentioned.

  `CollectorPass.run` now names the unit it is reading, and `Reporter._record` -- the one
  place every diagnostic passes through -- stamps it. That answers for every emit site in the
  pass at once: **CE0004**, **CE0006**, **CE0101**, **CE0105**, **CE2046**, **CE4001**,
  **CE5001** and their siblings, head line and caret.

  A `first defined here` note needed one thing more, because it points at a table entry that
  may have been made while a different unit was being collected. Each record remembers its own
  file now -- `files` beside `spans` on the struct and enum tables, `PerkTable.files`, and a
  `filename` on `ConstSig` and `ExternalSig`, which `FuncSig` already had for exactly this
  reason. So both halves of a cross-unit duplicate name their own file, each with its own
  caret.

  No new codes, no message changes, and nothing legal became illegal. The `Origin` record
  that #471 introduced for a library template carries this too: its `provenance` note is now
  optional, because a unit of the program being compiled needs no explanation.
- **An `unsafe external "C"` could name a symbol the program itself defines** (#470). A
  program's units share one LLVM module and a linked library's module is merged into it, so
  a `declare` and a `define` of one name unify. There was no rule against it, and the
  consequences split two ways. Naming a private a binary `.slib` kept COMPILED, LINKED and
  RAN: the library's private body was entered from consumer code that may not call it, and
  because the declaration promised a bare `i32` where the body returns a `Result`
  aggregate, the answer came out of the wrong register -- `0` instead of `21`. Naming
  anything the compiler already held a declaration for was a **CE0000** internal error
  (`DuplicatedNameError`) instead: a private of another unit, a function of the extern's own
  unit, a PUBLIC function of another unit, a shipped export-closure private, or a constant.

  One rule now answers for all of it, **CE5013**: an `unsafe external` reaches out of the
  program, so its link-name may not be a symbol this build defines. It is relational -- the
  note carries the definition's own file, line and caret for a symbol this program declares,
  and names the library otherwise, saying whether the library exports the symbol, ships it in
  its export closure, or keeps it. `CE2008`-style guessing is not involved: the rule reads
  the func table, the constant table and the library registry, so it is a new named step
  `ffi-clash`, running after `libraries` because that is when the program's symbols are all
  in place.

  What stays legal is what FFI is for. A genuinely foreign symbol binds as before, and two
  namespaces may still declare the same one -- LLVM deduplicates identical declarations, and
  `CE5001` remains the rule for a mismatched one.

  One gap is left and it is narrow: a symbol the stdlib GENERATORS emit (`string_len` and
  its ~180 siblings) is named in no semantic table, so the rule cannot see it. It is not
  catchable in the backend either -- externs are declared before any of it is in the module.
- **Every diagnostic from a binary library's template body was reported against the
  CONSUMER's file** (#471). A binary `.slib` ships a public generic as a re-parsable source
  slice, and the consumer monomorphizes it. The instance lands in one of the consumer's own
  unit ASTs, so the consumer's reporter rendered it -- while its spans came from parsing the
  slice, where the declaration is on line 1. An error landed on a blank consumer line with a
  caret under nothing, and one warning's caret marked the consumer's own `fn main() i32:` for
  a mistake in code they cannot see. Two passes were affected, `scope` and `typecheck`, so it
  was never one emitter's quirk.

  A source library was always right, because it arrives as a unit with a `provenance` and
  every per-unit pass runs against that unit's reporter. The binary path now reads the same:

  ```
  <template:errlib:add_one>:2:22: error [CE2509]: operator '+' cannot be used with string types.
    |     return Result.Ok(a + 1)
    `                      --+--
    = note: 'errlib' 0.1.0 ships this template; it is monomorphized here because of `use <lib/errlib>`
  ```

  `report.Origin` carries the three things such a body needs -- what to call it, what text
  the caret marks, and why it is being compiled here -- and it is set on the template beside
  `is_library_template`, then copied onto every instance and every lambda lifted out of one.
  The mark answers who may be called from the body; the origin answers how a failure reads.
  `Reporter._record` applies it, because that is the one place every diagnostic passes
  through, and a diagnostic that names a file of its own keeps it.

  A name in angle brackets is no longer given a `./` prefix. `<input>` and
  `<template:lib:name>` are not paths, and one rendered as `./<input>`.
- **A binary library said "undefined function" where a source library said "private"**
  (#469). The export closure walks what a public GENERIC's body needs, because that body is
  monomorphized at the consumer. A private that only a concrete function calls, or that
  nothing public calls, ships nowhere and reaches the consumer's tables under no name at
  all -- so a consumer naming it heard **CE2008**, "undefined function", for a function the
  library defines on the next line of the build script and deliberately kept. The same call
  against a source `.slib` was **CE3005**. Both reject and both exit 2, so the two kinds
  disagreed about the wording and not about the legality.

  A `.slib` now carries one additive key, `not_exported`: what the library declares and does
  not export, as a name and its kind. No signature, no body and no source travel with it,
  because a name is all the diagnostic needs. Each private is named in exactly one place --
  the export closure, with a signature, or this list, with nothing else. The consumer's
  registry reads the key, and the `CE2008` site asks it before it emits, so the answer comes
  out of the one **CE3005** gate with the library named in place of a unit. The callee stays
  unresolved on that path, so no argument is judged against a mode the compiler invented.

  A kept name ships nowhere, so it clashes with nothing: a consumer may declare its own
  function of the same name and that is what the call resolves to. `CE2008` is left for
  what it is for -- a name that no unit and no linked library declares.

  Nothing else moves. The container version stays at 4 and `sushi_lib_version` at `"2.0"`:
  the metadata blob is an open msgpack dict read through `.get()`, so an older consumer
  ignores the key and a newer consumer reading an older `.slib` finds none, and both keep
  answering as they did. `--lib-info` prints no new section, in either implementation.

  This buys WORDING, not enforcement, and should not be read as hardening. Privacy across a
  binary `.slib` is still defeatable by a route the manifest has nothing to do with: an
  `unsafe external "C"` declaration can name a Sushi symbol, the library's module is merged
  into the consumer's, and internal linkage does not stop the call.
- **A binary library's private helpers were callable from consumer code** (#468). The
  export closure ships what a public generic's body needs -- a private concrete helper, a
  private generic template, a constant -- because the body is monomorphized at the
  consumer and still has to call them. Those names landed in the consumer's tables as
  ordinary callable symbols: the concrete records were registered `public`, and the gate
  exempted a template for being one. So a consumer could call `scale_up(2)` or
  `pick_first(a, b)` by name and it linked and ran, while the same call against a source
  `.slib` was CE3005.

  The call SITE now decides, not the symbol. A monomorphized instance of a library
  template is marked as the library's code, a lambda lifted out of such a body carries the
  mark with it, and the typecheck pass exempts those bodies alone. Consumer code naming a
  shipped private is **CE3005**, which names the library it belongs to. An instance of the
  *consumer's* own generic is synthesized by the same machinery and is deliberately not
  exempt -- it is code the user wrote, so it reaches no further than the user's own
  symbols.

  A shipped constant stays readable. There is no private constant to refuse yet, which is
  #466.
- **A source library's private generic crashed the compiler, and two build paths disagreed
  about it** (#467). `public` gates a concrete function across units, and the typecheck
  pass says so with **CE3005**. A generic had no such gate. The units of a source `.slib`
  arrive at the consumer as ordinary units, so the consumer resolved the private symbol,
  and only the backend found out that no template was ever exported -- as a `KeyError`,
  which the top-level guard rendered as **CE0000**. The default incremental path raised
  that internal error, `--no-incremental` accepted the same program and ran it, and a
  binary `.slib` answered **CE2008**.

  One gate now answers for both kinds of callee, in the typecheck pass, where the
  consumer's units and the library's exported templates are both visible. A private
  generic of another unit is **CE3005** wherever the call is written, on either path: a
  flag that controls rebuilds no longer decides which programs are legal. The same hole
  was open in an ordinary multi-unit program, where a private generic next door was
  callable; it is closed too. An export-closure template stays callable, because the
  consumer registers it so that a transplanted library body can call it -- which is what
  the concrete half of the closure already does.

  The bundled `<collections/iter>` combinators -- `map`, `filter`, `fold` and `compose` --
  were reachable only because the gate was missing. They are `public fn` now.
- **Every caret was one character wider than the thing it marked.** `end_col` is
  exclusive -- Lark reports it that way, and every span the compiler builds by hand
  spells it `col + len(text)` -- but the width was computed as the difference plus one.
  `str` was underlined with four dashes, `Maybe@(i32)` with twelve, `##:` with four. The
  width is now the difference. The one span that counted inclusively was the indent run
  behind `CE6004`, which now spells its end exclusively like the rest, and both marker
  paths share the arithmetic so a note underlines like a caret.
- **A span that ended on a later line drew a caret measured against a line it was not
  drawn under.** Only the span's first line is rendered, but the width came from its
  last: a `const_def` reaches column 1 of the line after the statement, so a whole
  declaration was marked with a single character under its first keyword. Such a span now
  underlines to the end of the line it is drawn under.
- **A msgpack length at or above 2^31 decoded as an empty value instead of an error**
  (#463). Each length-prefixed tag narrowed its `u64` prefix with a bare cast, so
  `0xffffffff` became -1, every taker looped `while (i < count)` zero times, and a
  five-byte buffer of nothing but a hostile header came back as `Ok`: `dd ff ff ff ff`
  was an empty array, `df ...` an empty map, `c6 ...` an empty bin and `db ...` an empty
  string. Python's `msgpack` rejects all four.

  The module's own header stated that such a length "casts to a negative count, loops zero
  times, and the next read reports Truncated". There is no next read when the header ends
  the buffer, so nothing reported anything; with a byte after it the result was `Trailing`,
  which named the wrong fault.

  One reader now takes every length prefix and rejects one the remaining buffer cannot
  supply. Every element of an array or a map needs at least one byte and a str or bin
  payload needs exactly its count, so `count > remaining` is unsatisfiable for all four
  families and `Truncated` is the accurate report -- no new `MpError` variant. It also
  catches an over-long POSITIVE length at the header rather than part way through the loop.
- **A declared type reaches a bare literal through `~`, and through a nested negation**
  (#448). `let u8 b = ~0` was **CE2002**, "cannot assign i32 to u8", and `const u8 MASK = ~0`
  said the same, so "every bit set" at any width other than `i32` needed an `as` cast --
  which is why the bitwise constant test carried `~(0x00 as u32)`. The literal now takes the
  declared type and the complement happens at that width: a `u8` reads 255, an `i8` reads -1,
  a `u64` reads all 64 bits.

  `~` was not a missing special case. The recursion that carries a declared numeric type
  down to the literal leaves had an arm for a binary operator and nothing else, and unary
  minus worked only through a LEAF case one function below it, which unwraps a negated bare
  literal to fold the sign into its range check. So the other half of the same hole was
  `let i8 x = -(1 + 2)`, a negation over anything that is not itself a literal. The
  recursion now descends through a unary operator whose result is its operand's type --
  `neg` and `~`, never `not`, which answers a `bool` -- and the negated bare literal stays
  one leaf, so `-128` still fits an `i8` and `-1` still misses a `u8`.

  The operand-driven half reads the same way. A bare literal takes its sibling's type
  through those operators too, so the bit test `flags & ~0x0F` on a `u8` is one width rather
  than the mixed `u8`/`i32` pair of **CE2510**, which is the shape a mask check inside an
  `if` always had. Nothing about `as` moved: `~wide` on a `u32` assigned to a `u8` is still
  CE2002, because this types LITERALS and never converts a typed value. Two diagnostics get
  better instead of disappearing -- `let u8 b = ~300` is now **CE2073**, the range check
  answering for itself rather than a type mismatch downstream of it, and `~1.5` is still
  **CE2004**.

- **A rejected library build no longer reports a spurious CE0000 over the real diagnostic**
  (#436). Three rejection sites in the manifest producer emitted their diagnostic and then
  raised `ValueError` to stop the build. Nothing caught it, so the top-level guard rendered
  it as an internal compiler error on top of the correct message, and a legitimate
  rejection of the user's own program came with an invitation to file a compiler bug. Each
  site now emits and returns, and `pipeline.py` decides control flow through
  `reporter.has_errors`, the way it already does before codegen.

  Two gates, and the placement is the point: the first sits after the export closure and
  before the bitcode compilation, so a CE5006 rejection still costs nothing, and the second
  sits after the manifest, which extracts the public API first and returns without writing
  once the reporter holds an error. A rejected build leaves no `.slib` behind and prints no
  success line. The exit code was already 2 and stays 2.

  Every rejected public export is now named in one build rather than one per build, because
  the loop reports instead of stopping at the first. Two findings came with the fix: the
  `_reject` helper inside the export-closure walk had been non-returning, which left the
  code after each call site unreachable, and the producer's **CE5002 cannot be reached from
  a CLI build at all** -- the typecheck pass's public-fn `ptr` fence (CE5008) tests the same
  condition and exits earlier. That shadowing is now pinned by a test, so a missing CE5002
  is never read as a regression.

- **A negative array index compiled, and reached run time as a trap** (#450). `numbers[-1]`
  and `numbers.get(-1)` both passed the compiler and RE2020 caught them at run time, although
  the compiler held the answer the whole time. A `-1` parses as a unary negation over a
  literal and not as a literal, so the guard in front of the bounds check asked for the wrong
  node, never matched, and left the `index < 0` branch behind it as dead code -- in both
  indexing forms, written out twice. One reader now takes a literal index, negated or not, and
  one validator carries the pair of codes for every indexing form, so a third form cannot
  inherit half the rule. A negative index is **CE2056**, whose text says exactly that; past
  the end stays CE2012.

  CE2056 had never been emitted anywhere. The constant evaluator in #441 reached for CE2014
  instead, which is the CAST code, so a negative index in a constant rendered as
  `invalid cast from '<missing:source>' to '<missing:target>'`. Its test asserted only the
  code, which is what let a broken message through; the negative-index cases now assert the
  text as well.

- **A string constant that was not a bare literal reported an internal compiler error**
  (#441). The backend matched a string constant by the SHAPE of its expression, so
  `const string ALIAS = GREETING` -- a program the typecheck pass accepts -- registered no
  global at all, and every use of `ALIAS` came back as `CE0055: unknown variable or constant`,
  a diagnostic that asks the user to report a compiler bug. A string array holding one
  non-literal element failed the same way. Constant emission now routes on the VALUE the
  evaluator produced and never on the expression that produced it, which is the same fix #260
  made for a literal array, applied at the seam instead of one shape at a time. A string is
  still finished in the backend: its bytes need a module to live in, and the evaluator has
  none.

- **A constant divided and took a remainder differently than a body did** (#441). The
  evaluator used Python's floor division and floor modulo, so `-7 / 2` was `-4` in a constant
  and `-3` everywhere else, and `-7 % 2` was `1` against `-1`. Integer division now truncates
  toward zero and a remainder takes the sign of its dividend, as `sdiv` and `srem` do; a float
  remainder is `fmod`, as `frem` is.

- **A bitwise operator on a float crashed the compiler.** `a & b` on two `f64` values
  reached the backend, where LLVM has no such instruction, and a program a user wrote came
  back as `CE0000: internal compiler error ... instruction requires integer or integer
  vector operands`. The operand gate asked for a numeric type, and a float is one; the
  test beside it has said "bitwise operators only work with integer types" since the day
  it was written. `& | ^ ~ << >>` now require an integer on every operand and report
  **CE2004** otherwise -- including a float next to an integer, which used to report the
  width rule (CE2510) for an operand that has no width to reconcile. A float's bits are
  reached the way they always were, through `f64.to_bits()` and `from_bits()`.

- **An enum payload slot allocated inside a loop leaked stack until the function
  returned.** A `??` unwrap, an enum construction, a match that binds a payload, and
  `List.push`/`List.pop` each allocated their scratch slot at the point of use, so in a
  loop the `alloca` landed in the loop body. LLVM only releases an alloca at function
  return, so every iteration took another 16 or 32 bytes and a loop of a few hundred
  thousand walked off the stack guard page with SIGSEGV. Optimisation did not help.

  All seven sites now take the slot from `entry_alloca`, which puts it in the function
  entry block and reuses it. Reuse is safe because each slot is scratch: the payload is
  loaded back out before the expression finishes, and a reference binding deliberately
  points into the scrutinee rather than the copy.

  The regression test drives all four shapes past a million iterations
  (`tests/error_handling/stack/test_run_try_in_long_loop.sushi`). Found while building
  `compression/zlib`, whose encoder died above 53 KB of ordinary text.

- **The library documentation described a container that no longer exists.**
  `docs/library-format.md` disagreed with itself about the version -- the layout diagram
  said 2 and two other places said 3 -- and its manifest schema presented
  `is_generic`/`type_params` on the concrete declaration lists as if they vary, when the
  producer filters every generic out of those lists. `docs/libraries.md` still cited
  `CW3505` for a platform mismatch, a warning deleted long ago; the error is CE3504, and a
  source library is not checked at all. Every bare `./sushic --lib` example in the docs was
  a command that now fails with CE3505, in six files.

- **The pre-push hook blocked every push** (#442). Git exports `GIT_DIR` to every hook
  it runs, and a push from a worktree always sets it. `GIT_DIR` overrides an explicit
  `-C`, so `read_commit` in the documentation-footer hook stopped answering about the
  directory it was given and answered about the repository being pushed. Its unit test
  hands it an empty directory and expects no commit, so the test failed, the hook's
  pytest gate failed with it, and `git push --no-verify` became the only way through --
  which turns off the whole gate, including the parts that work. CI never saw it, because
  there pytest is an ordinary step with no `GIT_*` set.

  `read_commit` now runs git with the `GIT_*` variables removed, so the argument it takes
  is the question it asks. `.githooks/pre-push` scrubs the same variables from every check
  it starts, which keeps the hook an honest mirror of CI.

- **A bitwise operator did not check operand width** (#438). `& | ^` accepted two
  different numeric types where `+` refuses them, and the backend then made the two sides
  agree without a word: it widened or **truncated** the right operand to the width of the
  left, and gave the result the type of the left operand. `low | wide`, a `u8` and a
  `u32`, compiled clean and printed 255, because 0x1FF had been cut to 0xFF. So did the
  byte-assembly shape behind every bit reader, checksum and length field:
  `accumulator := accumulator | (byte << 8)` never moved the accumulator, because the
  shift kept the `u8` width of `byte`.

  CE2510 is now one rule for every operator whose two operands must agree -- arithmetic,
  comparison and `& | ^` all reach `reject_mixed_numeric_operands`, which also retires the
  copy of the numeric-type list that the arithmetic path carried. `as` is the escape, as it
  is everywhere else. A shift is deliberately exempt: its right operand is a count, not a
  second value, so `value << places` with two widths stays legal and the result keeps the
  type of the left operand. `docs/language-reference.md` states the rule under Operators,
  where it was not written down before.

- **A shift count at or above the width of the value was accepted.** Found while fixing
  the mixed-width defect above, and it is what makes that report's own example wrong:
  `high << 8` on a `u8` moves every bit out of the type. LLVM answers such a shift with
  poison, so nothing was lost loudly -- the program printed whatever the optimiser left
  behind, 32 for `0x12 << 8` and 255 once an `|` was wrapped around it.

  A count the compiler can read -- a literal, a constant, an expression of them -- is now
  **CE2512**, which also covers a negative count. This is the rule Rust applies to the same
  program (`deny(arithmetic_overflow)`), and the escape is a cast on the VALUE:
  `(high as u32) << 8`. A computed count is still not checked, at compile time or at run
  time; `docs/language-reference.md` says so where it states the rule.


## [0.11.1] - 2026-08-22

The clean-up release after 0.11.0: the first two libraries written in Sushi itself, the
conditional-move leak, digit grouping in every numeric base, named semantic passes, and a
documentation site that says which version it documents -- with a highlighter that
knows the syntax it renders.

### Added
- **`use <encoding/msgpack>`: a MessagePack decoder written in Sushi** (R1.1). The first
  library written in the language itself, bundled as a Sushi-source stdlib module.
  `mp_decode` turns one buffer into a `MsgValue` tree, `mp_map_get` scans a map in wire
  order and clones the value out, and `mp_show` renders a value on one line (a float
  prints its IEEE-754 bits, so the rendering is deterministic). A decode error is a
  value, not a trap: `MpError` is one of Truncated, Unsupported, BadUtf8 or Trailing.
  Decode only. The single-byte tags dispatch through one integer `match`, which is why
  that feature landed first.
- **`use <toolchain/slib>`: a `.slib` metadata reader in Sushi.** Reads the 52-byte
  header and the msgpack metadata map of a version-3 library into a `MsgValue` tree
  (`slib_read_metadata`), plus the bitcode length (`slib_bitcode_size`); mirrors the
  Python `LibraryFormat.read_metadata_only` and never reads the bitcode. First stdlib
  source module that imports another source module.
- **The `toolchain/` directory: compiler tools written in Sushi.** `toolchain/src/`
  holds tool programs, `./toolchain/build.py` compiles them into the gitignored
  `toolchain/bin/`, and `sushic` delegates to a built tool when one exists. First tool:
  `slib-info`, which owns the full `--lib-info` report; `sushic --lib-info` runs it and
  returns its exit code, falling back to the built-in Python reader when no binary is
  present (always the case in a wheel install). `SUSHI_TOOLCHAIN=off` forces the
  fallback; `SUSHI_TOOLCHAIN_BIN` overrides the tool directory. A relative `--lib-info`
  path now resolves against the caller's directory through the `./sushic` wrapper.
- **Integer literal match arms** (#415). A `match` on an integer scrutinee dispatches on
  literal arms (`0xc0 ->`, `-1 ->`), compiled to one LLVM `switch`. A literal takes the
  scrutinee's type under the usual context-typing rule (a non-decimal literal is a bit
  pattern; out of range is CE2073). New diagnostics: CE2074 (an integer match needs a
  trailing `_` arm), CE2075 (duplicate literal arm by value), CE2076 (literal arm on an
  enum scrutinee, or enum-pattern arm on an integer scrutinee). Motivated by the tag
  dispatch in the first Sushi stdlib decoder.
- **Underscores in decimal and float literals**. `1_000_000`, `3.141_592` and
  `1_0.2_5e1_0` now group their digits like the prefixed bases always could. Decimal was
  the one base without them because the grammar imported Lark's stock `INT` (`/\d+/`)
  while hex, binary and octal were written by hand — an omission rather than a decision,
  and it landed on the common case. Underscores work in all three parts of a float, and
  in every position a literal appears: an array size and a match arm normalize through
  the same seam as an expression.

### Changed
- **The documentation site names its version.** The footer of every page on
  <https://bigwhale.github.io/sushi-lang> now reads
  `Sushi Lang <version> - documentation generated <date> - commit <sha>`. The site is
  built from main and carried no version, so a reader could not tell which compiler the
  pages describe. A MkDocs hook (`docs/hooks/version_footer.py`) reads the version from
  `pyproject.toml`, because the docs build has no `sushi_lang` install; a version it
  cannot read stops the build rather than publishing "unknown". The site stays
  unversioned: it always shows main, and the stamp says which main.
- **The semantic passes have names, not numbers.** The numbering had gone out of order:
  `Pass 1` ran after `Pass 1.5`, `1.6`, `1.7`, `1.75` and `1.8`, five steps carried no
  number at all, and `Pass 0` and `Phase 0` named one pass in two spellings. The fifteen
  passes are now `collect`, `externs`, `libraries`, `entrypoint`, `instantiate`,
  `monomorphize`, `resolve`, `finite-types`, `derive`, `shadowing` and `effects` over the
  whole program, then `scope`, `typecheck`, `lift` and `borrow` per unit. A name cannot go
  out of order. Four modules take their pass's name (`passes/resolve.py`,
  `finite_types.py`, `derive.py`, `lift.py`), and the `derive` pass drives both halves of
  its work — the clone loops moved out of `semantic_analyzer.py` into
  `derive.register_all_clones`. "Phase" is now reserved for the three sub-steps of the
  `typecheck` pass. The order lives in the `SemanticAnalyzer.check()` docstring;
  `docs/internals/semantic-passes.md` documents each pass and no longer states the wrong
  order. No compiler behaviour changed: no diagnostic, CLI flag or `EXPECT_*` directive
  ever carried a pass number.
- **The underscore rule is now one underscore between two digits**, checked for every
  base. The old terminals allowed any run of underscores in the interior, so `0xD__E`
  compiled and meant 222, and `0o7__7` meant 63; both are now **CE6006**. The rule
  matches Java, Python, Go, Ruby and JavaScript; Rust and Swift are the permissive
  camp Sushi has left. No literal in the test suite or the docs used a doubled
  underscore, so nothing valid changed meaning.
- **A malformed underscore reports what is wrong** (**CE6006**), instead of the token the
  lexer happened to stop on. The grammar's numeric terminals now match a permissive
  superset and placement is checked in one seam, because a terminal that simply fails to
  match reports the NEXT token: `0x_FF` used to be "unexpected token 'x_FF'" and `1_`
  was "unexpected token '_'". Each diagnostic carries the corrected spelling as a `help`.

### Removed
- **CW2409 (re-borrowing as `poke`) is retired.** Its only trigger was forwarding a whole
  `poke` parameter to another function -- the composition idiom the borrow model
  mandates. The call-site borrow dies with the statement, and CE2403, CE2407 and CE2411
  carry the safety, so the warning marked idiomatic code and guarded nothing. The first
  stdlib consumer fired it 40 times in every importing program. The clean-compile gate is
  `tests/memory/poke_forwarding/test_poke_pass_through_clean.sushi`.

### Fixed
- **A recursive type destroyed in two units no longer crashes the compiler.** The
  out-of-line destructor and clone caches held `ir.Function` handles across unit modules,
  so every fresh-cache multi-unit build that destroys such a type died with a CE0000 ICE
  ("use of undefined value @__sushi_dtor_..."). The caches are per unit now. A
  source-stdlib import makes every consumer a multi-unit build, so the first Sushi
  library met this first.
- **A conditional move no longer leaks the non-moving paths** (#414). A move inside an if
  arm, a match arm, or a loop body cancelled the owner's scope-exit free statically, so
  every path that skipped the move leaked the value — returning a local from one match
  arm leaked it on the other arm, and which arm leaked depended on emission order. The
  borrow pass now stamps conditionally moved owners, and the backend guards exactly their frees with
  a runtime drop flag; an unconditional move keeps the zero-cost static skip.
- **The documentation highlighter knows the current syntax again.** The Pygments lexer
  is not on the compiler's path, so the language moved under it in silence: its last real
  refresh targeted 0.10.0, and the version in its docstring was bumped twice over a lexer
  nobody had read. Three defects, all now fixed and gated:
  - **`@` had no rule at all.** The 0.11.0 generic form renders it unstyled, 1679 times
    across the corpus -- every `List@(i32)`, every `fn id@(T)`. It is punctuation now,
    like the parenthesis it always precedes.
  - **Two numeric shapes split in half.** An exponent-only float lexed as an integer
    followed by an identifier (`1e10` was `1` and `e10`), and the underscores 0.11.1
    added never reached the exponent (`1_0.2_5e1_0` lost its `_0`). The numeric rules
    mirror the grammar terminals now, in one place and with the same permissive
    superset.
  - **An interpolation was lexed by a second, smaller expression lexer** that knew
    neither `[`, `??` nor `==`, so `"{arr[0]}"` and `"{x.get(0)??}"` came out unstyled.
    `{...}` holds an ordinary expression and is lexed as one.

  `tests/unit/test_pygments_lexer.py` is what stops the next drift: every keyword in the
  grammar must be known to the lexer, every numeric shape the grammar accepts must lex as
  one token, and no character in the 1840-file corpus may reach the catch-all rule. The
  version claim is gone from the docstring -- it lied twice, and the gate is the honest
  version of it.

### Testing
- **The badges report both test suites, and report the run that gated the commit.** The
  `badges` job ran the corpus without `--enhanced`, so "Total Tests" counted compile-only
  checks while the real gate ran the binaries; pytest was not in the badges at all; and
  `|| true` plus `continue-on-error` plus a bare `json.load` left a crashed run showing
  its last green. Four badges become three -- `tests`, `sushi tests`, `python tests` --
  fed by the artifacts of the gating run. The badge goes red if either layer fails or if
  a job dies with nothing to say, and yellow when a leak check is skipped rather than run.
  The job publishes from main only, and the test jobs now run on a push to main as well,
  which closes a hole where a merge to main ran no test job at all. The renderer moved
  out of a heredoc into `.github/scripts/make_badges.py`, with tests.
- **Nine dead test files removed, and the eleven unexplained pytest skips resolved.** A
  measurement of the suite prompted this: pytest is 651 hand-written functions (the
  larger count is `parametrize` expansion), about 37 of 114 modules are the one-seam
  gates, and 14 assert-free candidates were all false positives. The `.sushi` corpus lost
  eight near-duplicates out of 1707 files, and `tests/types/test_types_f32.sushi` -- which
  claimed to verify an f32 declaration and had an empty body -- got a real one. Nine of
  the eleven skips were vacuous-case filters and left their `parametrize` lists. CI now
  fails when `sushic` is off PATH instead of skipping silently, the bug-dodging gate reads
  Python skip reasons and `xfail` markers as well as `.sushi` comments, and a `slow`
  marker gives `pytest -m "not slow"` in 67s against 162s.

## [0.11.0] - 2026-08-20

Three breaking language changes (generic syntax, ownership, borrow by default), the
reference-seam programme that made every borrow rule enforced in both directions, the Tier 0-6
remediation programme, the leak/RAII cluster, and the sixteen-round bug-clearing campaign that
emptied the ranked bug table. Everything below landed after the 0.10.0 release on 2026-07-07.

### Breaking
- **Borrow by default: a parameter mode is DECLARED, not derived from the callee** (#354;
  normative spec: `docs/design/borrow-model.md`). The compiler used to read the convention off the
  callee's implementation, so six kinds of callee gave four different answers -- and a stdlib call
  and its Sushi-source twin gave OPPOSITE ones. Four modes now, marked at both ends or at neither:

  | declaration | call site | who frees |
  |---|---|---|
  | `fn f(string x)` | `f(s)` | caller -- the default |
  | `fn f(nom string x)` | `f(nom s)` | **callee**; a later use of `s` is `CE2405` |
  | `fn f(peek string x)` | `f(peek s)` | caller; by pointer, read only |
  | `fn f(poke string x)` | `f(poke s)` | caller; by pointer, read/write |

  The user-visible consequences:
  - **`peek` and `poke` lose the `&`.** `&peek T` is now `peek T`, in every position: a parameter,
    a receiver (`poke self`), a call site, a `foreach` binding, a match binding, a function type.
    The three words are reserved
  - **A plain call no longer consumes.** `f(x)` leaves `x` yours, so the `.clone()` that used to be
    mandatory at ~20 call sites is not. Handing a value over is `nom` at both ends: missing or extra
    is **CE2427**
  - **The #298 method rule became the general rule.** Every parameter of every callable is a borrow
    unless it says `nom`, so writing through one is `CE2422` and consuming one is `CE2411` in a plain
    function too. `nom` works on a method parameter; `nom self` does not exist
  - **A pass-through needs `nom`.** `fn identity@(T)(nom T x) T` -- the mode is declared, so it does
    not vary per instantiation
  - **`nom` on an FFI extern parameter is CE2428.** A C callee never receives a Sushi value
  - **`.slib` format version 2 to 3.** A parameter record carries its `mode`, so a library can
    declare a borrow; an older container is rejected with `CE3509` rather than read with a guess
  - Fixed: the false `CE2405` at every stdlib call site that passed an owning value (#355); a method
    rebinding an owning parameter freed the caller's value (#356); `run()` leaked its collected argv
    (#357); an owning temporary passed to a method leaked (#358)
- **The ownership model is unified** (the ownership-refactor branch; normative spec:
  `docs/design/ownership-conventions.md`). One predicate answers "does this type own heap"
  (`typesys.owns_heap`), the compiler inserts NO implicit deep copy, and `.clone()` is the only
  deep copy in a program. The user-visible consequences:
  - **`string` moves.** A `string` owns heap and transfers at every ownership sink. A string bound
    directly from a literal owns no heap and still copies freely.
    *(Superseded within this release: `f(s)` does not move it -- `f(nom s)` does.)*
  - **A field read, an index and a container get-out are BORROWS.** Consuming one -- a call
    argument, a constructor field, a container insert, a return, a capture -- is `CE2411`; the
    escape is `.clone()`. `HashMap.get()` / `List.get()` / `arr[i]` no longer return independent
    copies
  - **A `let` binds; it does not take ownership.** A `let` bound from a borrow owns nothing, and
    mutating, freeing, rebinding or moving its owner while that binding is live is `CE2412`
  - **A by-value parameter is owned by the callee**, which frees it at scope exit -- uniformly for
    strings, function values, arrays, structs and enums, over direct, variadic and indirect calls.
    Extension/perk-method parameters stay borrows.
    *(Superseded within this release by borrow by default, above: the parameter is a borrow unless
    it says `nom`, and the method exception became the rule.)*
  - **A reference-typed `let` is rejected** (`let peek T x = ...`, `CE2413`, #252). It used to
    compile as an unchecked alias
- **Generic syntax is now `@(...)`, not `<...>`** (#235). This applies to every user-facing position:
  type references (`List@(i32)`, `Result@(T, E)`, `Maybe@(T)`, `Own@(T)`, `HashMap@(K, V)`), generic
  struct/enum declarations (`struct Pair@(T, U):`), generic function declarations
  (`fn id@(T)(T x) T:`), perk bounds (`@(T: Hashable + Displayable)`) and type packs
  (`@(...Ts: Display)`). Angle brackets no longer parse as a generic anywhere, so every existing
  source file must be updated. `use <io/stdio>` import paths are unchanged. Internally, interned type
  names and mangled symbols keep the `<...>` form; `display_type()` renders them back to `@(...)` for
  diagnostics, so user-visible output is consistent. The `>>`-splitting postlexer
  (`internals/generic_lexer.py`) is deleted -- ambiguity between `>>` and a nested generic close is
  gone by construction
- **Move semantics are now compositional** (#134). A value moves iff it *transitively* contains an
  owning resource -- a dynamic array, `List@(T)`, `Own@(T)`, a capturing closure, **or any
  struct/enum/fixed array holding one of those**. Previously only the three bare owning types moved
  and a struct wrapping one silently deep-copied, so refactoring `f(list)` into `f(Wrapper)` turned a
  move into a hidden O(n) copy. Passing such a value by value, rebinding it, placing it in a
  constructor field or array literal now moves it; reusing the source is `CE2405`. Plain-data and
  string-only composites still copy. The normative spec is `docs/design/move-semantics.md`
- **The test harness flag `--leaks` is removed** (#241). There are two modes now, not three:
  `--enhanced` runs everything and enforces everything it declares, and `--leaks-only` selects just
  the leak-annotated subset for CI's fast pre-gate. Both apply the identical check, so the flag that
  used to mean "also enforce leak assertions" no longer names anything. `--leaks` is an argparse
  error rather than a silent alias, and both harness parsers set `allow_abbrev=False` so it cannot
  resolve as a prefix of `--leaks-only` and quietly narrow a 1293-test run to 96
- **`arr.pop()` returns `Maybe@(T)`** (#377), matching `arr.get()` and `List@(T).pop()`. Popping
  an EMPTY array used to invent a value -- a real `0` for an `i32[]`, indistinguishable from a
  genuinely popped one -- and for any aggregate element (`string[]`, a struct with an owning
  field) it was a `CE0000` before the program ever ran. `a.pop() + 1` becomes `a.pop()?? + 1`;
  the popped element moves out inside the `Maybe.Some`

### Added
- **The read-only receiver gate: a write cannot reach through a borrow, and each kind says so**
  (`docs/design/borrowing.md` S5 -- six kinds, one dispatcher, each with its own code and its own
  escape). Every one of these shapes used to COMPILE CLEAN and lose the write, corrupt memory, or
  both:
  - **`CE2414`** (#253): a write through a `match`/`foreach` binding -- a mutating method
    (`p.push(9)`), a field assignment (`b.w := 99`), a `poke` borrow of it -- landed on a private
    deep copy and was silently discarded. A rebind of the binding itself (`n := 99`) stays legal
  - **`CE2408` widened from one shape to all of them** (#302, #307): only the rebind of a `peek`
    reference was checked; a mutating method (`a.push(9)`, `m.free()`), a field chain
    (`h.items.push(9)`), a field assignment and the `poke`-of-`peek` upgrade (#307) all wrote
    straight through to the caller's value
  - **`CE2421` / `CE2422`** (#326): a write through `self` or a by-value parameter -- a plain
    field write was silently lost, an owning field write was a double free plus a leak, and
    `self.items.push(9)` did not even reach codegen. Escapes: `poke self` / `poke T` / `nom T`
  - **`CE2426`** (#344): a write through a `let`-borrow binding (`let i32[] v = h.items` then
    `v.push(9)`, `v.destroy()`, `f(poke v)`). A `let`-borrow shares the owner's DATA, so a
    reallocating push freed the owner's buffer, which the owner then freed again
  - **`CE2429`** (#352 ruling, #407): a write through an UNBOUND CHAINED borrow. The rule: a
    write receiver must reach its root -- a name -- through member and index steps only;
    everything past a call boundary is a temporary copy. `o.get().items.push(9)` compiled,
    printed the old length, and the leak counters balanced; the indexed and field-assign faces
    were internal errors. Reads through the chain stay legal, and the chained indexed READ
    (`o.get().items[0]`, a `CE0000`) was fixed with the gate. A FRESH temporary
    (`from([1, 2]).push(9)`) is rejected by the same rule -- the statement discards the value.
    Escapes: clone-mutate-rebuild (`o := Own.alloc(h)`), or a nested `Own(poke inner)` binding
  - `CE2096` (a constant) completes the set; `tests/unit/test_readonly_receiver_matrix.py` pins
    every kind x shape cell
- **Reference bindings: `poke`/`peek` in a binding position mutates or reads IN PLACE**
  (#300, shipped in three phases; #327). `foreach(poke r in rows.iter())`, `Own(poke x)`, and --
  on the new aligned enum payload layout -- a top-level match binding `Shape.Poly(poke p)` bind a
  POINTER into the owner's storage, so `p.push(9)` and `r.n := 5` reach the owner with no copy.
  The binding registers as a reference, so the existing rules apply by construction: a `peek`
  write is `CE2408`, a consume is `CE2411`, and the OWNER IS FROZEN while the binding lives
  (`CE2412` -- mutating the container inside the loop, or rebinding the scrutinee under a payload
  borrow, Rust's E0506). Fences: `CE2423` (a ref binding over an iterable whose items have no
  address -- a range, `HashMap.entries()`), `CE2424` (a ref binding in a NESTED pattern).
  **`poke self`** (#327) is the receiver's spelling: `extend Counter bump(poke self) ~:` makes
  `self.n := v` and `self.items.push(9)` reach the CALLER's value; `peek self` states the
  read-only default; a receiver parameter anywhere else is `CE2425`. The enum layout that makes
  the match phase possible is `{i32 tag, [K x i64] data}` -- 8-aligned payload, one offset
  authority, the `align=1` access family retired
- **`CE2415`-`CE2420`** (#314-#319): a reference type in the six positions that have no semantics
  for one -- a struct field (was a `CE0017` ICE), an enum payload (was silently untracked), a
  RETURN type (**compiled into a dangling read of a dead frame**), a nested `peek peek T`, a
  generic type argument (was a `CE0022` ICE; no `Maybe`/`Result` exemption, because those two are
  exactly how a returned borrow would escape into a `match`), and an extension/perk target (was
  permanently unreachable dead code). Two positions promoted to tested support by the same batch:
  a reference parameter in a function type (`fn(peek i32) -> i32`) and the lambda satisfying it
  (`|peek i32 x|`)
- **Consuming a borrow is `CE2411` everywhere, references and method parameters included**
  (#301, #310, #311, #333, #338). A `peek`/`poke` parameter handed to an owning position
  (`eat(a)`, `return Result.Ok(a)`, `Holder(a)`, `l.push(s)`) used to be a `CE0129` ICE, and a
  `let` bound from one was a **compile-clean double free**. `return self` / `eat(self)` /
  `sink.push(self)` -- and the explicit-parameter twins -- were compile-clean double frees too
  (#333). The `string` carve-out was removed (#338): the view it let escape DANGLED when the
  receiver was a caller's local, so the `Display` idiom is `return self.clone()` -- and
  `string.clone()` itself copies UNCONDITIONALLY now (#340; it used to pass an `owned = 0` source
  through as an alias, so the escape dangled exactly like the thing it escaped). `.clone()` and
  `.hash()` work on a reference receiver (#312, #308 -- both were ICEs)
- **`CE0131`** (#398): `??` in an extension or perk method body. These bodies return a bare value
  (`CE2091`), so there is no error channel to propagate into. It used to be a misleading `CE2508`
  ("change the return type" -- which nothing can satisfy), and a TEMPLATE nobody instantiated was
  accepted silently; the check runs at Phase 0 collection, so it covers both. A lambda inside such
  a body keeps its own error channel, so `??` inside one is legal (#399)
- **The HashMap key gate actually fires** (#272): `CE2054` (unhashable key) was dead code -- an
  unhashable key compiled and crashed at codegen; a key type reaching a foreign `ptr` was a raw
  `NotImplementedError`, now `CE2055`. A perk `hash` implementation on the key type satisfies the
  gate, and the map probes with it
- **Indexed assignment: `arr[i] := value`** (#261). Both array kinds, every element type, and an
  array that is a struct field. The form parsed already and fell through the rebind dispatch to a
  `CE0022` internal error. The index is bounds-checked through the same helper the READ uses, so
  `RE2020` at run time and `CE2012` for a literal index past the end of a fixed array come for
  free. It is an ownership sink: the element the write replaces is freed first, an owned source is
  moved (`CE2405` on a later use), and a source that reads through an owner is `CE2411` with
  `.clone()` as the escape. The write must be able to reach the owner, so it is rejected through a
  `peek` parameter (`CE2408`), a `match`/`foreach` binding (`CE2414`), a method receiver without
  `poke self` (`CE2421`), an unmarked parameter (`CE2422`), a `let` binding that borrows from an
  owner (`CE2426`), and a constant (`CE2096`). `ConsumingUse` gains its twelfth member
- **`const string[N]` works** (#260). A `string`-element array constant emits a
  `[N x {i8*, i32, i8}]` global with `owned = 0` on every element, so RAII never frees a literal.
  Index, `.len()`, `.get()`, `.iter()`, `.hash()`, copying into a local and shadowing all work. It
  used to emit NO global at all -- the constant evaluator cannot build a string value, because one
  needs a global to point at and the evaluator has no module -- so every USE reported `CE0055`
  while the declaration reported nothing
- **`.clone()` is total over types.** Every struct and enum has an auto-derived clone, and so do a
  primitive (a plain copy), a `string`, a fixed array, a dynamic array, `List@(T)`, `Own@(T)`,
  `HashMap@(K, V)` and a function value (its heap environment is duplicated through the fat
  pointer's `clone_ptr` -- the fat pointer is four words now). `extend i32 clone()`,
  `extend f64 clone()` and `extend string clone()` are `CE2097`, on the same footing as
  `extend P clone()`. A method call on a function value is validated at all now: `g.shout()`
  reports `CE2008` instead of an internal error
- **Type-argument inference through a borrow.** `fn f@(T)(peek T x)` called as `f(peek v)` infers
  `T`; `peek Pair@(A, B)` binds both. The instantiation collector also infers from a `.clone()`
  argument (`f(p.clone())`). A generic that only reads its argument takes it as `peek T`
- **A rebind re-initializes its binding.** `f(s); s := "new"; println(s)` compiles and runs: the
  rebind clears the move and the scope exit frees the new value. The rebind also frees the OLD
  value where the binding still owned it (a string buffer and a closure environment were not freed
  at this position before). A rebind on one branch of an `if` stays conservative
- **An owned temporary that no binding names is freed.** `println(go().realise("err"))`, a `??`
  unwrap, a string-method result, and a string-typed interpolation part (`"{s.upper()}"`) are
  registered into the print-argument frame and freed after output through the owned-bit-guarded
  destructor
- **The ownership seam has a no-bypass gate.** Every transfer in the backend goes through
  `backend/ownership.py`; `tests/unit/test_consuming_use_coverage.py` fails the build when any
  other backend module touches a move-mark primitive. The clone/destroy pair per type kind lives in
  one handler table (`backend/lifecycle.py`), with a totality test asserting both halves per kind
- **`CE2097`: an extension method cannot shadow a built-in** (#239). Every layer of method
  resolution -- validation, inference and code generation -- picks a built-in *before* falling back
  to extension methods, so a colliding extension is compiled and then never called. It is not
  lower-priority, it is unreachable, which is the bar the `CW3505` note sets for erroring rather
  than warning. Verified silently dead beforehand: `extend P hash()` returned the compiler's FNV
  hash, `extend i32 to_str()` printed `5` rather than the user's string, `extend Box@(i32) hash()`
  was never even examined, and `extend string len()` collided at *link* time with the stdlib symbol
  (`CE0007`). The check covers every built-in family -- the compiler-derived `hash()`/`clone()`, the
  primitive and string methods, the array methods, and the `Result`/`Maybe`/`Own`/`List`/`HashMap`
  methods -- keying on whether a built-in genuinely exists for that exact (type, name) pair, never
  on the bare method name. Perk implementations are the sanctioned override and are unaffected:
  they take precedence at every layer by design. The rule is now written down in
  `docs/design/method-resolution.md`
- **`CE2096`: an in-place array method cannot target a constant** (#248). `.fill()` and `.reverse()`
  mutate their receiver, and a constant is emitted as a `global_constant` -- i.e. `.rodata` -- so a
  store through its address would be undefined behaviour rather than a diagnostic. Both used to be a
  `CE0000` ICE; a naive address fallback would have turned that into a runtime SIGBUS instead. Copy
  into a local and mutate that; a local *shadowing* a constant is freely mutable
- **`CE2095`: a type that contains itself by value has no finite size** (#240). Reported with the
  cycle chain (`A refers to B refers to A`), the way Rust reports `E0072` and Go reports "invalid
  recursive type". Indirection stays legal (`Own@(T)`, a dynamic `T[]`, `List@(T)`); a *fixed*
  `T[N]` is by value and is rejected. `struct S: S inner` used to escape as a bare `ValueError`
  rendered as `CE0000`, and the fixed-array and struct-to-enum-payload cycles compiled silently.
  A pure-enum cycle is still `CE2052`, which is more specific
- **Explicit call-site type arguments** (#235, closing #137 part 2): `identity@(i32)(5)`. All-or-
  nothing (`CE2062` on a partial list; a trailing pack relaxes the count), and only on a direct call
  to a named free function (`CE6102` on a method or indirect call). This makes a type parameter that
  appears only in return position expressible: `fn empty_list@(T)() List@(T):`
- **Auto-derived `.clone()` on every struct and enum** (#134) -- the explicit deep copy that
  complements move-by-value, registered in Pass 1.8 alongside the hash derivation
- **A syntax-error diagnostic family, `CE6001`-`CE6010`, `CE6101`, `CE6102`.** A syntax error used to
  bypass the reporter entirely: Lark's raw dump went to stderr with no code, no span and no caret,
  and it did not even set `has_errors`. Syntax errors now carry a code, a location, caret art, the
  expected-token list (capped at 8) and, where one applies, a `help`
- `CE4010`: generic perks (`perk Foo@(T):`) are rejected at declaration. They used to be silently
  accepted and inert. `CE4008`/`CE4009` were deleted as unreachable once this landed
- `CE0119` is now actually raised for a malformed `expand` -- a non-`Name` iterable, a name that is
  not the function's pack parameter (both previously unrolled silently to zero statements), or an
  `expand` in a function with no pack at all (previously a backend ICE)
- `CE2410`: moving `main`'s `string[] args` by value is now a compile error. It is a borrowed view of
  the process argv, so a by-value move made the callee free argv and double-free
- `CE0125`, `CE0121`, `CE0123`, `CE0127`, `CE2016`, `CE2062`, `CE6102` registered; `RE2023` replaces
  an unregistered `RE9999`
- Nested generic element types now render correctly in `List.debug()` / `HashMap.debug()` headers
  (#236) -- `List@(List@(i32)) {` rather than `List@(List<i32>) {`

### Changed
- **No Python traceback can reach a user.** Every failure -- grammar, AST builder, semantics, backend,
  stdlib -- renders as a structured diagnostic. `--traceback` opts one back in and appends it after
  the diagnostic. A compiler crash is a reported `CE0000` ICE and **exits 2**, not 1 (1 is the
  warnings code, which the test harness scored as success)
- The borrow checker now has an arm for every expression node (`CE0125` backstop). The previous
  silent fall-through meant *no borrow checking at all* for unhandled nodes -- the root cause of a
  bloom use-after-free that segfaulted, an unchecked range bound, and unchecked perk bodies
- `.destroy()` through a `poke` parameter now reaches the caller, via a cross-unit destroy-effect
  summary. This also fixed a pre-existing false positive where a `.destroy()` in one `if` arm leaked
  into its sibling arms
- The incremental cache key folds in a compiler-source digest, so editing any compiler `.py` is a
  cache miss by construction; `--clean-cache` is never needed for correctness. The cache is also safe
  for concurrent compilers
- `./nori` no longer swallows exit codes (#234) -- `./nori install nosuchpkg` exits 1
- **A user-declared struct is emitted as an LLVM identified type** (`%Point = type {i32, i32}`)
  rather than an anonymous literal (#257). Internal, with no surface-language effect, but it
  changes the shape of emitted IR and two rules follow from it. `IdentifiedStructType` is a
  *sibling* of `LiteralStructType`, not a subclass, so an `isinstance(..., ir.LiteralStructType)`
  check now means specifically "an anonymous fat pointer" -- use `ir.types.BaseStructType` for
  "any struct". That distinction also removes a latent shape collision: while user structs were
  literal, a `struct S: i32 a; i32 b; ptr p` matched `is_dynamic_array_type`'s `{i32, i32, T*}`
  sniff. The identified types live in a context owned by the codegen, not llvmlite's
  process-wide `global_context`, so two compilations in one process cannot inherit each other's
  layouts; symbol tables now also carry their module's type declarations so the `.slib` merge
  path re-emits them
- `destructors.py` no longer threads an explicit `builder` parameter through its 12 emitters
  (#257). The ambient `codegen.builder` is the backend's convention -- 1388 uses across 78 files
  -- and this was the only file imposing a second one, which is what let an out-of-line body
  emit into two functions at once
- **The borrow checker is a package** (`semantics/passes/borrow/`, the same shape as
  `passes/types/`), deduplicated and dispatched with `match`; diagnostic text verified identical
  across the split. Three diagnostics moved to where they can be answered: `CE2400` is emitted by
  Pass 1 now, so borrowing a constant reports "cannot borrow a non-local" instead of `CE1001`
  "undeclared identifier" about a constant declared two lines up (#330); `CE2401` (move of a value
  borrowed in the same statement, `both(poke s, s)`) is emitted at the consuming use, where it can
  actually fire -- its old site ran before the value walk, so the shape was a compile-clean double
  free (#329); `CE2402` is retired as unreachable. The scope pass gains the `CE0130` totality
  backstop (#245 -- `expand` statements used to get no scope analysis at all)
- **Method resolution has one answer site per question** (#269, #273, #296): the return-type
  tables and the family resolution order are unified, and LOCAL-WINS holds everywhere -- a local
  named after an enum used to resolve to the enum, so a method call on it was a `CE0017` ICE and
  a field read a `CE0034` ICE

### Fixed
- **Silent wrong data, five separate roots:**
  - an UNSIGNED value read through an index, a struct field, a container `get()`, a `??` result
    or `Maybe.realise()` printed as SIGNED -- `u8 255` printed `-1`, `u16 40000` printed `-25536`
    (#379)
  - `open(2)` was declared with a FIXED third parameter while the libc function is variadic, so
    on macOS arm64 the file mode was read off the stack: `copy()` gave its destination whatever
    happened to be there -- `0140` in one program, `0540` in another (#363). Variadic libc
    functions are declared `var_arg` now, and `tests/unit/test_stdlib_copy_mode.py` asserts the
    mode from pytest, because CI structurally cannot reach the macOS-arm64-only miscompile
  - two units with one lambda each collided on `__lambda_0`, so the second unit's closure
    **silently ran the first unit's body** (#402)
  - a moved-out flag leaked across an `if` join (`owns_no_heap`), so a program compiled, moved
    the value, and printed an EMPTY string with no diagnostic (#321)
  - the return-type stamp at a perk boundary was left unresolved, so
    `8.label().expect("boom")` on a `Maybe@(string)` printed an INTEGER (#387)
- **The leak cluster, second round.** Every stdlib call that passes a `string` where the callee
  wants a C string leaked the marshalled copy -- literals as much as owning values, 13 generated
  sites plus `open()`; marshalling now happens at the call site through one seam and is freed at
  scope exit (#291, #292). Every UNBOUND owning temporary leaked -- `give()??[0]`,
  `from([1, 2]).len()`, `a.clone()[0]`, `make_list()??.len()`, `make_own()??.get()` -- because
  the narrow registration router knew only the kinds whose storage is the alloca; one complete
  router now serves them all (#382). Three more owned temporaries had no owner: a string
  temporary outside a print argument (`go().realise("err")` -- unbounded in a loop), the print
  frame on a `??` early-exit path, and a bare enum constant initializer (`Shape.Empty`) (#293,
  #295, #289). A rebind through a `poke i32[]` parameter leaked the old buffer, and the `string`
  twin was a DOUBLE FREE, exit 133 (#304, #303; a `poke List@(i32)` parameter was a false
  `CE2002` "cannot assign List@(i32) to List@(i32)", #305)
- **The borrow checker's control-flow joins** (#287, #294, #321-#324): a rebind now clears every
  stale fact, so five false positives are gone -- `CE2406` after re-initializing a destroyed
  value, `CE2405` after a returning `if` arm and in a second `match` arm, `CE2412` in a sibling
  arm, `CE2411` after re-initialization -- and the one SILENT case (#321) is under "silent wrong
  data" above. A match/foreach binding shadowing an outer local gets its own scope (#337 -- a
  false `CE2411` after the match; #341 -- the item's type leaked out of the loop, a false
  `CE2006`)
- **Function types carry their modes, in both directions.** The `poke` -> `peek` coercion used to
  travel INTO a stored function type, so `let fn(peek i32) -> i32 g = poker` accepted a `poke`
  callee and `g(peek n)` wrote through a read-only borrow with no diagnostic (#335) -- borrow
  modes in a function type are invariant now (`CE2002` both ways). And `nom` was dropped by 8 of
  the 9 places that build a `FunctionType` and compared by none, so a `nom` in a fn-type
  annotation was a false `CE2427`, and dropping the marker to satisfy it was a compile-clean
  DOUBLE FREE (#368); every rebuild preserves the modes and `types_compatible` compares them.
  An indirect call through a fn-typed STRUCT FIELD skipped borrow registration entirely, so a
  program that is `CE2407` through a fn-typed local compiled clean and READ FREED MEMORY (#365)
- **A method call on a chained or indexed receiver works** (#285, #286, #284, #288, #265): a
  field or method chained onto `.realise(x)` was a `CE0000`; `rows[0].hash()` /
  `rows[0].clone()` on a struct or enum element was a `CE0019`; a dynamic array of a user
  struct/enum could not even be FILLED (`arr.push(P(3))` -- a false "expected P, got P"), and
  `Row[]` where `Row` has an `i32[]` field now hashes -- the old `CE0052` rejection was this bug
  wearing a different code; a fn-typed rebind was a false `CE2002`; and a static constructor as
  a PLAIN enum-constructor argument (`Boxed.Wrap(Own.alloc(h))`) was a false `CE0055`
- **A dynamic array has ONE value convention** (#281, #283, and two unfiled twins): `emit_expr`
  yields the `{len, cap, data}` descriptor BY VALUE everywhere, so `Own.alloc(from([1, 2, 3]))`
  and `l.push(from([1, 2]))` no longer die with `cannot store {i32,i32,i32*}* ...`, and
  `o.get().len()` / `o.get()[0]` work. Separately, `List@(i32[])` and `HashMap@(K, i32[])`
  failed with `CE0124` because each container hand-rolled its element-type reader and none had
  an array case -- one shared reader now (`docs/design/array-representation.md` is the spec)
- **An array literal's elements are context-typed in every position that has an element type**
  (#378): a wide literal in a `let`/`const`/`from([...])` was a false `CE2070`, and a plain
  `[1, 2]` against an `i64[2]` field, argument, return or payload was a false
  `CE2028`/`CE2006`/`CE2031`. A NEGATED literal was re-checked against i32 after it was stamped,
  so `let i64 a = -4294967303` was a false `CE2070` with no array anywhere
- **Extension and perk boundaries propagate the declared type** (#387): a generic constructor at
  a method's RETURN (`extend i32 halved() Maybe@(i32)`) or as a method-call ARGUMENT
  (`x.method(Maybe.Some(41))`) was a `CE2008`/`CE0113`/`CE0017`/`CE0055` depending on the type;
  one resolve-then-propagate seam answers all of them
- **Generic-target extensions are read like any other** (#389, #391, #394, #392): an extension
  spelled `extend Box@(T)` or `extend List@(i32)` was never COLLECTED from (false `CE2001`);
  every instantiation SHARED the template's body, so `extend Box@(T) unwrap() T` at
  `Box@(string)` was a compile-clean DOUBLE FREE (it is `CE2411` there now, and legal at
  `Box@(i32)`); an extension on a generic ENUM target compiled into dead code (every call a
  false `CE2008`); and a generic call typed through `self` in such a body was a `CE2061` --
  the monomorphized copies feed a second collection round now
- **Lambdas lift everywhere a statement lives** (#400, #403, #404, #399): a lambda declared in
  an `if`/`elif` arm was a `CE0055` ICE; `|i32 x| may_fail(x)??` drew a false `CW2511`/`CE2511`
  (a lambda has its own error channel); a multi-unit program whose generic extension and
  instantiation sat in different units failed at LINK with a duplicate symbol (`weak_odr` now);
  and a lambda in an extension/perk body lifts too
- **A concrete type argument in an extension target now CONSTRAINS** (#393; the ruling and the
  mechanism are in `docs/design/method-resolution.md`). `extend Box@(i32)` applies to
  `Box@(i32)` and to nothing else, exactly as a perk implementation on the same target already
  did. The argument was stored as a type-parameter NAME and substituted positionally, so the
  method registered for every instantiation of the base type: `extend Box@(i32) tag()` answered
  a `Box@(string)` receiver and printed its answer, and the same declaration with
  `self.value * 2` in the body was a `CE0000` on that receiver. Four consequences, all user
  visible:
  - **Two fully-concrete targets are two methods**, so one method name serves both.
    `extend Box@(i32) tag()` beside `extend Box@(string) tag()` used to be a false `CE0101`,
    because both were one template for a single `(base name, method)` slot
  - **A template plus a concrete target for one name is rejected** (`CE0101`, relational, either
    declaration order). Sushi has no specialization: an unreachable declaration is a diagnostic
    (`CE2097`'s rule), and under most-specific-wins whether the template's body is dead code
    would depend on which instantiations exist elsewhere in the program. The escape is a perk
    implementation on the concrete target
  - **A partially-concrete target is `CE2098`** (`extend Pair@(i32, U)`). It used to compile and
    run. Rejecting it is what keeps a specificity-ordering rule from ever being needed
  - **The diagnostic names the target it turns on** -- `extension method 'tag' for 'Box@(i32)'`,
    where it used to elide the arguments as `Box@(...)`
  Found by the test batch, and fixed here too: **a perk implementation on a concrete generic
  target with more than one argument never registered.** The perk-impl table built the target
  name itself and joined the arguments on `','` where the interned type name joins on `', '`, so
  `extend Pair@(i32, string) with Tagger` registered under `Pair<i32,string>` while the receiver
  resolved to `Pair<i32, string>` -- every call was `CE2008 undefined function`. The
  single-argument case matched by coincidence, which is what hid it
- **A dynamic array or a `List@(T)` of `i16`/`i64`/`u16`/`u64` was a `CE0079` internal error**
  (#375). `get_element_size_constant` was a hand-written chain of `==` comparisons naming i32,
  i8, pointer, float, double and struct -- and no other integer width -- so eight ordinary
  instantiations crashed the compiler. Its sibling `calculate_llvm_type_size` read the width off
  `ir.IntType` all along, which is what made "the two disagree" the shape of the bug rather than
  "the language does not support i64". It reads the width now.
  `tests/unit/test_element_size_is_total.py` asserts the two agree over every integer width, so
  the table cannot go partial again. `HashMap@(K, V)` was never affected: its entry type is a
  struct, which takes the `getelementptr(null, 1)` arm
- **A missing `main()` is a real diagnostic** (#251, `CE3007`), and it names `--lib`. The missing
  `_main` used to reach the LINKER, so the user got raw `cc` stderr followed by a `CE0000`
  "this is a bug in the Sushi compiler" -- for a condition in their own program. A failing link is
  `CE3008` now, carrying the linker's own output as notes; `subprocess.run(..., check=True)` let
  `CalledProcessError` escape to the top-level guard, which renders any uncaught exception as an
  ICE. One helper serves both link paths, and the intermediate `.o` is removed on the failure path
  as well as the success path
- **Five `CE0096` diagnostics printed their own placeholders** (#270) -- an f-string body passed
  without the `f` prefix, so `{receiver.id}.{method}()` reached the user literally. One is
  reachable from ordinary source: a stdio method call without `use <io/stdio>`
- **`CE0004` had two unrelated meanings** (#271). It is registered as `duplicate struct '{name}'`
  and was also emitted as a file-utility ARITY error, with `func`/`expected`/`got` -- so the
  message was about the wrong thing and none of the three parameters matched the template. The
  arity case is `CE2009`, the code the auto-derived builtins already use
- **A foreach binding shadowing an outer struct of a different type read the wrong field index**
  (#279, silent wrong data) -- the backend now resolves the binding's type through the scope-aware
  resolver, which also fixes `CE0056` on a field of a List/array iterator binding (#263) and on a
  nested `Own(inner)` pattern binding with a struct payload (#258)
- **Re-wrapping an enum-payload match binding into a constructor no longer double-frees** (#277,
  was exit 133 with no diagnostic). A match binding is a borrow and a constructor field takes
  ownership, so the shape is rejected at compile time with `CE2411`; the escape is
  `Shape.Poly(p.clone())`
- **A by-value `string` or `fn(...)` parameter no longer leaks.** The seam marked the caller's
  value moved while the callee freed nothing, so a heap string passed by value (`take(b)`) and a
  closure passed by value (`apply(make(2)??, 6)`) leaked their buffers. The callee owns and frees
  them now (see Breaking)
- **Built-in method calls have a return type again** (#239). A method call whose type Pass 2 cannot
  infer is not reported -- `validate_assignment_compatibility` treats an unknown value type as
  nothing to check -- so the annotation goes unvalidated and the mismatch surfaces in the backend as
  a `CE0017` internal error. Three families were affected, for three different reasons:
    - **struct/enum `.hash()` / `.clone()`**: `METHOD_TYPE_REGISTRY` had no checker for a plain
      `StructType`/`EnumType` at all. The new one is registered *ahead* of the container checkers
      (`check_result_methods` claims any method name on a `Result@(T, E)` receiver, and those carry
      an auto-derived `clone()`), and declines `Own@(T)`/`List@(T)`/`HashMap@(K, V)`, whose
      registered hash Pass 2 validation rejects anyway.
    - **every primitive method**: a regression. The inference path read the builtin-method registry,
      which the *backend* populates at import time -- and the pipeline imports codegen lazily, after
      semantic analysis, so it is empty when Pass 2 asks. It had been dead since the commit that
      removed the last `semantics -> backend` import, which was also what had accidentally been
      warming that registry. `let u32 b = f64val.to_bits()` did not even ICE: it compiled and
      silently truncated the 64-bit IEEE-754 pattern to 32 bits. Primitive return types now come
      from a semantics-side table keyed per (method, receiver), since `to_bits` is
      receiver-dependent (`f32 -> u32`, `f64 -> u64`).
    - **`string.to_str()` / `string.hash()`**: `infer_method_type` is first-match-wins, and the
      string checker matched on the receiver type alone -- so it claimed every method name on a
      `string`, and a claim whose inferrer then returns `None` ends the chain instead of falling
      through. Each checker now claims only what it can actually type.

  A perk implementation of the same name still wins at inference, matching validation and dispatch
- **`EXPECT_NO_LEAKS` is enforced by `--enhanced`** (#241). It was gated on the separate `--leaks`
  flag, so a plain `--enhanced` run skipped all 96 leak-annotated tests in silence -- no check, no
  skip notice, nothing in the summary -- and a leaking program passed the full suite. The issue
  described the `--enhanced` check as "weaker" than `--leaks-only`; it did not run at all. The
  interposer is now built on every enhanced run (gating that too meant a fresh checkout degraded to
  96 "not built" skips), a skipped assertion is recorded against the **test** name rather than the
  throwaway temp-binary name that maps back to nothing, and the summary groups skips by reason
  instead of claiming a hardcoded "no leak checker on `<platform>`" that was already wrong for the
  timeout and no-report cases. The two `test_warn_shadow_owning_*` tests, which `--enhanced` did not
  execute at all, now run. Cost of the new default: the full suite goes from 343s to 400s
- **A self-referential container field can be constructed, not just declared** (#257).
  `struct Tree: List@(Tree) kids` declared since #240 but `Tree(1, List.new())` was a `CE0000`
  ICE, so half the feature was unreachable; the `Node[]` spelling failed the same way with a
  different message. The issue described one root cause; there were **two**, and the `List`
  shape hit both. (1) A struct's LLVM type tied its recursive knot by caching an empty
  `LiteralStructType([])` placeholder and re-caching a new literal after walking the fields —
  which cannot work, because a literal struct type is a structural *value* with nothing to
  fill in, so the `{}` the walk had already embedded stayed empty forever and every element
  GEP through it had stride **zero**. User structs are now LLVM *identified* types
  (`%Tree = type {i32, {i32, i32, %Tree*}}`), whose `set_body` fills in place so the knot
  ties itself; `List`/`HashMap`/`Own`/`Entry` stay literal, being anonymous layout
  descriptors whose shape other backend code builds directly. (2) An out-of-line destructor
  body is emitted lazily, mid-emission of another function, and threaded its own builder
  down while the helpers it calls reach for the *ambient* `codegen.builder`/`codegen.func` —
  so the element loop landed in the caller's function and the element-destructor call in the
  destructor, referencing a value defined elsewhere. Both are now swapped for the duration,
  as the clone twin and the closure env destructor already did. Fixing either alone was
  unsafe: (2) without (1) would have replaced a compile error with a **double-free**
- **An array constant is usable directly** (#248): `PRIMES[0]`, `.len()`, `.get()`, `.iter()` and
  `.hash()` all worked only after copying the constant into a local, and were otherwise
  `CE0000: KeyError: 'undefined name: PRIMES'` -- so the documented feature was half-usable. The
  cause was an asymmetry inside name resolution, not a missing fallback: `emit_name` had always known
  about global constants, but every path that needed a name's *address* went straight to the
  local-alloca table. Copying into a local worked precisely because it is the only shape that never
  asks for the address. `backend/expressions/names.py` now owns both halves (`resolve_name_slot`,
  `resolve_name_semantic_type`) and six sites route through them, so the two cannot drift again.
  Reads compile to a `getelementptr` on the read-only global -- no copy, so constants stay zero-cost.
  Fixed with it: constants **shadowed locals** rather than the reverse, so with a `const i32[3] X` in
  scope a local `let i32[4] X` read the constant (`CE0017`) while `X[0]` read the local, and the
  scope pass never marked the shadowing local used (a bogus `CW1001`). Mutating a constant is now
  `CE2096`. Two adjacent gaps found here are filed separately: `const string[N]` never emits its
  global at all (#260), and `arr[i] := v` is unsupported and ICEs for locals too (#261)
- **`find_local_slot` fails as a diagnostic, not a bare `KeyError`** (#248). A name the semantic
  passes already accepted must resolve in the backend; when it did not, the `KeyError` reached the
  top-level guard as an anonymous `CE0000`, which is how five separate missed sites all reported
  identically with nothing naming the gap. It now raises the registered `CE0055`, with
  `try_find_local_slot` as the interrogative form for callers that have a real answer for "not a
  local" -- a global constant, a function reference, a struct field. `tests/unit/`
  `test_find_local_slot_invariant.py` gates it from the AST, so a future caller cannot quietly opt
  back out by catching `KeyError`
- **`Own@(T).get()` no longer hands a borrow to an ownership sink** (#256). `get()` is a
  dereference: it loads the payload uncopied, so the value is a view of storage the `Own` still
  frees. Nothing downstream knew that, so every by-value sink took a second owner of the same heap
  and both freed it. `let Holder back = o.get()`, `takes(o.get())` and `return Result.Ok(o.get())`
  died with SIGTRAP, and `match o.get():` on an owning enum freed the container's payload outright
  via the unowned-temporary path (#159). A `.get()` source is now treated exactly like a
  `MemberAccess` field read — cloned at the sink, per `docs/design/move-semantics.md` §3 (*"ownership
  sinks move; reads from a continuing owner copy"*) — which also retires the narrow name-based
  exception #106 added at the `let` sink, the only sink that knew. Reading straight through a
  get-out (`o.get().field`) takes no owner and still copies nothing. Deep-copying a payload that
  owns nothing is free, so only owning payloads pay; nested `Own@(Own@(T))` now costs one copy per
  level at a sink, the same residual copy §3.1 already accepts for `s.field` and on the same terms
- **Recursive structs compile** (#240). A struct referring to itself through any indirection --
  `Own@(Node)`, `Maybe@(Own@(Node))`, `List@(Node)`, `Node[]` -- was a `CE0000` `RecursionError` on
  *declaration alone*, which broke `docs/examples/20-ownership.sushi` and the linked-list pattern it
  teaches. The root cause was type identity, not the wrapper chain the issue named: `StructType` and
  `EnumType` hashed on the name but compared on the fields/variants, so two instances of one type
  resolved to different depths hash-matched and compared *unequal*, and resolution deep-walked struct
  fields to make structural equality agree. That walk cannot terminate on a cyclic type. The same
  defect was visible with no recursion at all (`CE2002: cannot assign Own@(T) to Own@(T)`) and is the
  root of the `CE0126` class. Named types are now identified nominally, as in Go and Rust; see
  `docs/design/type-identity.md`
- Reading a field straight off `Own@(T).get()` (`o.get().x`) reported `CE0069`, an internal-error
  code, for ordinary user code. Binding the value first already worked
- A generic-enum constructor nested inside a concrete-struct constructor
  (`Own.alloc(Holder(0, Maybe.None()))`) was never given its type and reached the backend as
  `CE0113`. Type propagation into constructor arguments only recursed for *generic* structs, so how
  deep it went depended on whether an intermediate type happened to be generic
- Declaration spans were dropped when per-unit symbol tables merged into the global table, silently
  demoting every diagnostic reported against it to tier 1 (no file:line:col, no caret)
- A cluster of RAII/leak defects: `Result@(T, E)` payloads are destroyed at scope exit (a
  `Result@(string, E)` used to leak unless the caller unwrapped it), `Own@(T)`/`List@(T)` nested
  inside a composite are destroyed, fixed-size arrays and their elements are destroyed, `getcwd`'s
  buffer is freed, an owning element is deep-copied out of `List.get()`, a `Result`/`Maybe` method
  receiver is emitted exactly once, and unowned `Result`/`Maybe` temporaries are destroyed
- `HashMap` and `List`/`Own` struct-field clone and destroy (#181)
- `Result@(T, E)` is now an ordinary interned `EnumType` like `Maybe@(T)`; the separate `ResultType`
  dataclass is deleted. The dual representation was the root of a Result-payload leak and of two
  identically-printing Results comparing unequal
- The `HashMap` probe loops are bounded, fixing a segfault on a destroyed map
- Indexing a fixed-size array through a struct field; inferring a struct type through an array index;
  loading a dynamic-array default in `realise()`; inferring `Own@(T)` method return types so an
  inline `match Own.get()` resolves; propagating the element type to an inline `Own.alloc` constructor
  argument
- Extension and perk-impl return expressions are now type-checked
- Quality gates: `ruff` clean at F,E,W,B and `mypy` clean over `internals`/`compiler`/`packager`/
  `sushi_stdlib`, both blocking in CI, alongside the cross-platform malloc-interposer leak gate
- **The wheel ships the stdlib bitcode** (#413; fixed after the section above was written,
  and shipped in the published 0.11.0). hatchling honours `.gitignore` when it selects
  files and the prebuilt bitcode has been gitignored since #155, so the first wheel carried
  zero `.bc` files and every stdlib-using program died at the missing-module rebuild.
  `tool.hatch.build.targets.wheel.artifacts` is the designed escape for a VCS-ignored build
  output. Two more holes went with it: `upload-artifact` drops hidden files, so the
  `.build_fingerprint` marker never reached the wheel; and excluding `sushi_stdlib/build.py`
  made an installed wheel compute a digest its own marker did not match, because the
  freshness fingerprint hashes that file. The release workflow now asserts all three on the
  built wheel before it publishes, and prints the inventory when one is missing.

### Testing
- The leak gate tells the truth in three more cases: a freed address reallocated by an untracked
  library no longer reports a false `DOUBLE_FREE` (#359); a colliding insert no longer consumes a
  LIVE tombstone, which made a genuine double free go unreported (#371); and an unsupported
  platform is a recorded skip instead of "interposer not built" (#275)
- The test harness itself is ruff-linted, in CI and pre-push -- 38 real harness defects fixed
  (#274) -- and a misconfigured stdlib registry entry raises loudly instead of registering
  nothing (#247)
- `tests/unit/test_path_references_exist.py`: every backtick-quoted `dir/file.ext` reference in
  documentation and comments must name a real file (#366). Its first run found 13 stale
  references beyond the 7 the issue filed

### Documentation
- **`tests/docs_sweep.py`** (#297): compiles every self-contained ```sushi block under `docs/`
  with a four-way outcome -- pass (exit 0 or 1; a warning is not a failure), expected-error
  (`<!-- docs-sweep: error CExxxx -->` on the line above the fence), skip
  (`<!-- docs-sweep: skip (reason) -->`), fail. A tool to run BY HAND, periodically --
  deliberately not a CI job. At close: 249 candidate blocks, 0 failing; the 13 genuinely
  drifting blocks were FIXED, not marked
- The seven stale references to the deleted `semantics/passes/borrow.py` are fixed, preferring
  symbol names over line numbers (#366)
- The borrow model is documented as one table across the language reference, the guide, the
  memory-management page and the tutorial; `docs/design/borrow-model.md` is the normative spec
  for how a value crosses a call boundary, and `docs/design/borrowing.md` for the reference
  mechanisms (#360)

## [0.10.0] - 2026-07-07

The closures release. Tier 1 closures are complete, and three follow-ups land together: an
opt-in combinators module, call-through arbitrary function values, and generic-function
references. This supersedes the 0.9.0 note that there were "no closures in v1".

### Added
- `use <collections/iter>`: `map`, `filter`, `fold`, and `compose` over `List<T>`, as ordinary
  generic free functions. This is the first Sushi-source standard-library module -- a bundled
  `.sushi` file merged as a compilation unit and monomorphized through the normal generic
  pipeline (no bitcode; nothing emitted unless a combinator is instantiated). Element types are
  copy/primitive for now
- Call-through arbitrary expressions that evaluate to a function value (T2.4): a captured closure
  called in a lambda body (`env.f(x)`, the basis for `compose` and capturing-and-calling a
  closure), a fn-typed struct field called directly as `obj.handler()` (a same-named method
  wins), and call-through a `List` get-out or parenthesized expression (`fns.get(0)??(x)`,
  `(e)()`)
- Generic-function references (T2.3): a generic function may be referenced as a value when an
  explicit function type is present, e.g. `let fn(i32) -> i32 g = identity` with
  `fn identity<T>(T x) T`. Passing a generic-fn reference into a higher-order function works via
  such a typed binding

### Changed
- The `??` operator now unwraps a first-class function call's result and a `Maybe` `Some`
  payload during type inference, so a function value called in a lambda body infers its return
  type. As a result, two type mismatches that previously surfaced as a backend cast failure now
  report the precise front-end `CE2002` at the assignment
- `CE2094` no longer rejects capturing-and-calling a closure value; an owning closure value is
  move-captured into the environment like `List`/`Own`
- `CE2093` is lifted for a generic-fn reference that has an explicit expected function type; a
  bare reference with no expected type (an argument position without a typed binding) still
  reports `CE2093`

## [0.9.1] - 2026-07-06

A maintenance release: a new safe process-spawn stdlib primitive (the last self-hosting
linchpin), the correctness fixes surfaced by the 0.9.0 stdout-correctness test baseline, and a
documentation-link fix.

### Added
- Safe process spawning in `sys/process`: `run(string cmd, string[] args) -> Result<ProcessOutput,
  ProcessError>`. Built on `posix_spawnp` — argv, no shell — it returns the child's exit code plus
  separately-captured stdout/stderr in `ProcessOutput`; a non-zero exit is `Ok`, and `SpawnFailed`
  / `SignalReceived` are the `ProcessError` variants. `run("clang", [...])` is verified end to end,
  completing the text-IR -> toolchain path for self-hosting

### Fixed
- `Maybe<T>` / `Result<T, E>` `.realise(default)` crashed for a struct payload with a nested
  aggregate field
- Nested `Own<Own<T>>` was double-freed on cleanup; ownership is now coherent through the nested box
- `HashMap.debug()` corrupted string keys/values in its output

### Testing
- Established a stdout-correctness test baseline: the runtime-output ratchet is at gap 0
  (`BASELINE = 0`) with a quarantine guard, so a wrong codegen result can no longer pass the suite
  silently
- Fixed stale hard-coded paths in the file-I/O tests

### Documentation
- README documentation links now point to the rendered docs site

## [0.9.0] - 2026-07-04

A maintenance release: one new language feature — context-typed numeric literals — plus a
batch of correctness fixes surfaced by a documentation audit, a diagnostic-wording change, and
CI/docs improvements.

### Added
- Context-typed numeric literals (Rust/Go untyped-constant model): a bare numeric literal takes
  its type from its expected/context type — annotation, const, function argument/return, struct
  field, array element, and binary-op operand (`a + 1` where `a: u8` types the `1` as `u8`) —
  range-checked at compile time. A literal with no numeric context still defaults to `i32`/`f64`.
  This is literal *typing*, not value coercion (an already-typed value still needs `as`)
  - New diagnostic **CE2073** (context-typed literal out of range for its target type); **CE2070**
    retained for a context-free literal that overflows its `i32` default

### Changed
- Diagnostic wording: user-facing "rebind" renamed to "reassign" — **CE1002** now reads
  "assignment to undeclared variable" and **CE2401** "cannot move/reassign"

### Fixed
- One-argument `Result<T>` annotation was rejected (CE2001); it now normalizes to
  `Result<T, StdError>` at parse time
- `foreach` / `.iter()` over a borrowed dynamic array (`peek`/`poke T[]`) failed with CE0042
- Higher-order function call-through (`??` through an `fn`-typed parameter) was order-dependent
  (CE0055 depending on definition order)
- `Maybe<enum>.realise(default)` with a non-primitive (enum) payload misrouted to the `Result`
  handler and failed to lower (CE0017)
- Loop-body locals abandoned via `break`/`continue` were never freed (RAII leak); a bounded
  loop-exit cleanup now frees them exactly once without double-freeing locals that outlive the loop
- Inline `match` / `??` on stdlib builtins (`getcwd`, `getenv`, `.find_last`) failed with CE0055 /
  "undefined name" unless the call was first bound to a `let`

### Documentation
- Language reference updated for context-typed numeric literals
- `sys/process` guide examples corrected (all 20 examples compile with zero errors/warnings)
- First-class-functions design note reconciled with the implemented compiler behavior
- CI: docs site auto-deploys after the Tests workflow passes on `main`

## [0.8.0] - 2026-06-11

A milestone release centered on self-hosting enablers: a foreign function interface, three
forms of variadic functions, generic instantiation across library boundaries, and first-class
functions — alongside a hardened test suite, asserted diagnostics, and a large batch of
correctness fixes.

### Added
- Foreign Function Interface (FFI) for calling C
  - `unsafe external "C" as <ns> [because "..."]:` blocks with namespaced call sites
    (`libc.strlen(s)`)
  - Opaque, unmanaged foreign `ptr` type (LLVM `i8*`), exempt from borrow checking and RAII
  - `string` arguments auto-marshalled to C `char*` and freed at scope exit (no leak)
  - Variadic externs: a bare trailing `...` binds libc varargs (`printf` family)
  - Full `ptr` quarantine — unit gate, and rejection of `ptr` in public APIs, operators, method
    calls, and generic arguments; diagnostics CW5001 and CE5001–CE5012
- Variadic functions in three deliberately separate forms
  - Native homogeneous `...T` — trailing arguments collected into an owned `T[]`
  - Parameter packs `...Ts` with a compile-time-unrolled `expand` block (heterogeneous, generic,
    zero-cost) — including perk-constrained packs
  - Parameter packs ship and monomorphize across `.slib` library boundaries
  - Diagnostics CE0114–CE0119, CE2090, CE2091
- Generic instantiation across `.slib` library boundaries
  - Generic functions, generic structs/enums, and variadic-generic packs ship as source templates
    and monomorphize at the consumer
  - Concrete perk implementations ship and register at the consumer
  - Export closure of library-private symbols an exported generic transitively references;
    CE5006 narrowed and CE5007 added
- First-class functions
  - Function types `fn(P...) -> T [| E]` and function values: reference a top-level function,
    store it in a variable/struct field/`List`, pass it, and call through it (no closures in v1)
  - Diagnostics CE2092 (call-through mismatch) and CE2093 (illegal/generic function reference)
- Testing and tooling
  - `pytest` layer for compiler internals (fingerprints, cache, semantic errors)
  - Dedicated enum suite and end-to-end incremental-compilation/cache tests
  - Performance regression harness (report mode)
  - Error codes asserted on the compilation path, with a broad diagnostics backfill

### Changed
- Runtime validation is the default for tests; CI runs the enhanced runner on a macOS + Linux
  matrix
- Internal refactors: `stdlib.py` split into a `stdlib/` package; `TypeValidator` decomposed into
  focused collaborator modules
- CI: GitHub Actions bumped to Node 24 runtimes; tests run on `merge_group`

### Fixed
- i64 width correctness across inference, printing, comparisons, and literals
- Unsigned `/` and `%` no longer emit signed `sdiv`/`srem`
- CE0021 crash on `Result<ptr>`; `ptr` is confined to its declaring unit (CE5008)
- Heap-owning struct value semantics (independent buffer per by-value argument)
- Local `List<T>` variables freed via RAII; dynamic-array RAII leak on the all-but-one return
  path
- `string[]` heap corruption from an element alloc-size mismatch
- `List<EnumType>.destroy()` internal compiler error
- `compute_unit_fingerprint` crash on enums
- `bool` string methods rendering as `0`/`1` in interpolation
- Direct `.hash()` on an enum value (CE0019 internal compiler error)

### Documentation
- Unified MkDocs site combining the guided tutorial and the reference, with Sushi syntax
  highlighting
- New guides and tutorial chapters for FFI / foreign pointers, variadic functions, and
  first-class functions
- Design notes for variadics and first-class functions
- CHANGELOG backfilled for 0.7.0 and 0.7.1

## [0.7.1] - 2026-03-21

### Added
- Glossary section in README

### Fixed
- Nori banner rendering

## [0.7.0] - 2026-03-21

### Added
- Nori package manager (`nori` CLI), shipped alongside the compiler
  - Commands: `init`, `build`, `install`, `list`, `info`, `remove`, `publish`, `search`, `status`, `login`, `help`
  - Packages install to `~/.sushi/bento/` with executable symlinks in `~/.sushi/bin/`
  - `.nori` archive format for distributable library packages
  - Compiler auto-discovers installed libraries without `SUSHI_LIB_PATH`
- Project-level dependency environments
  - Global versioned store (`~/.sushi/store/`) with per-project `.sushi_bento/` symlinks
  - Compiler resolves project-local dependencies before global packages
- Omakase package repository integration (omakase.lubica.net)
  - `nori login <api-key>` with credentials stored in `~/.sushi/credentials.toml`
  - `nori publish` uploads packages; `nori search` browses the registry; `nori status` reports login and published packages
  - Omakase API contract specification: authentication, users, groups, ownership, stats, and package storage layout

### Changed
- CI split into separate test and badges jobs

### Documentation
- New documentation: `docs/package-manager.md` for the Nori package manager

## [0.6.1] - 2026-02-22

### Added
- End-to-end release tests that validate wheels before publishing
  - Installs wheel into clean venv, compiles and runs 5 sushi programs
  - Tests basic compilation, stdlib linking, generics, HashMap, multi-file builds
  - Runs on both Linux and macOS in CI

### Changed
- Release workflow restructured: wheels are tested on both platforms before publishing to GitHub Releases

## [0.6.0] - 2026-02-22

### Added
- Incremental compilation with per-unit object file caching
  - Each .sushi unit compiles to its own .o file, cached in `__sushi_cache__/`
  - Cache invalidation via content-based SHA-256 semantic fingerprints
  - Stdlib and library imports also cached as separate .o files
  - Monomorphized generics use `linkonce_odr` linkage for linker deduplication
- New CLI flags: `--no-incremental`, `--clean-cache`, `--cache-dir`
- HashMap `.entries()` method returning `Iterator<Entry<K, V>>` for key-value pair iteration
- `Entry<K, V>` struct with `.key` and `.value` fields
- Error diagnostic infrastructure with note/help sub-diagnostics
  - Polished rendering with T-junction markers, continuous box drawing, colored notes
- `--platform` flag for stdlib build script

### Changed
- Multi-unit compilation now uses two-path architecture: monolithic (single-file) and incremental (multi-unit)
- Semantic analysis remains whole-program; only LLVM codegen is cached per-unit

### Fixed
- Struct type propagation in `Result.realise()` method
- Missing Linux stdlib .bc files
- CI workflow: always run tests on push, skip only for docs-only PRs
- Reliable code change detection using dorny/paths-filter

### Documentation
- Stdlib build and library format documentation
- Updated compiler reference with incremental compilation section
- Updated architecture docs with incremental compilation internals

## [0.5.0] - 2025-12-20

### Changed
- Restructured package into single `sushi_lang` directory for cleaner pip installation
- Updated all internal imports to use new package structure
- Release workflow now extracts changelog for GitHub release notes automatically
- Test workflow installs dev dependencies (tqdm) via `--extra dev`

### Added
- Package entry points (`__init__.py`, `__main__.py`) for proper Python module support
- PACKAGE.md with packaging and release documentation

## [0.4.2] - 2025-12-17

### Added
- Constant folding for arithmetic and bitwise operations
- Content-based string constant deduplication
- AST type annotations for TryExpr error propagation
- LibraryRegistry to centralize library metadata parsing
- AST visitor base class with complete node coverage
- Semantic analysis pipeline with timing instrumentation
- Progress bar for test runner (tqdm)

### Changed
- Enforce type propagation single entry point via private functions
- Implement type-level COW for monomorphization transformer
- Increase default test timeout from 5s to 10s
- Extend enum_utils with variant data packing and unpacking utilities
- Extract shared type resolution helpers for TypeMapper and TypeSizing
- Extract symbol merging into dedicated SymbolTableMerger class
- Refactor scope manager to use flat cache as primary storage
- Consolidate Result type handling into ResultBuilder class
- Consolidate type resolution functions into TypeResolver class
- Use --frozen flag when invoking sushi compiler

### Fixed
- Reference parameter type resolution and array indexing
- HashMap and generic types passed by reference to functions

### Examples
- Added rudimentary Markov chain example

## [0.4.1] - 2025-12-07

### Changed
- Refactored library_format.py to eliminate DRY violation
- Reorganized tests into appropriate subdirectories
- Test cleanup, added test lib build to run_tests.py

## [0.4.0] - 2025-12-07

### Added
- Unified binary library format (`.slib`)
  - Single file combines LLVM bitcode and MessagePack-encoded metadata
  - Magic bytes: sushi emoji surrounding "SUSHILIB"
  - Version field and reserved space for future extensions
- `--lib-info` CLI command for library introspection
  - Displays library name, platform, compiler version, compile timestamp
  - Lists public functions with full signatures
  - Shows structs, enums, constants, and dependencies
  - Reports bitcode size
- New error codes for library format validation
  - CE3508: Invalid magic bytes
  - CE3509: Unsupported format version
  - CE3510: Metadata section truncated
  - CE3511: Bitcode section truncated
  - CE3512: Invalid metadata (MessagePack decode error)
  - CE3513: File too large

### Changed
- Library output now uses `.slib` extension instead of `.bc`
- Removed separate `.sushilib` JSON manifest files
- Updated CE3500 error message for `.slib` extension requirement

### Dependencies
- Added `msgpack>=1.0` for binary metadata serialization

## [0.3.0] - 2025-12-06

### Added
- Library system for creating and using precompiled libraries
  - `--lib` flag compiles source to reusable bitcode (`.bc`) with manifest (`.sushilib`)
  - `use <lib/name>` syntax imports precompiled libraries
  - `SUSHI_LIB_PATH` environment variable for library search paths
  - Two-phase linking with priority-based symbol resolution (Main > Library > Stdlib > Runtime)
  - Dead code elimination removes unused library functions
  - Platform mismatch warnings (CW3505)
- Library error codes (CE35xx)
  - CE3500: Library output path must have .bc extension
  - CE3502: Library not found in search paths
  - CE3503: Invalid library manifest
  - CE3507: Failed to link library
- Library type registration from manifests
  - Structs, enums, and functions from libraries are registered in semantic analysis
  - Local definitions take precedence over library definitions
- Library integration tests in `tests/libs/`
  - Runtime symbol deduplication
  - Circular function calls
  - Symbol priority/override
  - Dead code elimination
- GenericTypeProvider interface for plugin-style generic types
  - HashMap now conditionally loaded via `use <collections/hashmap>`
- Math module enhancements (`use <math>`)
  - Trigonometric: `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`
  - Hyperbolic: `sinh`, `cosh`, `tanh`
  - Logarithmic: `log`, `log10`, `log2`
  - Exponential: `exp`, `pow`

### Changed
- Removed `--link` flag (breaking change)
  - Libraries are now imported via `use <lib/...>` statements in source code
  - This simplifies the compilation model to a single mechanism

### Documentation
- New documentation: `docs/libraries.md` - Complete library system guide
- Updated `docs/compiler-reference.md` with library options
- Updated `docs/examples/26-libraries.sushi` library usage example
- Updated `docs/stdlib/math.md` with new math functions

## [0.2.0] - 2025-11-27

### Added
- Dual-mode borrow syntax replacing single `&` operator
  - `peek T`: Read-only borrow (multiple allowed simultaneously)
  - `poke T`: Read-write borrow (exclusive access)
- Type coercion: `poke T` can be passed where `peek T` is expected
- New error codes for borrow checking:
  - CE2407: Cannot have peek and poke borrows simultaneously
  - CE2408: Cannot modify through peek reference (read-only)

### Changed
- Reference syntax now requires explicit borrow mode (peek or poke)
  - Old: `fn process(&i32 x) ~`
  - New: `fn process(poke i32 x) ~` or `fn process(peek i32 x) ~`
- Borrow checker updated for dual-mode semantics
- All tests migrated to new peek/poke syntax (29 files)

### Breaking Changes
- Plain `&T` syntax removed (no backward compatibility)
- All existing code using `&T` must be updated to `peek T` or `poke T`

## [0.1.0] - 2025-11-27

### Added
- Result<T, E> error type system implementation
  - Custom error types with | syntax: fn foo() T | ErrorType
  - Explicit Result<T, E> syntax for nested Results
  - Six built-in error enums: StdError, MathError, FileError, IoError, ProcessError, EnvError
  - Error type validation: CE2085 prevents mixing explicit Result with | syntax
- sys/process stdlib module for process control
  - exit(code) - Terminate process with exit code
  - getpid() - Get current process ID
  - sleep(seconds) - Sleep for N seconds (POSIX-compliant)
- Hash functions for Result<T, E> types
  - Enables Result types as HashMap keys
  - FNV-1a combining hash for Ok/Err variants
- Equality operations for Result<T, E> types
  - Enables == and != comparisons between Result values
- Warning CW2511 for ?? operator usage in main()
  - Encourages explicit error handling in entry point
  - Prevents propagation from top-level function

### Fixed
- Result<T, E> enum type size calculation for unit error types
- Result type resolution for stdlib file operations in match statements
- Result<T, E>.realise() type inference and integer conversions
- Result<T, E> recursive type propagation and stdlib backend integration
- Result<T, E> type propagation in Let statements
- Result method validation with user-defined generic enums
- Result<T, E> support for generic return types
- Nested Result pattern matching with enhanced type resolution
- Explicit Result<T, E> double-wrapping prevention
- Struct field extraction from Result enums with LLVM padding handling
- Result.Err() error type validation requiring error values
- FuncSig parameter types synchronization when resolving GenericTypeRef
- Result<T, E> boolean conditionals support (if/while statements)

### Changed
- Result.Err() now requires error value argument
  - Old: Result.Err()
  - New: Result.Err(StdError.Error)
- Result type annotation syntax requires explicit error type
  - Old: Result<T>
  - New: Result<T, E>
- Refactored type validation into modular components
  - semantics/passes/types/resolution.py - Type resolution
  - semantics/passes/types/propagation.py - Type propagation
  - semantics/passes/types/result_validation.py - Result pattern validation
- Refactored backend constants into modular architecture
- Refactored stdlib string operations into modular structure
- Refactored generics system (instantiate.py, monomorphize.py, collect.py)
- Complete test suite migration to Result<T, E> syntax

### Documentation
- Updated all 25 documentation examples to Result<T, E> syntax
- Updated language-reference.md with Result<T, E> type system
- Comprehensive error handling documentation in docs/error-handling.md
- sys/process module documentation in docs/stdlib/process.md
- ?? operator usage guidelines and best practices

## [0.0.12] - 2025-11-17

### Added
- Named parameters for struct constructors
  - Order-independent syntax: Point(y: 20, x: 10)
  - All-or-nothing: cannot mix positional and named arguments
  - Zero-cost abstraction resolved at compile-time
  - Error codes: CE2080-CE2083 for validation
- Single-quote string literals ('...') for plain strings without interpolation
  - Double quotes ("...") support {expr} interpolation
  - Single quotes provide literals for use in interpolation arguments
  - Example: {text.pad_left(10, '*')} uses single quotes for arguments
- File utilities in io/files module
  - remove(path) - Delete files
  - rename(old_path, new_path) - Rename/move files
  - mkdir(path, mode) - Create directories with permissions
  - rmdir(path) - Remove empty directories
  - copy(src, dest) - Copy files
- String methods in collections/strings module
  - reverse() - UTF-8 aware character-level reversal
  - repeat(n) - Repeat string n times
  - count(needle) - Count non-overlapping occurrences
  - find_last(needle) - Find last occurrence index
  - join(separator, array) - Join string array with separator
  - pad_left(width, pad_char) - Left-pad to width
  - pad_right(width, pad_char) - Right-pad to width
  - strip_prefix(prefix) - Remove prefix if present
  - strip_suffix(suffix) - Remove suffix if present

### Fixed
- Pattern matching segfault on Result<T> function calls
  - Added Call node handling in _get_scrutinee_type()
- HashMap array key implementation
  - Corrected GEP indexing for fixed and dynamic array equality
  - Fixed arrays now use gep_fixed_array_element() utility
- Directory-based stdlib imports now include submodules
  - use <collections> properly provides collections/strings
- String methods now UTF-8 aware
  - ss(start, length) works with character indices instead of bytes

### Changed
- Migrated to uv-only dependency management with direnv integration
- Refactored version management to use pyproject.toml as single source of truth
- Refactored file utilities to use fat_pointer_to_cstr() helper function
- Reorganized stdlib documentation into modular structure (docs/stdlib/)

### Validation
- Dynamic arrays disallowed as HashMap keys at compile time (error CE2058)
- Dynamic arrays disallowed in enum variants at compile time (error CE2059)
- Fixed arrays remain supported in both contexts

### Documentation
- Comprehensive documentation for named struct constructors
- Single-quote string literal syntax documented across language reference
- File utilities documentation in docs/stdlib/io/files.md
- String methods documentation in reorganized stdlib docs

## [0.0.11] - 2025-11-11

### Added
- Range expressions with .. (exclusive) and ..= (inclusive) operators
  - Zero-cost iteration that compiles to optimized for-loops
  - Automatic direction detection (ascending vs descending)
  - Supports break/continue statements
  - Returns Iterator<i32> for consistency with array iteration
- Random number generator module (<random>)
  - rand() -> u64: Random 64-bit unsigned integer
  - rand_range(i32, i32) -> i32: Random integer in range
  - srand(u64) -> ~: Seed RNG for reproducibility
  - rand_f64() -> f64: Random float in [0.0, 1.0)
  - POSIX-compliant using libc random()/srandom()
- Manual workflow dispatch trigger for CI

### Fixed
- GitHub Actions badges display

## [0.0.10] - 2025-11-11

### Added
- Full Linux platform support with CI testing
- Platform-specific errno access (`__errno_location` on Linux, `__error` on macOS)
- Platform-specific linker flags (`-lm` for math library on Linux)
- Stdio platform abstraction (stdin/stdout/stderr handles)
- Docker-based Linux build testing script

### Fixed
- Generic function enum handling in Match statements
- Perks with nested generic functions
- Buffer overflow in Maybe<T> for struct field method calls
- Method calls on borrowed variables inside functions
- Array access with .get() in structs
- Test suite compatibility with array fixes

### Changed
- Moved stdio platform implementations to `stdlib/src/_platform/{darwin,linux}/stdio.py`
- Updated backend to use platform detection for linker flags and errno functions
- Updated documentation to reflect Linux support status

## [0.0.9] - 2025-11-07

### Added
- Compile-time constant expression evaluation
  - Arithmetic operations: +, -, *, /, %
  - Bitwise operations: &, |, ^, ~, <<, >>
  - Logical operations: and, or, xor, not
  - Comparison operations: ==, !=, <, <=, >, >=
  - Type casts: as operator
  - Constant references with cycle detection
  - Array constants with constant elements
- Hexadecimal numeric literals (0xFF, 0xDEAD_BEEF)
- Binary numeric literals (0b1111, 0b1010_1010)
- Octal numeric literals (0o755, 0o644)
- Comprehensive constant expression test suite (19 tests)
- Test metadata guide (tests/TEST_METADATA_GUIDE.md)
- Error codes CE0108-CE0112 for constant expression validation

### Fixed
- ArrayType attribute error in const_eval.py (element_type -> base_type)
- Test logic bugs in test_constants_logical.sushi and test_constants_complex.sushi

### Changed
- Refactored AST builder into modular architecture (40+ modules)
  - semantics/ast_builder/ with utils/, types/, expressions/, statements/, declarations/
- Reorganized test suite into logical directory structure
  - tests/basic/, tests/constants/, tests/control_flow/, tests/error_handling/
  - tests/generics/, tests/io/, tests/literals/, tests/memory/, tests/operators/
  - tests/stdlib/, tests/strings/, tests/types/, tests/array/, tests/list/, tests/perks/
- Updated docs/language-reference.md with constant expressions section
- Updated docs/compiler-reference.md with constant expression error codes
- Bumped version to 0.0.9

### Documentation
- Complete constant expression syntax and examples
- All 5 constant expression error codes documented
- Test metadata format and requirements

## [0.0.8] - 2025-11-05

### Added
- Perks (traits/interfaces) system with static dispatch
  - Phase 1: Grammar, AST, and parsing support
  - Phase 2: Type system integration (PerkTable, PerkImplementationTable)
  - Phase 3: Implementation validation and checking
  - Phase 4: Constraint validation for generic structs, enums, and functions
  - Phase 5: Code generation with bare return types
- Generic functions with automatic type inference
- Generic functions with perk constraints (T: PerkName)
- Multiple perk constraints support (T: Perk1 + Perk2)
- Synthetic perk implementations for primitive types
- Comprehensive perks test suite (38 tests)
- Comprehensive perks documentation in docs/perks.md
- Example 23: Basic perks usage (docs/examples/23-perks-basic.sushi)
- Example 24: Generic constraints with perks (docs/examples/24-perks-constraints.sushi)
- Complete examples catalog in docs/examples/README.md
- Standard library documentation
  - docs/standard-library.md
  - docs/stdlib/env.md (environment variables)
  - docs/stdlib/math.md (mathematical functions)
  - docs/stdlib/platform.md (platform-specific APIs)
- Enhanced internals documentation
  - docs/internals/architecture.md
  - docs/internals/backend.md
- GitHub Actions workflow for automated testing
- Test badges in README.md showing test status
- Linux stdlib support in test builds

### Fixed
- f64 arithmetic and comparison operations
- Generic extension methods resolution during type validation
- Mixed-type numeric operations and validation
- Struct/enum extension method lookup
- Perk method argument type validation
- Result handling in perk tests
- BoundedTypeParam compatibility with generics system

### Changed
- Refactored name mangling to use shared utility functions
- Updated README.md with perks section and example
- Updated README.md with improved feature descriptions
- Updated docs/README.md to include perks in language reference
- Improved error messages for perk constraint violations

### Removed
- Various obsolete markdown documentation files

## [0.0.7] - 2025-11-03

First public release.
