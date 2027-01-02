# Borrowing

**Status: DECIDED and SHIPPED** (2026-08-15 and 2026-08-16). The reference subsystem is part
of the ownership model. Every mechanism in this document is enforced and has tests.

> **The parameter-mode rule is in `docs/design/borrow-model.md`** (ruled
> 2026-08-16). That document owns the mode rule: an unmarked parameter is a borrow for every
> kind of callee, `nom` takes ownership, and a mode is marked at both ends or neither. Where
> sections 1 to 5 here state a mode rule, `borrow-model.md` wins. This document owns the
> borrow MECHANISMS: where a reference type may appear, the ways a borrow is created, and the
> gate behind each rule. The sixth mechanism (a method parameter) applies to *a parameter* in
> any callable.

`docs/design/ownership-conventions.md` is the normative spec for ownership. This document
describes the borrow half only, and does not repeat it.

## 1. The two words

| spelling | meaning | how many at a time |
|---|---|---|
| `peek T` | read-only borrow | many |
| `poke T` | read-write borrow | one, and no `peek` with it |

A borrow names storage that something else owns. The owner keeps the value and frees it.
Four rules follow from that one sentence, and everything below is one of them:

1. **You cannot write through a read-only borrow.** The write lands on a private copy, or
   on storage the owner no longer holds.
2. **You cannot give a borrow to a position that takes ownership.** The value would get a
   second owner, and both would free it. The escape is `.clone()`.
3. **The owner is frozen while a borrow of it lives.** A mutation, a free, a rebind or a
   move of the owner would leave the borrow pointing at storage the owner no longer holds.
   This is Rust's E0502.
4. **A borrow cannot leave the function that makes it.** Sushi has no lifetimes, so nothing
   can relate a borrow to its owner in the caller.

## 2. Where a reference type may appear

The grammar's `?type` rule is recursive and universal, so `peek T` / `poke T` parses in
every type position. Semantics defines **three**:

- a function **parameter** — `fn f(peek T x)`;
- a **parameter inside a function type** — `fn(peek i32) -> i32`, and the lambda
  `|peek i32 x|` that satisfies it;
- a **`let` binding** — `let poke T x = <place>` / `let peek T x = <place>`: a block-scoped borrow binding, mechanism 3b below.

