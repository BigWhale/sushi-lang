# The Borrow Model: Four Parameter Modes

**Status: DECIDED.** Ruled 2026-08-16.

This document is the normative spec for how a value crosses a call boundary. Where
`docs/design/borrowing.md` sections 1 to 5 or `docs/design/ownership-conventions.md`
section 8.6 state a mode rule, this document wins.

`docs/design/ownership-conventions.md` stays normative for everything else about ownership:
the two type classes, the three provenances, the 3x2 table, and the fifteen consuming
positions. This document owns one of those positions, the call argument: the callee's
declaration decides whether it consumes.

## 1. The rule

**A parameter mode is a property of the declaration. It is not a property of the callee's
implementation.**

The compiler does not read the convention off the callee's body. A convention read off the
body gives different answers for different callee kinds: a stdlib function written in Sushi
and one in generated IR would treat the same call differently, and the borrow checker and
the backend could disagree about whether an argument moved.

One declared mode per parameter removes the question. Every callee kind reads its modes
from the same place.

## 2. The four modes

```sushi
fn f(string name) ~:          # borrow            -- caller frees; name stays usable
fn f(nom string name) ~:      # consume           -- callee frees; CE2405 after
fn f(peek string name) ~:     # borrow by pointer -- read only; caller frees
fn f(poke string name) ~:     # borrow by pointer -- read/write; caller frees
```

A RECEIVER takes the same four, written without a type: `self`, `nom self`, `peek self`
and `poke self`. Its mode is declared and never written at the call site.

The default mode has no name of its own. It is *a borrow*. When you explain it, say that it
does not pass the value.

| | `string x` | `nom string x` | `peek string x` | `poke string x` |
|---|---|---|---|---|
| what crosses | 16-byte descriptor | 16-byte descriptor | pointer | pointer |
| who frees | caller | **callee** | caller | caller |
| callee may read | yes | yes | yes | yes |
| callee may write through it | no — [CE2422](../error-catalog.md#ce2422) | yes (its own copy) | no — [CE2408](../error-catalog.md#ce2408) | **yes, caller sees it** |
| callee may keep it | no — [CE2411](../error-catalog.md#ce2411) | **yes** | no — [CE2411](../error-catalog.md#ce2411) | no — [CE2411](../error-catalog.md#ce2411) |
| caller may use it after | yes | no — [CE2405](../error-catalog.md#ce2405) | yes | yes |
| how many at once | many | one | many | one, exclusive |

`peek` and `poke` have the meaning that `docs/design/borrowing.md` gives them. A borrow
mode has no `&`: a borrow mode is not an address-of operator, and `&` is bitwise-and.

## 3. Mark a marked mode at both ends

A marked mode is written at the declaration **and** at the call site. The default mode is
unmarked at both ends.

```sushi
f(name)                       # borrow
f(nom name)                   # consume -- you can see it at the call site
f(peek name)                  # borrow by pointer, read only
f(poke name)                  # borrow by pointer, read/write
```

The symmetry gives two things:

- **A consume stays visible at the call site.** Without the marker, `f(s)` would not show
  whether `s` survived the call. A reader would have to open the callee.
- **A stdlib or library call site is unmarked for the default mode.** `chdir(p)` passes
  the default mode.

A mismatch between the two ends is a diagnostic, not a coercion:

- a `nom` marker at a borrow parameter, or a missing `nom` marker at a `nom` parameter, is
  **[CE2427](../error-catalog.md#ce2427)**;
- a missing or wrong `peek` / `poke` marker is **[CE2006](../error-catalog.md#ce2006)** — a reference
  parameter has a `ReferenceType`, so the mismatch is an argument type mismatch.

`poke T` coerces to `peek T` at a call site, and nowhere else (section 7).

## 4. The representation

A by-value `string` parameter lowers to `{i8*, i64, i8}`
and is passed into a fresh alloca. **The 24-byte descriptor is copied. The `data` pointer
aliases the caller's buffer.** Two descriptors, one buffer.

```
caller  s     { data = 0x1000, size = 8, owned = 1 }
                       |
                       +------> heap: "Trillian\0"   <-- ONE buffer
                       |
callee  name  { data = 0x1000, size = 8, owned = 1 }
```

The same shape holds for `T[]`, `List@(T)`, `HashMap@(K, V)`, `Own@(T)` and a closure
value. Only `T[N]` and a large plain struct copy real content, which is where borrow by
pointer earns its keep.

The ABI of a borrow and of a `nom` is therefore identical, bit for bit: a borrowed
`string` keeps the `owned` bit of the caller's value (`docs/design/ir.md` 8.3). Two things
differ, and both are bookkeeping:

1. The callee never drops a borrow. SLIR gives no `Drop` to a `Guaranteed`, an
   `InGuaranteed` or an `Inout` parameter, and an `Owned` (`nom`) parameter drops in the
   callee, because the callee is the one owner (`ir.md` 8.10, rule 5).
2. A borrow does not mark the caller's binding moved. A `nom` does: the borrow pass writes
   the `move` row, and SLIR lowering writes the `Move` operand (`ir.md` 8.10, rule 3).

**This is why the bug class is invisible.** Both descriptors look valid whichever side
frees. The damage appears later, and somewhere else.

## 5. What each callee kind declares

| callee kind | default for an unmarked parameter | may declare `nom` |
|---|---|---|
| user function | borrow | yes |
| extension or perk method | borrow | yes, the receiver too (`nom self`) |
| lambda / closure | borrow | yes |
| stdlib function | borrow | yes, in a Sushi-source module (`compose` in `<collections/iter>`) |
| `.slib` concrete function | borrow | yes; the manifest carries the mode |
| built-in method (`realise`, `get`, `contains`, `expect`, ...) | borrow | only in its family's table (`or_err(nom e)`) |
| struct or enum constructor | **consume** — a field takes ownership | not written |
| container insert (`List.push`, `HashMap.insert`, `Own.alloc`) | **consume** | not written |
| FFI extern | not applicable — **[CE2428](../error-catalog.md#ce2428)** on `nom` | no |

The last three rows are the ones that are not function calls in the surface language, and
each has its own rule:

- **A constructor consumes.** A struct or enum field takes ownership, so
  `Person(name)` moves `name`. The borrow checker sees a constructor and a function call as
  the same `Call` node, so the mode lookup applies to the function call only.
- **A container insert is its own consuming use.** It is not a call argument.
- **A built-in method reads its modes from its family's table (#1173).** Each method family
  (`method_registry.py`) carries a `BuiltinModes` table: a row for a method whose parameter
  declares a mode (the signature rows of `or_err` and `map_err`), the container slots
  (`push`, `insert`, `Own.alloc`), and a borrow for every other parameter. The typecheck
  pass stamps the modes on the call, and `apply_mode` checks each marker by the rule of a
  user method: `m.realise(nom 3)` is **[CE2427](../error-catalog.md#ce2427)**. A container slot takes its argument with
  or without `nom`, as the table row above says.
- **FFI is outside the mode system.** A C callee never receives a Sushi value. The compiler
  marshals the string into a fresh `char*` that the caller owns and frees. `nom` on an
  extern parameter has no meaning, and is **[CE2428](../error-catalog.md#ce2428)**.

## 6. Where the mode lives

`Param.mode` is derived, never stored twice. Hold this invariant:

> The mode is `PEEK` or `POKE` **if and only if** the parameter's type is a `ReferenceType`
> with that mutability.

One derivation function answers it — `param_mode` in `sushi_lang/semantics/param_modes.py`
— and `tests/unit/test_param_mode_invariant.py` pins it. The AST records only the extra
bit that the type cannot carry (`Param.is_nom`); everything else is read off the type.

`FunctionType.param_modes` carries the same tuple, normalized through the same function, so
a function type built without modes and a function type built with all-default modes are
the same type.

**That convenience is also the hazard, so hold a second invariant: every rebuild of a
`FunctionType` carries `param_modes`.** `peek` and `poke` ride on the parameter's own type
and survive any rebuild; `nom` does not, and a rebuild that omits the field silently says
"every parameter borrows" rather than "the modes are unknown". Resolution, three
substitution walks and a manifest read each rebuild a function type, and a rebuild that
drops the modes makes `nom` in a fn-type annotation unusable and can double free. Use `dataclasses.replace` to
rebuild, and `declared_modes(params)` to build from a signature.
`tests/unit/test_fn_type_metadata_survives.py` pins both halves: each transformation
round-trips a type with non-default metadata, and no construction under `semantics/` may
leave `param_modes` unstated.

One resolver answers "what are the modes of this callee?" for every kind in the section 5
table. It is modelled on the closed set of consuming positions: `CalleeKind` is a closed set, and
a member with no row fails a unit test statically. The borrow pass and the backend call the same
resolver, which stops the two halves drifting apart.

One applier applies it. Every call shape reaches `apply_mode` in
`semantics/passes/borrow/calls.py` — a direct call, an indirect call through a fn-typed
local, and an indirect call through a fn-typed struct field. Reading the mode from one place and applying it in several is the same hazard as
deriving it in several.

## 7. Rules that follow

- **A function type carries the mode, and stays invariant.** `fn(nom string) -> i32` and
  `fn(string) -> i32` are different types, in both directions. Without this, one
  indirection defeats the rule, for `peek` and `poke` and for `nom` alike. The `poke` to `peek` coercion is a property of the call-site position,
  not of the type pair, so it does not travel into a stored function type. `types_compatible`
  compares `FunctionType.modes` for this, in one place, rather than asking each parameter.
- **A perk declares the mode, and the implementation must match it.** This is [CE4004](../error-catalog.md#ce4004), which
  is already the rule for `peek self` and `poke self`.
- **You may return, store and capture a `nom` parameter.** The callee owns it. A borrow
  parameter in any of those positions is [CE2411](../error-catalog.md#ce2411), and the escape is `.clone()`.
- **Generic parameters are uniform.** `fn f@(T)(T x)` borrows for every instantiation. A
  pass-through such as `fn identity@(T)(T x) T` needs `nom T x`. There is no per-
  instantiation mode, because the mode is declared and not inferred. The rule is judged
  once, on the template (#1070, `docs/design/checked-generics.md` section 8.1): an opaque
  `T` always moves, so `return x` on a borrowed `T` is [CE2411](../error-catalog.md#ce2411) also when every call
  uses an `i32`. The escapes are `nom T x`, or `@(T: Clone)` and `x.clone()`.
- **A receiver carries a mode too, and `nom self` is one of them.** `peek self` and `poke self` cross by pointer; an unmarked receiver borrows;
  `nom self` CONSUMES, so the method owns what it was called on and the caller's binding
  is spent. `semantics/param_modes.py:receiver_mode` is the one reading of the marker,
  and every consumer -- the typecheck pass, the borrow pass and the backend -- asks it
  rather than comparing the string. A `nom self` receiver is an ordinary owned local
  inside the body: it may be written, it may be handed to `poke`, and it drops at the
  end of the method.
- **A variadic `...T` is a borrow.** The caller owns the array of the call: it makes the
  array from the trailing values, the callee borrows it, and the caller drops it at the end of
  the statement. A bloom `arr...` lends the source array itself: the caller keeps it, and no
  array is made (Go `f(s...)` passes the slice and the caller keeps it; Rust lends a `&[T]`).
  A consuming variadic spelling is deferred and rejected.
- **An interpolation borrows each hole until the join.** The interpolation reads the value
  of each hole when it joins the holes, after every hole ran. Thus a hole that reads a
  place (a local, a `var`, or a field or an element under one, of any type), and a later
  hole of the same interpolation that changes that place, is
  [CE2412](../error-catalog.md#ce2412); a later hole that moves it is
  [CE2401](../error-catalog.md#ce2401). Each has a note at the early hole (#1408). A hole
  that only reads the place is legal. The escape is to put the change on its own line, or
  to keep the old value in a `let` first. This is the rule of a view in a hole (#1404), and
  Rust gives the same answer: `format!` borrows each argument at once (E0502, E0505).
- **A call borrows each operand that it reads in place until it runs.** A call runs its
  receiver and its arguments from left to right, and then reads each operand that it does
  not copy where it is: a `Guaranteed` operand that owns, and the receiver of a built-in
  method that is no contract call (`slir/lower_calls.receiver`). A later operand that
  changes that place is CE2412, and one that moves it is CE2401, with a note at the early
  operand (#1408). This retires the old rule of the concat peephole, where
  `s := s.concat(swap_in(poke s))` appended to the new value of `s`, and the rule of the
  search methods of an array and a `List`, which read the change of a later argument. A
  `Guaranteed` operand of a plain type is copied at its position
  (`slir/lower_aggregate.settled`), so `add(x, bump(poke x))` stays legal and reads the old
  `x`: Rust gives the same answers (E0502, and a `Copy` argument is copied). The array of
  an index or a slice, and an owning value of a repeat `[v; n]`, are read after the index,
  the bounds or the count, and follow the same rule. So do the left operand of an
  operator and each part of a tuple literal that a `match` reads, when it owns or views what
  owns (`h.s == change(poke h)`). Two readers
  read a plain value in place too, when a call with a `peek` return gives it: the index or the
  slice of a plain base, and a built-in method of a plain receiver (`settled` and
  `held_receiver`, `slir/lower_aggregate.py`). So
  `xs.same()[0].q[change(poke xs)]` is CE2412. A `match` copies a plain part at its position
  (#1617), so `match (xs.same()[0].q, change(poke xs))` is legal. The one check
  of each case is the check of a view on SLIR (`slir/borrowck/`).
- **The borrow of a read-only receiver ends when the call returns.** A call of a method with a
  plain `self` or a `peek self` borrows its receiver while the method runs, as a built-in method
  does. So only a `poke` or a `nom` argument of the SAME call conflicts with it:
  `s.add(poke s)` is CE2407 and `s.add(nom s)` is CE2401. Another part of the statement is
  free: `W(n: s.upper().len(), s: s)`, `p.set(p.a.to_i64().realise(0))` with `poke self`, and
  `"{s.upper()} {change(poke s)}"` are legal. When the answer is a view of the receiver (a
  `peek` return, section 10h), the view is a temporary view, and the position that consumes it
  decides. A method that reads it ends it (`s.sleft(2).len()`). An argument, plain or `peek`,
  borrows the receiver for the statement, as any other argument does: `both(s.sleft(2), poke s)`
  and `both(peek s.sleft(9)[1..], poke s)` are CE2407, and a `nom s` there is CE2401. A lent
  iterator in a plain argument borrows each place that it walks for the statement too, and in
  a receiver until the call returns: `walk(xs.iter().take(2), nom xs)` and
  `xs.iter().spend_beside(nom xs)` are CE2401. `_viewed_places` (`passes/borrow/borrows.py`)
  gives the places of both, each at its field, so `walk(p.left.iter(), poke p.right)` is legal.
  A `let` that holds a lent iterator is a binding, and a change of its owner ends it.

  A hole, a base, an operand or a receiver that a later part changes is CE2412
  (`"{s.sleft(2)} {change(poke s)}"`). The order of evaluation decides:
  `"{change(poke s)} {s.sleft(2)}"` is legal and reads the new text. The rule is the same for a
  method of a program, of a perk and of the stdlib. A written `peek`, a plain argument and a
  `poke self` receiver keep their borrow for the statement, so `W(n: count(s), s: s)` is
  CE2401. A written `poke` argument ends when its call returns, unless the answer holds a loan
  of that place (#1443): `two(rebind(poke names), names[0])` is legal when `rebind` answers an
  `i32`. So a read in a later call beside a `poke` receiver whose call returned is legal too.
  Rust gives the same answer for the receiver: a borrow ends at its last use.
- **A `poke` reference that begins is a change of its place.** For each other live view of the
  place, the begin of a `poke` reference (a `let poke`, a `poke` binder) is a change, as a write
  is: a use of that view after it is CE2412. Beside a live reference of the same storage, a
  second `poke` reference is CE2403, and a `peek` and a `poke` one are CE2407. A reference
  binding is block-scoped for this rule (`borrowing.md` 3b): a new reference binding meets it
  to the end of its scope, also after its last use, until a change of its owner on any path
  ends it. A
  reference of a call meets the live references only. The one check is the check of a view on
  SLIR (`slir/borrowck/views.py`).
- **A view reads each binding and each reference that its sources name.** The answer of a call
  with a `peek` return reads the storage of its sources (section 10h), so with
  `let peek string v = s`, the operand `v.sleft(9)` is a use of `v`, as the operand `v` is.
  `both(v.sleft(9), poke s)` is CE2412, as `both(v, poke s)` is. The check finds the root of
  each source, and of each source of a source (the `Loan` rows, through each view): for a
  `let` view, a `peek` or a `poke` reference and a binder, in an argument, a hole, a base, a
  repeat value, an operand and a part of a tuple literal. A lent iterator (section 10g) reads
  what its producer, its clone or its adapters read (`iterator_inputs`), also as the receiver
  that a lazy adapter takes: `xs.iter().take(change(poke xs))` is CE2412. So does the call of a
  function value that is read out of such an answer (`v.same().run(change(poke p))`).
- **One change of an owner is one error in a statement (#1443, #1640).** A change that
  reaches more than one operand gives one diagnostic at the change, with a note at each
  operand that it reaches. The operands can be of different kinds: a place, a view, a binding,
  an operand that the call takes, and a hole of an interpolation. Each note has the text of its
  own kind. The first operand in the source order gives the code, the message and the help, as
  it does when it is the only one: for a move, a place is CE2401, and a view (a temporary
  view, section 10h, or a binding) is CE2412. A use of the moved owner in a later part of the
  same expression, in the call or outside it, gives no second error (no CE2405 after the
  CE2401 or the CE2412). Rust gives two errors there (E0505 and E0382); Sushi gives one,
  because the second follows from the first. The check of a view groups the faults of one
  change (`slir/borrowck/report.py`), so the order of the parts does not matter. Each other change, each other
  owner and each use in a later statement keeps its own error. A call whose body changes two
  `var`s makes two changes, so it gives an error for each `var` that an operand reads; an
  operand that borrows the two has one error. When a later part changes the place of an operand that
  the call reads in place, the `poke` of that part ended before the call runs, so the
  error is CE2412 by the rule above, not CE2407: this includes a `peek self` receiver
  (`x.plus(bump(poke x))`) and a plain receiver or a `Guaranteed` argument that owns. A
  `peek` or a `poke` argument of the call itself is held while the call runs, and stays
  CE2407 (`xs.g(poke xs)`). An `Owned` operand that owns, a `nom` argument or an operand
  of a variadic tail `...T`, moves into the callee when the call runs, so a later part
  that moves the same local is CE2401 with a note at the operand
  (`show(s, take(nom s))`). A later part that takes `poke` of it changes the value before the
  move, so it is CE2401 at the operand too (`show(s, change(poke s))`); a `poke` that the
  source writes before the operand is legal. A part of a tuple literal or of an array literal
  moves when the literal is built, so a later `poke` of it is CE2401 at the part
  (`(s, change(poke s))`, `from([s, change(poke s)])`). A built-in method that writes its
  receiver is the same change of the place (`take(nom xs, xs.pop())`, `(xs, xs.pop())`). An operand of a variadic tail of a plain type is copied at its
  position, as a `Guaranteed` operand is (`total(x, bump(poke x))` reads the old `x`).
- **A call holds its written receiver until it runs.** SLIR gives an `Inout` receiver (of
  a built-in method, or a `poke self` of an extension method) as a place, which it
  calculates at the position of the receiver, before the arguments run: the bounds check
  of an element is there (`slir/lower_calls.receiver`). Thus the receiver keeps its owner
  until the call ends. A later argument that moves that owner is CE2401
  (`rows[0].push(give(nom rows))`, `xs.push(take(nom xs))`). A later argument that changes
  that owner is CE2412 when the receiver is an element or a field
  (`rows[0].push(wipe(poke rows))`, `b.items.push(reset(poke b))`), because the address of
  the receiver goes with the owner (#1406). A bare local or `var` receiver keeps its
  address, so `xs.push(wipe(poke xs))` stays legal and pushes onto the changed `xs`. Each
  has a note at the receiver. Rust refuses all of these (E0499, E0505). The check is
  the check of a view on SLIR: the receiver is in a region from its position on
  (`held_receiver`, `slir/lower_aggregate.py`).

## 8. `.clone()`

`.clone()` makes a fresh, independent value. It does not transfer by itself. **The mode of
the parameter decides who frees the result.**

- `f(nom s.clone())` gives the callee an independent copy. The callee may do what it wants
  with it. This is the case that matters.
- `f(s.clone())` at a borrow parameter leaves the caller with the temporary. The scope-temp
  machinery frees it.

Both shapes work with no new code, because a `.clone()` result is FRESH, and FRESH adopts
at every type class.

## 9. Diagnostics

The mode codes:

| code | what |
|---|---|
| **[CE2427](../error-catalog.md#ce2427)** | the argument's mode marker does not match the parameter's declared mode |
| **[CE2428](../error-catalog.md#ce2428)** | `nom` in a position with no consume semantics — an FFI extern parameter |
| **[CE2435](../error-catalog.md#ce2435)** | a use after a CONSUMING RECEIVER, naming the method that took the value |

**[CE2435](../error-catalog.md#ce2435) against [CE2405](../error-catalog.md#ce2405).** A `nom` argument is a real move and its marker is visible at
the call site, so it reads [CE2405](../error-catalog.md#ce2405). A receiver's mode is DECLARATION-only — `f.close()`
carries no marker at all — so the diagnostic has to carry what the syntax cannot, and it
names the method. One code covers every consuming receiver: `close()` releases a
descriptor and hands nothing on, while `into_inner()` hands the value onward, and the
method name is what tells a reader which happened.

A `const` receiver is refused for both marked kinds, and each reads its own code. The
`poke` write lands in read-only storage: that is [CE2400](../error-catalog.md#ce2400). The `nom` take has no owner to
take from, and unit-level storage is never moved out of whichever keyword declares it:
that is [CE2436](../error-catalog.md#ce2436), and `stdout.close()` is the case it catches. A `peek self`
receiver only reads, so it is legal on a constant. The two marked kinds differ on
a TEMPORARY: a `poke self` needs an address the caller keeps, so a call result is [CE2404](../error-catalog.md#ce2404),
while a `nom self` takes ownership and a temporary is owned by construction.

The codes that the modes shape:

- **[CE2405](../error-catalog.md#ce2405)** (use after move) fires from a call argument only when the parameter is `nom`.
  A borrow parameter does not move its argument, so a stdlib call site never reports it.
- **[CE2410](../error-catalog.md#ce2410)** (cannot move `main`'s argv view): passing `args` to an unmarked parameter is
  legal; passing it to a `nom` parameter is the error.
- **[CE2422](../error-catalog.md#ce2422)** (cannot write through a borrow parameter) is the rule for a borrow parameter
  of any callable, not only of a method.

The borrow codes [CE2411](../error-catalog.md#ce2411), [CE2408](../error-catalog.md#ce2408), [CE2421](../error-catalog.md#ce2421), [CE2414](../error-catalog.md#ce2414), [CE2426](../error-catalog.md#ce2426), [CE2412](../error-catalog.md#ce2412), [CE2401](../error-catalog.md#ce2401), [CE2403](../error-catalog.md#ce2403) and [CE2407](../error-catalog.md#ce2407)
apply as `borrowing.md` §5 states them. [CE2429](../error-catalog.md#ce2429) (the unbound chained receiver) is one of the
read-only kinds (`borrowing.md` §5).

## 10. What this makes possible

The stdlib question, "who frees a `string` that a program gives to a stdlib function?",
has its answer in the signature. The answer does not depend on whether the module is
generated IR or Sushi source.

Two more follow:

- **A library can declare a borrow.** The `.slib` manifest carries the mode as its own
  field, so a consumer sees the same signature the library author wrote.
- **The default is the safe one.** The mode a careless author gets is the one that cannot
  double-free, and the dangerous one has to be written down at both ends.

## 10b. The other boundary: a pattern binding

A call is not the only place a value crosses
into a new name. A `match` arm binds a payload, and the binding needs a way to take
ownership of what it binds, for `List@(T)` and `T[]` as much as for a handle.

The pattern boundary carries the same three modes, with the same meanings, marked the same
way:

| pattern | what the binding is | who frees | write through it | rebind the name |
|---|---|---|---|---|
| `Ok(x)` | a SHALLOW copy of the payload | the scrutinee's owner | no -- [CE2414](../error-catalog.md#ce2414) | no -- [CE2414](../error-catalog.md#ce2414) |
| `Ok(poke x)` | a pointer into the payload's storage | the scrutinee's owner | yes | yes |
| `Ok(nom x)` | the value, now the arm's | **the arm** | yes | yes |

The copy in row 1 is shallow, and that is why the last column reads as it does: the slot
holds the owner's descriptor, so a rebind frees a payload the scrutinee still owns.

The differences from the call boundary are two, and both come from the same fact: a match
has no declaration side to agree with.

- **The mode is written once, at the binding.** There is nothing to mark at the other end,
  so [CE2427](../error-catalog.md#ce2427)'s both-ends rule has no pattern twin.
- **Whether the mode is legal is a property of the SCRUTINEE.** A `nom` binding needs the
  match to own what it matches. A temporary is owned by construction; a place expression is
  not, and `match nom r:` is how the local is handed over -- one more consuming position,
  `MATCH_SCRUTINEE`, so `r` afterwards is [CE2405](../error-catalog.md#ce2405) exactly as after `f(nom r)`.
  A `nom` binding under a plain `match r:` is [CE2432](../error-catalog.md#ce2432).

An arm takes the variant WHOLE ([CE2433](../error-catalog.md#ce2433)): what suppresses the match's free is the whole
scrutinee, not one payload slot, so a payload left borrowed beside a taken one would be
freed by nobody. A per-slot take needs a drop flag per payload and is a later change.

A `peek` or `poke` binding into a TEMPORARY is legal: the match parks what it owns in a
slot for the whole statement, so the temporary has an address.

**A place, ruled 2026-09-27.** Under a match that only borrows its scrutinee, a
`peek` / `poke` binding takes the places a `let peek` / `let poke` takes: a name, or a
member or index chain off one (`match b.s:`, `match xs[1]:`, `match c.b.s:`). The address
exists -- the reference `let` reads it.
The rules are the reference `let`'s, at the binding: the owner is the ROOT of the place
(`walk_place`), frozen for the arm ([CE2412](../error-catalog.md#ce2412)); one `poke` binding of an owner at a time
([CE2403](../error-catalog.md#ce2403)) and no `peek` beside a `poke` ([CE2407](../error-catalog.md#ce2407)), where the bindings of ONE pattern are
exempt because they point into disjoint payload slots; a `poke` through a `peek` root is
[CE2408](../error-catalog.md#ce2408). Two parts of a tuple-literal scrutinee can name one storage (`match (m, m):`), and
then their bindings are not exempt.

A `poke` binding is a WRITE of its owner, also when the arm does not use it. The owner must
be writable: a by-value parameter only lends its value, so a `poke` binding into it is
[CE2422](../error-catalog.md#ce2422) (a `self` with no `poke` is [CE2421](../error-catalog.md#ce2421), and a bare binding is [CE2414](../error-catalog.md#ce2414)). The write
can move what the owner holds, so each earlier view of the owner is dead after it: a later
use of the view is [CE2412](../error-catalog.md#ce2412), and a view with no later use is legal. A `peek` binding
writes nothing and has neither rule. One `poke` binding is legal on a by-value parameter:
a part of a tuple literal that is a parameter of a primitive type (`match (n, 1):`). A
primitive has no part, so the write is a rebind of `n`, which is legal too.

**A `poke` item of a `foreach` is a write too (#1598).** `foreach(poke x in xs.iter())` writes
the elements of `xs`, also when the body does not use `x`. Each earlier view of an element is
dead after the loop header, and a later use of it is [CE2412](../error-catalog.md#ce2412). The
item does not move the buffer of `xs`, so another walk of `xs` stays legal. A view of another
place of the same owner (a sibling field, or a key of the map whose values the loop walks) stays
legal, and so does each view beside an item that owns nothing. A `peek` item writes nothing.

**A write through a `poke` reference is a write of its owner (#1597).** This is the rule for a
`let poke`, a `poke` binding and a `poke` item. The place that changes is the place that the
reference points into, with the steps of the write after it: `w[0]` with `let poke i32[] w = h.xs`
is `h.xs[0]`. Each view of that place, also one that starts after the reference, is dead after the
write, and a later use of it is [CE2412](../error-catalog.md#ce2412). From a reference into a
reference, the change goes on to the first owner.

- Each form of a write counts: a method, a field or an element write, a rebind, a `poke` argument,
  and a new `poke` reference into the reference.
- The write does not end the reference, the references that it goes through, the other bindings of
  its pattern, or the walk of a `poke` item.
- A view stays legal when its last use is before the write. So does a view of a place that does not
  overlap (a sibling field, another slot of the pattern, a key of the map). Two indexes can name
  one element, so `h.g[0]` and `h.g[1]` overlap.
- A walk stays legal when the write keeps the buffer of the walked container: `w[0] := n` in
  `foreach(n in h.xs.iter())`.
- A write of a value that owns nothing frees no storage, so it ends no view of the owner.
- A call that writes through the reference reads its other operands while it runs, so
  `put(poke w, h.xs)` is CE2412 in both orders.

The other candidate was to refuse the view at its birth while the reference lives, as a `peek`
reference is ([CE2407](../error-catalog.md#ce2407)). It also refuses a view that the program reads
before the write, which is safe.

**A binder out of a binder (#1614).** A binder of a nested `match` reads the place that the
outer binder or item reads, at any depth. A change that does not overlap that place (a sibling
field of the owner) does not end the nested binder, and neither does it end a `let` of a view
of the outer binder. A change that overlaps it (the walked field, an element of it, or the
whole owner) ends it, and a later use is [CE2412](../error-catalog.md#ce2412). The rule is the
same when the outer form is a `foreach` and when it is a `match`. The bare binder of an outer
`match` reads its own part only (ruling R5, #1614): a change of a sibling field does not end it.

```sushi
foreach(p in h.xs.iter()):
    match p.split_once("a"):
        Maybe.Some((x, _)) ->
            h.t := "u".repeat(4)   # legal: `x` reads `h.xs`
            println(x)
        Maybe.None -> println("none")
```

**A slot of a container (D5).** `get`, `first` and `last` of a
`HashMap@(K, V)`, a `List@(T)`, a `T[]` or a `T[N]` answer a `Maybe` of what a SLOT holds. When
the call is the WHOLE scrutinee and its receiver is a place (a name, or a member or index chain
off one), a `peek` / `poke` binding of the `Some` points into that slot:
`match m.get(key):` with `Maybe.Some(poke xs) -> xs.push(n)`. The call gives the address of
the slot, so there is one lookup and no copy. Each rule above is the same, with the container
as the owner: it is frozen for the binding, and a `poke` binding writes it. The payload can
have any type, a plain `i32` too. A bare binding still reads a view of the payload.

**A tuple literal has no slot (D6).** In `match (m.get(a), m.get(b)):` a reference binding
into a get-out stays an error: CE2404 for a whole part (`(poke x, poke y)`), and
[CE2424](../error-catalog.md#ce2424) for a payload (`(Maybe.Some(poke x), _)`), which is nested there. The keys
`a` and `b` can be equal, and then two `poke` bindings have one slot. The compiler cannot read
that from the program. Nest a second `match` in the arm of the first one instead; the freeze of
the container then gives the usual errors.

[CE2404](../error-catalog.md#ce2404) stays for a borrowed scrutinee that is not a place: a get-out of a temporary
(`match make().get(0):`), a get-out of a slice (a slice is a new descriptor, `slices.md`), the
answer of a method of a user type, also one named `get`, and a get-out behind a
`??` (`match l.get(0).or_err(nom e)??:`), for example.

A `poke` binding also needs a scrutinee with STORAGE, and a `const` has none: it is folded
into read-only memory, so the pointer has nothing to point at and a write through the
binding lands there. That is [CE2400](../error-catalog.md#ce2400), the same answer a `poke self` call on a constant
reads, and `semantics/constant_borrow.py` is where every position asks it. A `peek`
and a bare binding READ the payload, and reading a constant is legal -- through a place
rooted in a constant too (`match B.s:`, `match TS[0]:`): the root decides whether a `poke`
is allowed, never whether the place has an address.

## 10c. The third boundary: a field take

A field read is a borrow. The field take is the one spelling that hands a handle back
OUT of the value that holds it, for example the `File` that a struct owns. `into_inner()`
(R26) uses it.

`nom` marks the take, in the two positions a taken value can go to:

```sushi
extend@(W) BufWriter@(W) into_inner(nom self) W | IoError:
    self.flush()??
    return nom self.sink            # a return

let File back = nom wrapper.out     # a let
```

Five conditions, each of them load-bearing:

| condition | why |
|---|---|
| the marker is written | an unmarked field read is a borrow |
| ONE step off a bare NAME | there is a local to spend, and no intermediate field is read through. `nom a.b.c` is [CE2411](../error-catalog.md#ce2411) |
| the name is a local this function OWNS | a `peek`/`poke` parameter, a `let`-borrow or a match binding names storage the caller keeps, so a take out of one is [CE2411](../error-catalog.md#ce2411) |
| the place is a FIELD | a `let` and a `return` consume a whole local by position, so `let T u = nom s` and `return nom s` are [CE2446](../error-catalog.md#ce2446), for each type of `s` |
| the field OWNS something | a field that owns nothing has nothing to hand over, so the marker is an ordinary copy there and the receiver is untouched |

**A take spends the WHOLE receiver.** This is [CE2433](../error-catalog.md#ce2433)'s all-or-nothing rule read on a
struct instead of a variant: what suppresses the receiver's own free is the whole value
and not one field, so a field left behind would be freed by nobody. The remaining owning
fields are destroyed at the take, in declaration order, and a later mention of the
receiver is [CE2405](../error-catalog.md#ce2405) -- a real move, with the marker visible on the page.

**`drop()` does not run.** A destructor is written for a value that goes away whole, and
here one field survives it, so a `drop()` that flushed into the taken handle or closed it
would be told it still owns what the caller is taking. The method performing the take
does the finishing work itself, which is exactly what `into_inner()` spells above.

Like the pattern boundary, the mode is written once: there is no declaration side to
agree with, so [CE2427](../error-catalog.md#ce2427)'s both-ends rule has no field-take twin either.

## 10d. The fourth boundary: `??` over a place

The unwrap moves the payload out of its wrapper, so `??` is a
consuming position too -- `TRY`. Over a call the Result is a temporary,
nothing else frees it, and the payload lands in the position that takes it. Over a NAMED
wrapper, `let string got = r??` gives `got` the buffer, so `r` must not free it too.

The rule is the one every other boundary has: the payload has the provenance of what it
was unwrapped from.

| `r` is | `r??` is | who frees the payload | `r` afterwards |
|---|---|---|---|
| a temporary (`make()??`) | fresh | the position that takes it | -- |
| a local this function OWNS | fresh, and the `??` SPENDS `r` | the position that takes it | [CE2405](../error-catalog.md#ce2405) |
| a borrow (a parameter, a `let peek` or `let poke`, a `match` or `foreach` binding, a `let`-borrow, a field, an element, a container get-out) | a read through `r`'s owner | `r`'s owner | usable |
| a constant or a `var` that owns | refused | the program keeps it | [CE2436](../error-catalog.md#ce2436) |

A `let` that holds a lent iterator in a `Result` (`let r = view(peek text)`) is in the second
row: it borrows the owners of the iterator, but it OWNS the state of the iterator, so the `??`
spends it. The payload is a lent iterator with the same owners (`iteration.md` ruling 10).

**The class is the wrapper's, not the payload's.** A `Result@(i32, Fail)` whose `Fail`
carries a string owns heap in its Err arm, and that arm travels: on the propagation path
the error is returned to the caller while the scope cleanup runs, so a local left
live would free what the caller is about to read. A wrapper that owns nothing in
either arm is copied out of and stays usable, like any plain value. The borrow pass
decides the move in `unwrap_place` and writes the `move` row of `r`. SLIR lowering moves `r`
into the temporary of the `??` before the switch on its tag, so the drops of the propagation
path do not see `r` live, and the error leaves only in the returned `Err` (`ir.md` 8.9,
8.10, rule 3).

**A borrowed wrapper is read through, not refused.** `let string s = r??` over a
parameter binds a borrow -- `s` reads `r`'s payload and frees nothing -- and consuming the
read (`return Result.Ok(r??)`) is [CE2411](../error-catalog.md#ce2411) exactly as `c.get(0).or_err(nom e)??` is. The escape is the
usual one, `.clone()`.

**The error of a borrowed wrapper is refused when it owns (#1171).** On the propagation path
the error leaves the function in the returned `Err`, and `r`'s owner still frees it. So
`r??` over a borrowed `Result` whose ERROR type owns heap is the consuming use of a borrow,
[CE2411](../error-catalog.md#ce2411), with the help `r.clone()??`. The compiler inserts no deep copy. The same rule holds
for a declared conversion (`??` into another error type takes the error `nom self`), for a
read through an owner (`h.r??`), and it is the rule of `r.map_err(f)` and `e as T` on a
borrowed owning value. A borrowed `Result` whose error type is plain (every stdlib error
type) stays legal: the error is copied. A read-through `m.or_err(nom e)??` is not affected,
because its error is the argument `e`, which the call owns.

**The `foreach` binder is this rule and nothing else.** `foreach(line?? in it)` is
`let T line = <item>??`, and the item of a `next()` protocol iterator is a value the
iteration OWNS -- the payload of a fresh `Maybe@(T)` nobody else frees. So the generated
`??` spends the item like any owned local, the body may also hand a protocol item away
(`eat(nom item)`), and a move of it does not travel the loop's back edge because the next
iteration holds a new value.

## 10e. The fifth boundary: a tuple destructure binder

A `let` destructure (`let (a, b) = v`) splits a tuple into new names, and each name takes
its element by the rule of `let x = v` read on the whole value
([docs/design/tuples.md](tuples.md) section 5):

| `v` is | each binder | who frees the element | `v` afterwards |
|---|---|---|---|
| a temporary (`make()`) | OWNS its element | the binder | -- |
| a local this function OWNS | OWNS its element, and the destructure SPENDS `v` | the binder | [CE2405](../error-catalog.md#ce2405) |
| a borrow (a parameter, a field, a binding) | BORROWS its element; consuming it is [CE2411](../error-catalog.md#ce2411), and a change of the owner while it lives is [CE2412](../error-catalog.md#ce2412) | `v`'s owner | usable |

A `_` element of an owned value is destroyed at the destructure, as a discarded payload of a
whole-variant take is. A destructure element takes no mode ([CE6107](../error-catalog.md#ce6107), decision D1 of the tuple
design): the class of the whole decides.

**Ruling 4 of the tuple design, stated here once.** A bare binder of a `let` destructure
OWNS its element (when the value is owned), and a bare binding of a `match` pattern BORROWS
its payload (section 10b). The two rules are different on purpose. A destructure takes the
whole value apart, so no part is left behind in a half-moved value, and that solves the
[CE2411](../error-catalog.md#ce2411) problem of reading two owned halves out of one composite. A `match` reads a value
that its scrutinee keeps, and taking a payload is the marked spelling, `nom`. A tuple
pattern in a `match` (phase 3 of the tuple design) takes the section 10b modes: bare,
`poke`, `nom`.

## 10f. A borrowed binding holds a SET of owners

A `let`-borrow, a destructure binder of a borrowed tuple, a reference binding and a
`foreach` view all read storage that another value keeps. The borrow pass records EVERY
owner that such a binding reads out of (`BorrowState.borrows_from`, a set), and each owner
is frozen until the last use of the binding (#1258):

- a change of ANY owner in the set is a change of the binding, and a use after the change is
  [CE2412](../error-catalog.md#ce2412);
- the diagnostic names the owner that changed, not the first owner in the set;
- a destructure binder of a borrowed tuple reads out of every owner of the whole;
- the change is a fact of a path. Each path that changes an owner and then uses the binding
  is an error, also when another path changed the owner too.

**A change goes on through a binder and through a reference (#1607, #1610).** A view can come out
of another binding. A view of a `let`-borrow holds the owners of that `let` in its own set. A view
of a `match` binder, of a `foreach` item, of a `peek` or `poke` reference, or of a `let` that holds
a lent iterator holds that binding only. A change that ends such a binding is a change of the part
that the binding reads, and it ends each view of that part, at any depth:

- `let poke string w = h.s` and `let string v = w.trim()`: a change of `h.s` ends `w` and `v`.
- The change goes on as a PLACE. With `let peek H r = h`, `let string v = r.s` and
  `let string[] u = r.xs`, a change of `h.xs` ends `u`, and `v` stays legal. With the owners of
  `r` in the sets of `v` and `u`, the change would end both of them.
- A write of a value that owns nothing frees no storage, so it does not go on.
- A view ends no sooner than its binding. A new `poke` reference into the payload of a binder ends
  the binder (section 10b), and so it ends each view out of the binder too.
- A write THROUGH a reference ends no binding that it spares, and it does not go on through one.
- A walk that ends reports its change one time. Its item, and the views out of the item, add no
  second error.

Two rulings decide what a view reads:

- **R1: a view of a WHOLE value is another name for it**, for each kind of view (a `let`, a
  binder, a reference, a lent iterator). The rule is about storage, not about rights. So the
  loans of a view are a closure over the views that it reads through: a view of a part of a
  whole view also has a loan on the name behind the whole view (`loan_closure`,
  `semantics/passes/borrow/loans.py`).
- **R5: each view is exact to the part that it reads.** A change of another field does not
  end it. Two elements of one array still overlap, because two indexes can name one slot.

One function answers what a value reads: `loans_of`, in `semantics/passes/borrow/loans.py`. It has
one arm for each class of expression:

| value | loans |
|---|---|
| a name | the name at the whole place, and the owners of the name that its kind lends (`KindRow.lends_its_owners`); a name that holds a lent iterator gives what the iterator borrows |
| a field, an element, a slice, a `??`, a `nom` take | the loans of the root of the place, with the steps of the place |
| a call with a `peek` return | the loans of its sources |
| a call whose answer is a view of its receiver | the loans of the receiver |
| a lent iterator | the loans of its inputs |
| a literal, a constant | none: the program keeps the storage |
| any other value | a temporary, which is freed at the end of its statement |

One function writes the set of a binding: `record_loans`, in
`semantics/passes/borrow/state.py`. The check of a view on SLIR reads it as the loans of the
view (`slir/borrowck/`), and it is the one check of the order: a change of an owner before a
later read of the view is CE2412, and a view whose last read is before the change is legal.

Today every binding reads out of one owner, so the set has one member and no program
changes. The first value with two owners is a value that is built over two borrowed
values, for example two iterators that are zipped into one.

## 10g. A borrowed value that owns its state: the lent iterator

An iterator over a place (`xs.iter()`, `m.keys()`) is a NEW value, and it reads storage that
another value keeps (#1259). It is two things at one time, and the two are kept apart:

- **It borrows its source.** The `let` that holds it is a let-borrow of the owners of the
  place (§10f): each owner is frozen until the last use of the iterator
  ([CE2412](../error-catalog.md#ce2412)). Its provenance is BORROWED, so a position that
  takes it is the consuming use of a borrow ([CE2411](../error-catalog.md#ce2411)): a `nom`
  argument, a `return`, a constructor field, a payload, a container element and a capture.
  The help names the escape: clone the container first, so that the iterator owns the copy
  it walks. Two `nom` positions take a lent iterator and are not an escape: a built-in
  adapter, and a LENT ITERATOR PARAMETER (below).
- **It owns its value.** Its state, its cursor and what a later adapter keeps, belongs to
  it and to nothing else. So a write through the `let` is legal (a `poke` argument, an
  in-place `foreach`), a rebind is refused as for every let-borrow, and the scope exit
  DESTROYS the iterator.

The borrow pass writes LENT for the producer (`OwnershipResults`) and marks the
`let` with the kind `BindingKind.LENT_ITERATOR`. These are two answers, and the borrow pass keeps them
apart: the binding owns no source (REJECT), and the binding owns its value. In SLIR the local
of the `let` is an owning local, so drop placement drops it at each exit, and the `drop_fn`
of a lent iterator frees only what its state owns (`ir.md` 8.10, rule 7). The iterators
group (C3) lowers it. The clone of a lent iterator is lent too:
it borrows the same owners, and a borrow of a lent `let` (a `foreach` item, for example)
freezes those owners and not the `let`.

An iterator over a TEMPORARY owns everything it walks, a range and `Iterator.new` too. Its
provenance is FRESH, and it moves like any owned value.

**A lent iterator parameter.** A parameter holds a lent iterator when its mode is `nom` and
its WRITTEN type is `Iterator@(...)`, bare or behind a unit alias. This is one predicate
(`holds_lent_iterator`, `semantics/lent_iterator_params.py`). The declared type of a copy of
a template is not read: a generic `nom T` stays owned-only, also at `T = Iterator@(...)`, so a
lent iterator at that position is [CE2411](../error-catalog.md#ce2411) at the call.

- The caller gives a lent iterator with `nom`; a `let` that held it is spent. An owned
  iterator (`nom 0..3`) is legal too. The callee owns and drops the iterator, so each link of
  a lent chain at that position moves its state to the heap (`lend_to_the_caller`).
- In the callee the parameter is a lent iterator whose owner is the parameter itself: it can
  be walked, adapted, given on to another lent position, and dropped. Every other escape is
  [CE2411](../error-catalog.md#ce2411), with a help that names the parameter: a store in a
  field, a return as an owned value, a returned clone, a push into a container, and a
  capture.
- A function value of type `fn(nom Iterator@(...)) -> ...` takes a lent iterator at that
  position. A function whose written parameter there does not hold a lent iterator (a
  generic `nom T` at `T = Iterator@(...)`) cannot become such a value
  ([CE2093](../error-catalog.md#ce2093)), because its body could keep the iterator.

## 10h. A borrowed return: `peek T`

A named function or method can return a value that BORROWS one of its arguments (#1229).
The return type says so with `peek`:

```sushi
fn head(i32[] xs, i32 n) peek i32[]:
    return xs[0..n]                     # a view of `xs`, no copy

fn longer(string a, string b) peek string:
    if (a.len() >= b.len()):
        return a
    return b

fn main() i32:
    let i32[] data = from([1, 2, 3])
    let i32[] h = head(data, 2)         # `h` borrows `data`
    println(h.len())
    println(longer("alpha", "bob"))
    return 0
```

`peek T | E` writes a channel: the mode applies to the `Ok` payload. There is no `poke`
return. The answer has no lifetime name: the SOURCE SET of the callable says what it
borrows.

**Where it is legal.** On a named function or method with a body: a free function, an
extension method and a static. Each refused position has one error:

| Position | Error |
|---|---|
| a function value of a callable with a borrowed return, bare or behind an alias, at the reference | [CE2441](../error-catalog.md#ce2441) |
| a lambda, a perk contract method, a perk implementation method | [CE2439](../error-catalog.md#ce2439) |
| a `nom self` method: it frees the receiver that the answer would view | [CE2440](../error-catalog.md#ce2440) |

A function value has the type `fn(A) -> B`, and that type has no place for the source set,
so a call through it could not freeze the owners. A perk contract states one signature for
every implementer, so it cannot state a source.

**The source set.** `self` when the receiver is a borrow (`self`, `peek self`, `poke self`),
plus each parameter that is not `nom` and whose type owns a resource (`T[]`, `List@(T)`,
`string`, an owning struct, a `Drop` type), plus each lent iterator parameter (§10g). A
plain parameter (`poke Cursor cur` when `Cursor` holds an `i32`) is not a member, and any
other `nom` parameter is freed at the return. A borrowed iterator parameter is a member,
but the body cannot return it: the answer owns its state, and the caller keeps the state of
the parameter, so `return it` is [CE2411](../error-catalog.md#ce2411). Only a `nom` one (a
lent iterator parameter) or a clone can be returned. For the same reason the `T` of a
generic `peek T` return is no iterator and no `Result` of one: the call is refused, judged
from the signature before the copy is cut ([CE2447](../error-catalog.md#ce2447)). The rule covers
`peek T`, `peek T | E` and `peek (Result@(T, E))`. A type that only holds an iterator (a
struct, a tuple, a `Maybe`, an array) is legal, because its answer is a view. An
empty set is [CE2438](../error-catalog.md#ce2438) at the return type. Two or more members are
legal. A generic template is judged where it is WRITTEN: a bare type parameter counts as
owning, so `fn first@(T)(T[] xs) peek T` has one member and `fn pick@(T)(T a, T b, bool left)
peek T` has two, at every type argument. The set is computed in one place
(`semantics/borrowed_return.py`) from the declaration as written; a copy of a template
shares the record of its template.

**A plain `E`.** In `peek T | E` the whole `Result` is a borrow, and its holder frees nothing
in it. So `E` must own nothing: an `E` with a `string`, an array or a container in a
payload is [CE2442](../error-catalog.md#ce2442). A type parameter as `E` counts as owning.

**The body.** Each returned value, and the payload of `Result.Ok(...)`, must be a borrow whose
owner (the root of the place, `walk_place`) is a member of the source set:
`xs[a..b]`, `self.data`, `xs[0]`, a `let` of such a view, an iterator over a source, and the
answer of another borrowed return over the sources. A view of a view of a source is a view of the
source: with `let peek H p = h` or `let poke H p = h`, a `let` of a part (`let string s = p.n`) can
leave, as `h.n` can (#1647). The check goes on through a `let` only, and not through a binder of a
`match` or an item of a `foreach`: a `let` of a part of one of these cannot leave. A constant lives
for the whole run, so a view of one, or an iterator over one, borrows nothing and can leave too,
directly and through each `let` and `let peek` (#1666). A borrow of a local, of a parameter that
is not a member, or of a temporary, an owned value (`from([1])`), and a lent iterator with
an owned source in its adapter tree (`xs.iter().chain(nom make().iter())`, #1439), are
[CE2443](../error-catalog.md#ce2443). The return consumes nothing: the value goes to the
caller as it is. `Result.Err(...)` is an ordinary return.

**A copy in the frame.** The storage that the answer points at must live after the return, so an
owner that is a source is not enough (#1649). The buffer of a `T[]`, a `List@(T)`, an `Own@(T)` or
a `string` is behind a pointer, and each copy of the value views the same buffer. A `T[N]` is
INLINE in its value, so a copy of the value has a copy of the elements, in the stack frame of the
function. A name with no `peek` and no `poke` holds such a copy: a plain parameter (a plain `self`
too), a `let`, a bare binder of a `match`, a `foreach` or a destructure. So does a temporary: the
answer of a `peek` struct function, `o.get()` in a value. A slice of a `T[N]`
there, and an iterator over it, point at the frame, which is dead after the return. That is
[CE2443](../error-catalog.md#ce2443):

```sushi
struct R:
    i32[4] a
    i32[] b

fn heap(R r) peek i32[]:
    return r.b[0..2]                    # legal: the buffer of `r.b` is the caller's

fn inline(peek R r) peek i32[]:
    return r.a[0..2]                    # legal: `r` points at the value of the caller

fn main() i32:
    let R r = R([1, 2, 3, 4], from([5, 6]))
    println(heap(r)[0])
    println(inline(peek r)[0])
    return 0
```

With a plain `R r`, `return r.a[0..2]` is refused, and so is `let R p = r` / `return p.a[0..2]`
for a `peek R r`. The escape is a `peek` at the name: `peek R r`, `let peek R p = r`,
`foreach(peek r in ...)`, `peek self`. For a copy that a value reads out of a slot (`o.get()`,
`m.get_or_insert(k, v)`), it is a `let peek R p = o.get()`. The help names a `peek` only
where it compiles, for each name of the chain (`passes/borrow/frame_escapes.py`): the answer of a
call or of a `??` is no place (CE2404), a binder of a destructure or of a nested pattern takes no
mode, and a rebound name is no reference. For these the help is the default one: return another
view of the source, or an owned value. A chain of `let peek` and `let poke` points at the first
place; one plain `let` in the chain is a copy. A return of an inline value itself (`return r`,
`return r.a` from a `peek i32[4]`) is legal. The answer of a `peek T[N]` is the address of the
array where its place outlives the function, and a view of the answer reads the storage of the
source (#1711). For an array in the frame the function copies the value into storage that the
caller gives, so the caller never gets an address of the frame.

The rule is by the STORAGE, not by the form (`passes/borrow/frame_storage.py`): `frame_place`
answers whether a place is in the frame, and `frame_view` whether a value holds an address of it.
A `let`, a rebind, a binder and each path of a branch or a loop keep the answer. A call is judged
from its SIGNATURE, as the source set is, because a change in the body of a function must not
change which programs that call it are legal. So `f(peek p)` over a copy `p` is refused when the
answer is a `T[]` and `p` holds an inline `T[N]`, or when the answer is an iterator and `p` holds
any inline array, also when `f` answers a view of a heap field. This is a conservative
over-refusal, with the same escape. A template is judged where it is written, and its copies are
not judged again: a `T` that happens to be the element type of an inline array changes nothing.

**The call.** The answer is a let-borrow (§10f) of the owners of EVERY argument in the source
set. Each owner is frozen while the answer lives ([CE2412](../error-catalog.md#ce2412)); a
consuming use, a store, a return and a `nom` of the answer are the consuming use of a borrow
([CE2411](../error-catalog.md#ce2411)); `??` over the answer reads through it, as for every
borrowed wrapper (§10d). `longer(a, b)` freezes `a` and `b` even when the function returns
only from `a`: to avoid that, the caller gives `b` with `nom`, or the function takes a plain
value. A plain answer (an `i32` from a template at `T = i32`) is a copy, and it still freezes
the owners, because the source set is the same at every type argument. A write of a plain PART of an owner stays
legal while the answer lives, and the answer reads the new value. A write of a whole inline array
that the answer can point into, or of a plain struct that holds one, is CE2412: the signature
does not say which part the answer points into, so the type of the written place decides
(#1713). A plain field or
element that is read out of the answer (`s.trim()[0]`) is a copy too, and a `let` of it freezes
nothing. A change of a field in the same statement is refused only when a source reads that
field: `p.left.grow(p.right[0].trim())` and `"{p.a.trim()} {change(poke p.b)}"` are legal, when
the call itself makes the change and when a later part of the statement makes it. A source
that reads through a `let` view, a binder of a `match` or a reference holds the part that the
binding reads (ruling R5, #1614). The
typecheck pass
writes where the sources stand in the call (the source row of `TypeckResults`,
`docs/design/ir.md` 7.3), and the borrow pass reads the owners there.

**A temporary source.** When the receiver or an argument in the source set is a temporary (a
call result, a `from([...])`), the answer is legal inside that one statement: an argument, the iterable of a
`foreach`. A `let` of it is [CE2444](../error-catalog.md#ce2444), because the temporary is
freed at the end of the statement. A string literal is not a temporary: it is storage the
program keeps. The rule holds through each lazy adapter, each `.clone()` of a lent iterator and
each payload (`??`, `realise`, `expect`), because each one borrows the same temporary:
`let j = words(make()).skip(1)` is CE2444, and a clone is no escape for an iterator. A
temporary in the scrutinee of a `match` or in the iterable of a `foreach` lives to the end of
that statement, so a `let` in the body can hold a view of it. A `peek` return of a value that
borrows a source AND a temporary (`return words(a).chain(nom words(make()))`, an item of that
iterator, or a binder of a `|` pattern that reads one or the other) is
[CE2443](../error-catalog.md#ce2443) (#1645). In the borrow pass a temporary is an owner
(`TemporaryOwner`, `passes/borrow/state.py`), so each view of a view keeps it.

**A lent iterator parameter as a source.** A `peek` return can give back a lent iterator
parameter, or a lazy adapter over it (`return w.filter(...)`). At the call, the answer
borrows the owners of the argument at that position; an owned argument (`nom 0..6`) gives no
owner and no temporary. A `peek` return can also give back an ITEM of the parameter
(`iteration.md`, ruling 12). The function frees the iterator at its return, so an argument that
can own storage is [CE2444](../error-catalog.md#ce2444) at the call, for a use in the same
statement too. The set is by parameter, not by flow: a lent iterator parameter is a
member also when the body returns an iterator over another source, so its owner is frozen
while the answer lives. This is a conservative over-refusal.

**An iterator answer.** `fn evens(i32[] xs) peek Iterator@(i32)` returns a lent iterator
(§10g). The answer borrows the owners of the sources and owns its state, so the caller
destroys it and may adapt it. The state of a lent iterator is on the stack of its function,
so a lent iterator that leaves through a `peek` return moves its state to the HEAP: the borrow
pass puts each link of the chain on the heap (`lend_to_the_caller`), through each `let` that
it was bound to, and the `heap` field of `AggIterator` is the one answer that the backend
reads. `peek Iterator@(T) | E` is
legal: the `Result` owns the iterator in its `Ok`, and `??` gives the iterator to its holder.

**Libraries.** A `.slib` records `return_mode: "peek"` on the record of the function or
extension (templates schema 11), and `--lib-info` prints it. The consumer reads the `peek`
from the source text, which it compiles.

**Not in this design.** A source set by flow: the set is computed from the parameters,
so a member that no return reaches still freezes its owner at the call.

## 10i. A view from a built-in method: a `Maybe` of a view or of a tuple of views

A built-in method in `VIEW_ANSWERS` (`semantics/method_effects.py`) answers a view of what its
receiver holds. A container get-out (`xs.get(0)`, `own.get()`) is one, and so are the string
methods `split_once`, `rsplit_once`, `trim`, `tleft`, `tright`, `strip_prefix`,
`strip_suffix` and `get(a, b)`. The answer can be a view (`s.trim()`
answers a `string` view of `s`), or `Maybe@(T)`, where `T` is a view or a tuple of views:
`s.get(0, 3)` answers `Maybe@(string)`, and `s.split_once(":")` answers
`Maybe@((string, string))`. Each payload or part is a view of `s`. A row of the table is a
name, or a name and an argument count: `get(i)` of a string answers a `char`, which is no
view. The stdlib-only method `__sushi_byte_view(start, size)` has a row too.

The payload, and each tuple part of it, is a view of the OWNERS OF THE RECEIVER. This holds
for each way that binds it:

| binding | example |
|---|---|
| a `match` payload, and each element of a tuple pattern in it | `Maybe.Some((k, v)) ->` |
| a destructure of the payload of `??` | `let (k, v) = s.split_once(":").or_err(nom e)??` |
| a `let` of the whole answer | `let Maybe@((string, string)) m = s.split_once(":")` |

The rules of every borrowed binding apply (section 10f):

- a part does not escape: a return as an owned value, a store, a `nom` argument is
  [CE2411](../error-catalog.md#ce2411);
- a change of an owner while a part lives is [CE2412](../error-catalog.md#ce2412);
- a `nom` binding is [CE2432](../error-catalog.md#ce2432): the match only borrows the payload,
  also when the `Maybe` is a temporary;
- a `let` of a part of a string method on a TEMPORARY string is
  [CE2437](../error-catalog.md#ce2437), as a slice of one is (`reject_part_of_temporary`,
  `passes/borrow/consume.py`). A `match` of the temporary is legal: the temporary lives for
  the whole statement.

`.realise(default)` over a borrowed `Maybe` answers an owned copy, so a `let` of it owns its
parts. A temporary view that no `let` names ends at the call or the interpolation join that
consumes it (#1404).

In SLIR a borrowed destructure of a call or a `??` puts the view in a view temporary of the
statement, and each binder of an owning part is a view local in a region over the owners of
its `Loan` rows (`_views`, `semantics/slir/lower_takes.py`).

A Sushi function cannot answer `peek Maybe@(...)`: that is
[CE2443](../error-catalog.md#ce2443), and this section does not change it.

## 11. Not designed

- **A `nom` binding inside `Own(...)`** ([CE2434](../error-catalog.md#ce2434)). Taking the pointee out would leave the
  heap cell with nothing to free it.
- **A consuming variadic** (`nom ...T`). It is rejected.
- **Lifetimes.** Nothing relates a borrow to the value it names, so a borrow still cannot
  be stored ([CE2415](../error-catalog.md#ce2415), [CE2416](../error-catalog.md#ce2416), [CE2419](../error-catalog.md#ce2419)), and a `poke` borrow cannot be
  returned ([CE2417](../error-catalog.md#ce2417)). A `peek` return names no lifetime: its
  source set is the relation (§10h).
- **Mode inference at a call site.** The marker is written, never deduced. A deduced marker
  would put the visibility of a consume back inside the callee, which is the property this
  ruling exists to give.