Every other position is a registered rejection at the declaration: [CE2415](../error-catalog.md#ce2415)
(struct field), [CE2416](../error-catalog.md#ce2416) (enum payload), [CE2417](../error-catalog.md#ce2417) (return type), [CE2418](../error-catalog.md#ce2418) (nested reference),
[CE2419](../error-catalog.md#ce2419) (generic type argument), [CE2420](../error-catalog.md#ce2420) (extension or perk-impl target), [CE5003](../error-catalog.md#ce5003) (FFI
signature), [CE0114](../error-catalog.md#ce0114) (variadic element). One walk — `contains_reference` in
`semantics/type_predicates.py` — backs the five CE24xx codes. Its carve-out for
`FunctionType.param_types` is load-bearing: it keeps the second supported position legal
wherever a function type appears. The position table and the reason for each rejection are
in `ownership-conventions.md` §8.5.

## 3. The mechanisms

One surface vocabulary, seven mechanisms (and 3b, a variant of 3). Each has its own extent and its own diagnostics.

| # | mechanism | spelling | extent | write through it | consume it |
|---|---|---|---|---|---|
| 1 | call-site borrow | `f(peek x)`, `f(poke y)` | one statement | the callee's mode decides | the argument is not consumed |
| 2 | reference parameter | `fn f(poke T x)` | the function body | `peek`: **[CE2408](../error-catalog.md#ce2408)**; `poke`: in place | **[CE2411](../error-catalog.md#ce2411)** |
| 3 | `let` binding of a read | `let T v = c.get(0).or_err(nom e)??` | the enclosing block | not gated (§8) | **[CE2411](../error-catalog.md#ce2411)** |
| 4 | pattern value binding | `E.V(p)`, `foreach(n in ...)` | the arm or the loop body | **[CE2414](../error-catalog.md#ce2414)** | **[CE2411](../error-catalog.md#ce2411)** |
| 5 | pattern reference binding | `foreach(poke r in xs.iter())`, `Own(poke x)`, `E.V(poke p)` | the arm or the loop body | `poke`: in place; `peek`: **[CE2408](../error-catalog.md#ce2408)** | **[CE2411](../error-catalog.md#ce2411)** |
| 6 | method parameter, `self` included | `extend T m(H h)` | the method body | **[CE2421](../error-catalog.md#ce2421)** (receiver), **[CE2422](../error-catalog.md#ce2422)** (by value) | **[CE2411](../error-catalog.md#ce2411)** |
| 7 | pattern TAKING binding | `E.V(nom p)` | the arm | in place -- the arm owns it | yes: it is the owner |

Row 7 is the only one that is not a borrow at all. It is listed here because
it shares the surface vocabulary and because it is what row 4's diagnostic offers as a way
out.

**1 — the call-site borrow** is tracked by counters that are cleared at the end of every
statement. Therefore the exclusivity rules have jurisdiction inside one statement only: a
second `poke` is [CE2403](../error-catalog.md#ce2403), and a mixed pair is [CE2407](../error-catalog.md#ce2407). A `poke` of a `poke` parameter —
forwarding it whole (`inner(poke cur)`) or by field (`set_port(poke cfg.port)`) — is
legal and silent: the borrow ends with the statement, and the callee can neither store
the reference nor write outside its declared mode. A move and a borrow of one owner in one statement is
[CE2401](../error-catalog.md#ce2401), in either argument order. Two statements are two borrows, and are unaffected.
The borrow of a read-only receiver (a plain `self` or a `peek self`) is shorter: the call takes
it after its arguments, only a marked argument of the same call conflicts with it
(`HeldBorrow.call`), and it ends when the call returns (`end_receiver_borrow`,
`passes/borrow/borrows.py`). An argument that is a view of a receiver (`f(s.sleft(2))`,
`f(peek s.sleft(9)[1..])`) or a lent iterator (`f(xs.iter().take(2))`) borrows each place that it
reads for the statement (`_viewed_places`). Any other read of such a view is
checked by the check of a view on SLIR (`slir/borrowck/`).

**2 — the reference parameter** is the position the subsystem is built for. It carries its
full `ReferenceType` in the borrow state, which is what makes the write gate answerable
(§5). A borrow is created at a USE site, so a reference parameter is forwarded as
`f(peek v)`, never as bare `f(v)`.

**3 — the `let` binding of a read** inherits BORROWED provenance: a field read
(`h.inner`), an index (`rows[i]`) and a container get-out (`c.get(0)`, under `.or_err(nom e)??` too, and `own.get()`) all
borrow. A change of the owner before a later read of the binding is
**[CE2412](../error-catalog.md#ce2412)**; a binding whose last read is before the change is
legal (the check of a view on SLIR, §5).

The binding of a struct (or an enum, or a fixed array of structs) is a shallow copy of its place:
its plain inline parts are values of its own, and a later write of such a part of the place is not
seen through it. So a write of a plain inline part (a field, an element of an inline array field,
the whole inline array) while the binding is read later is
**[CE2412](../error-catalog.md#ce2412)** too, as a write of an owning part is (#1714). This is the
rule for now: a binding that is an address of the place is not ruled. A write of a plain part is
legal, and the view reads the new value, only when the view reads the part through a descriptor: a
slice, a dynamic array, or a dynamic array in the struct. The same is true for the item of a
`foreach`, a binder of a pattern and the answer of a `peek` call. A `let peek T x` is a pointer
(3b), and it reads the new value.

The struct that a `peek` call answers is such a copy with no name too, and also when the struct
owns nothing (#1722). So a view of a plain inline part of the answer reads the copy, and a write of
that part of the source, while the view is read later, is CE2412: with
`fn inner(peek G g) peek In` and `let i32[] w = inner(peek g).c[1..]`, the write `g.i.c[1] := 8`
before the last read of `w` is an error. The same is true for a method on the part
(`inner(peek g).c.tail(1)`), a `foreach` over it, and a part two levels deep. The signature does not
say which part of the source the call answers, so a write of another `In` of `g` is an error too. A
part behind a descriptor (a `T[]` field) and the answer of a `peek T[N]` function are the real
storage: a write of a plain element there is legal, and the view reads the new value. A `let In v`
of a plain struct owns its copy, so it is no view.

**3b — the reference-typed `let`** binds a POINTER into a place the owner keeps:
`let poke T x = <place>` writes through, `let peek T x = <place>` reads through. The place
is a name, a member or index chain off one, an `Own@(T).get()` (the payload's cell), or a
`HashMap@(K, V).get_or_insert(k, v)` (the value slot). That call changes the map first, so it
passes the write gate of the map for a `let peek` too, and each earlier view of the map is dead
after it;
a temporary is **[CE2404](../error-catalog.md#ce2404)**, and a `poke` of a constant is **[CE2400](../error-catalog.md#ce2400)** while a `peek` of one
reads its `.rodata`. The state carries the full
`ReferenceType`, so the write gates answer by construction ([CE2408](../error-catalog.md#ce2408) through a `peek`
binding or out of a `peek` owner; [CE2411](../error-catalog.md#ce2411) on a consuming use), the owner is frozen exactly
as in mechanism 3, and the binding is released at block exit. Two rules are its own:
one `poke` binding of an owner at a time (**[CE2403](../error-catalog.md#ce2403)**), and a `peek` beside a live `poke`,
or the reverse, is **[CE2407](../error-catalog.md#ce2407)** — the two codes `acquire_borrow` gives an argument list,
here at the binding instead of the statement. For these two rules a binding holds its owner
to the end of its block, also after its last use; a change of its owner on any path ends it
before that, because a later use of the binding is CE2412. A `poke` argument of a call meets a live
binding only. Two `peek` references share. A reference that reaches its place through the live
reference, also through a view, is derived from it, and is no second reference. A new reference has
one error: a live reference is reported before a binding after its last use, and a reference that
was refused holds no borrow. When the statement of the second reference also changes the live one,
the change (CE2412) is the one error (#1640). A binding is held when a path begins it and no path
ends it. Each statement that touches a place of its loans ends it, also a write that frees nothing,
but not a write through the binding (`_bound`). `check_let_reference` in
`passes/borrow/references.py` states the facts of the binding, and
`_second_reference` in `slir/borrowck/views.py` is the one check.

**4 — the pattern value binding** is compiled as a copy of the payload, so a write through
it could never reach the owner. The copy is SHALLOW: it holds the owner's descriptor and
points at the owner's heap, which is why a rebind of the binding itself (`n := 99`) is
**[CE2414](../error-catalog.md#ce2414)** as well: the store frees what sits in the slot, and what sits in the slot is a
value the scrutinee still owns. The three escapes are the binding's own
modes plus the copy: `poke` to write through to the owner, `nom` to take the payload where
the match owns its scrutinee, `.clone()` for a value of your own — and note that a plain
`let` off the binding borrows again, so the copy has to be asked for. Each binding has a
scope of its own — an arm binding does not replace an outer local of the same name.

**5 — the pattern reference binding** binds a POINTER into the owner's storage, so
`r.n := 5` and `p.push(9)` mutate in place. It registers with its full `ReferenceType`, so
every rule above applies by construction. The match half rests on the enum payload layout
`{i32 tag, [K x i64] data}`, whose naturally aligned payload offsets come from one
authority (`TypeSizing.payload_field_offsets`). Four fences: an iterable whose items have
no address is **[CE2423](../error-catalog.md#ce2423)** (a range, `HashMap.entries()`); a reference binding in a NESTED
match pattern is **[CE2424](../error-catalog.md#ce2424)** (extraction walks through temporary copies there); under a match
that only borrows its scrutinee, the scrutinee must be a PLACE -- a name, or a member or index
chain off one (`match b.s:`, `match xs[1]:`), or `get`, `first` or `last` of a container on such a
place (`match m.get(k):`, a pointer into the slot) -- and a borrowed scrutinee that is not a place
(`match l.get(0).or_err(nom e)??:`) is **[CE2404](../error-catalog.md#ce2404)**; and a `poke` binding out of a `peek` owner is [CE2408](../error-catalog.md#ce2408),
out of a constant [CE2400](../error-catalog.md#ce2400). A place binding follows the reference `let`'s rules (mechanism 3b):
the root of the place is frozen for the arm ([CE2412](../error-catalog.md#ce2412)), one `poke` binding of an owner at a
time ([CE2403](../error-catalog.md#ce2403)), no `peek` beside a `poke` ([CE2407](../error-catalog.md#ce2407)). A scrutinee the match OWNS (a temporary)
is parked in a slot for the whole statement, so a binding into it has storage to aim at.
`borrow-model.md` §10b is the rule.

**7 — the pattern taking binding** is not a borrow: `E.V(nom p)`
moves the payload out and the arm becomes its owner, so drop placement drops the binding at
the end of the arm. What stops the second free
is the SCRUTINEE'S drop flag, cleared at the head of the taking arm, so whether the match
still owns its value at the end is a run-time fact -- exactly the drop-flag mechanism
that a conditional move of an ordinary local uses. Three fences: the match must OWN its scrutinee
(**[CE2432](../error-catalog.md#ce2432)**, and `match nom r:` is how a local is handed over); an arm takes the variant
whole (**[CE2433](../error-catalog.md#ce2433)**); and `Own(nom x)` is refused because the heap cell would leak
(**[CE2434](../error-catalog.md#ce2434)**). `docs/design/borrow-model.md` section 10b is the normative half.

**6 — the method parameter.** Every parameter of an extension or perk method is a borrow,
`self` included, and the caller keeps ownership. There is no `string`
carve-out. The mutable form is an opt-in FIRST parameter:

```sushi
extend Counter bump(poke self) ~:
    self.n := self.n + 1
    return ~
```

The receiver then arrives by pointer, so the write reaches the caller's value. `peek self`
states the read-only default. A perk declares the mode in its signature, and the
implementation must match it (**[CE4004](../error-catalog.md#ce4004)**). A receiver parameter anywhere else is
**[CE2425](../error-catalog.md#ce2425)**. The full ruling is in `ownership-conventions.md` §8.6.

## 4. Coercion

`poke T` coerces to `peek T` at a **call site** — a safe downgrade of a borrow that is
passed once. The coercion is a property of the position, not of the type pair, so it does
NOT apply to a stored function type: `fn(peek T)` and `fn(poke T)` are different types
in both directions ([CE2002](../error-catalog.md#ce2002)). Without that invariance, one indirection defeats the write
gate. The single coercion site is `semantics/passes/types/compatibility.py`;
`tests/references/call_site_marks/test_borrow_coercion_matrix.sushi` and its two rejection companions pin
every position where the coercion does and does not apply.

## 5. One gate for each rule

**A write cannot reach through a read-only receiver.** Six kinds, three write shapes each
(a mutating method under the receiver, a field assignment, a `poke` borrow of it), plus the
indexed assignment, which routes through the same gate:

| kind | code | escape |
|---|---|---|
| `match` / `foreach` value binding | [CE2414](../error-catalog.md#ce2414) | bind it `poke` to write through, or `nom` to take it; otherwise `.clone()`, mutate, store back (`.share()` for a resource) |
| `peek` reference | [CE2408](../error-catalog.md#ce2408) | declare the parameter `poke` |
| method receiver | [CE2421](../error-catalog.md#ce2421) | `poke self` |
| by-value parameter (function or method) | [CE2422](../error-catalog.md#ce2422) | declare the parameter `poke T` |
| `let`-borrow binding | [CE2426](../error-catalog.md#ce2426) | write to the owner; or `.clone()`, mutate, store back |
| unbound chained borrow (`o.get().items`) | [CE2429](../error-catalog.md#ce2429) | `.clone()`, mutate, rebuild the owner (`o := Own.alloc(h)`); or a nested `Own(poke ...)` binding where the `Own` sits in an enum |

A **rebind of the NAME** (`v := ...`) is the gate's other position, and it splits the table. A name with storage of ITS OWN may be rebound — the store lands in that storage and
reaches exactly what it names — so a by-value parameter and a by-value receiver stay
rebindable; `test_rebind_borrow_param.sushi` pins this. A name
that is a VIEW of another value's storage may not, because the store frees a value the
owner still holds: the `match`/`foreach` binding ([CE2414](../error-catalog.md#ce2414)), the `let`-borrow ([CE2426](../error-catalog.md#ce2426)) and
the `peek` reference ([CE2408](../error-catalog.md#ce2408)). The position is one field on the row —
`KindRow.rebind_through` beside `KindRow.write_through` — and a `rebind=True` argument to the gate, rather than
a check beside it.

The first five kinds are rows (`READONLY_RECEIVERS`) that the columns of the kind table
(`KINDS`, `passes/borrow/kinds.py`) name, behind one dispatcher
(`reject_readonly_write`) with six call sites, so a new state-keyed kind is one row and not
a new walk. The codes stay separate because each
carries its own escape, and rows four and five show why that convention earns its keep: a
`match`/`foreach` binding is a SHALLOW copy of the payload, so the escape is a binding mode
(`poke` to write through, `nom` to take), while a `let`-borrow is a view of the owner's
data, so the escape is the reference `let` (`let poke T x = <place>`). Same rule, different first answer.

**The sixth kind keys on SHAPE, not on state** (ruled 2026-08-20). The other five are each a NAMED thing carrying a `BorrowState`; an unbound chained
receiver has no name to hold state on. The rule is structural: **a write receiver must
reach its root — a NAME — through member and index steps only**. Whatever else the walk
stops at — a method call, a `??`, a plain call, an inline constructor — yields a
temporary copy, so the write would land on the copy and be lost.
`chain_call_boundary` (`reads.py`) finds the boundary, deliberately INVERTED — "a Name
is fine" rather than a list of boundary kinds — so a new expression kind is rejected,
never silently writable. The same dispatcher checks it BEFORE the state table, because
the boundary answer is the more precise one whatever the root's mode is. The boundary
span is the second location of the relational diagnostic. Three consequences:

- The READ through the same chain stays legal and leak-clean (the receiver is a
  registered scope temporary).
- A FRESH temporary is rejected too (`make().items.push(9)`): the statement discards the
  value, so the write is dead either way. Swift rejects the same shape. One rule, no
  fresh/borrowed split.
- The `poke`-borrow shape of this kind is [CE2404](../error-catalog.md#ce2404), "expression has no stable address", so
  the kind covers the mutating method, the field assignment and the indexed assignment.

**A borrow cannot be consumed.** The ownership table's `(BORROWED, MOVE)` cell rejects, and
that is the whole implementation: `type_class_of` derefs a reference to its referent, so
all fifteen consuming positions answer the same way with no per-sink work. The code is [CE2411](../error-catalog.md#ce2411)
and the escape is `.clone()`, which is total over types.

**An owner is frozen while a borrow of it lives.** [CE2412](../error-catalog.md#ce2412), reported NLL-style: the check of
a view on SLIR (`slir/borrowck/`) finds a change of an owner while a later read of the borrow
can come. It reports the error at the change, with a note at each read that the change reaches.

## 6. Where reference-ness lives in the compiler

- **Grammar / AST.** Two spellings of one concept: `ReferenceType` in a type position, and
  a `Borrow` expression at a use site.
- **`typecheck`** registers a reference parameter with its full `ReferenceType`, then UNWRAPS it
  at every mention. That gives borrow transparency — it is why `p.len()` works — at the
  price that no inferred type downstream can answer "is this a borrow?".
- **`borrow`** is therefore the only layer that can ask, because it holds the borrow state.
  All three callable kinds — plain function, extension method, perk method — go through one
  entry point (`_check_callable`), so a relational diagnostic renders its second location in
  a method body like anywhere else.
- **The ownership seam** needs no reference arm: the rejection happens in the borrow pass, before
  lowering. A consuming use with no `Ownership` row is
  [CE0157](../error-catalog.md#ce0157), which is fatal on purpose.
- **The backend** reads no reference-ness of its own: a `peek` or `poke` parameter is an `InGuaranteed`
  or an `Inout` convention in SLIR, and its local IS the incoming address (`docs/design/ir.md` 8.3).

## 7. What keeps this total

Each gate turns the next occurrence of its bug class into a red test:

| gate | what it pins |
|---|---|
| `test_borrow_dispatch_is_total.py` | an arm for every SHIR statement and expression class, and a located backstop |
| `test_scope_dispatch_is_total.py` | the same for the scope pass ([CE0130](../error-catalog.md#ce0130)) |
| `test_peek_write_gate_is_total.py` | its case table covers every method in `MUTATING_METHODS` (the table is `METHOD_EFFECTS`, `semantics/method_effects.py`; it compiles nothing) |
| `test_readonly_receiver_matrix.py` | every kind of the read-only table has its code |
| `test_borrow_flag_lifecycle.py` | every `BorrowState` flag x flow event |
| `test_borrow_kind_table_is_total.py` | one row of columns for each kind of a binding, read only through `row_of`; one row of `BEHIND` for each `IteratorBorrows` |
| `test_borrow_loans_of_is_total.py` | one arm of `loans_of` for each SHIR expression class; each start of a view gives its answer to `record_loans` |
| `test_borrow_pass_checks_no_order.py` | the borrow pass states facts only: no change on a path, no region row; the three facts of an order that it keeps, with the functions that use each; the verifier repeats no rule of the check on SLIR |
| `test_slir_borrowck_*.py` | the check of a view and the check of a move on SLIR, over hand-built functions |
| `test_borrow_matrix_covers_the_language.py` | each form that the check reads has a cell in `tests/borrow/matrix/` |
| `test_borrow_matrix_table_matches_the_files.py` | the table of the matrix and its fixtures agree: the files, the header, the codes, the location of each CE2412, the fields of a cell, one file for each program |
| `test_ownership_table.py` | the 3x2 table, reference rows included |
| `test_consuming_use_coverage.py` | nothing bypasses the backend seam |
| `test_enum_payload_layout.py` | the payload offsets mechanism 5 depends on |
| `tests/references/` | the behaviour corpus (the fixtures run the real compiler) |

## 8. Two questions about a `let`-borrow, not one

Mechanism 3 — a `let` binding of a read — is the kind that shows the two rules are
complementary rather than alternatives:

- **May I change the OWNER while the binding lives?** [CE2412](../error-catalog.md#ce2412), answered NLL-style.
- **May I write THROUGH the binding?** [CE2426](../error-catalog.md#ce2426), the §5 gate's fifth row.

The row keys on the kind of the binding (`BindingKind.LET_VIEW`), not on `borrows_from is not None`. An owner with no
`BorrowState` — a temporary, as in `let List@(i32) v = make()??.items` — records no owner name, and
a `borrows_from` test would hand that case to [CE2414](../error-catalog.md#ce2414), which tells the author
their `let` is a match binding. The temporary's buffer is just as real.

The sixth kind ([CE2429](../error-catalog.md#ce2429)) has only ONE of the two questions. A write THROUGH the chain is
the §5 gate's answer; there is no owner-side question, because the chain names no binding
the owner could invalidate — the temporary copy is freed at scope exit like any other
unbound owning temporary.

## 9. Not designed

Each of these is a rejection, and each is lifted separately when its feature is
designed:

- **Lifetimes.** Nothing relates a borrow to the value it names, which is why a borrow
  cannot be returned ([CE2417](../error-catalog.md#ce2417)) or stored in data ([CE2415](../error-catalog.md#ce2415), [CE2416](../error-catalog.md#ce2416), [CE2419](../error-catalog.md#ce2419)).
- **A reference binding in a nested match pattern** ([CE2424](../error-catalog.md#ce2424)). A TAKING binding is legal
  there: nothing points into the scrutinee, so the temporary-copy hazard does not apply.
- **A `nom` binding inside `Own(...)`** ([CE2434](../error-catalog.md#ce2434)), and a per-slot take of one payload out of
  a variant ([CE2433](../error-catalog.md#ce2433)).
- **A scrutinee-side spelling** for a mutable binding (Rust's `match &mut x`). Sushi marks
  the binding instead.
