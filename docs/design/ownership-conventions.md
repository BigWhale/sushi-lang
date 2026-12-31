# Ownership Conventions: One Authority for Every Consuming Use

*Design doc. Status: **implemented**. The rule is `classify()` in
`sushi_lang/semantics/ownership.py`. The borrow pass on SHIR asks it once for each consuming use
and writes the answer into `OwnershipResults`, and SHIR-to-SLIR lowering turns the answer into a
`Move` or a `Copy` (`docs/design/ir.md` 7.9, 8.10). `tests/unit/test_consuming_use_coverage.py` is
the no-bypass gate.*

*The one language question this design raised — what a `match`/`foreach` binding is — is settled in
§8: **a read-only borrow**. It is not an open question; §4.3's table is final.*

---

## 1. The problem

Many positions take ownership of a value: a call argument, a `let`, a constructor field, a
`return`, a container insert, and more (§3.1). Each one must answer the same question: does the
source move, does the position adopt a fresh value, or is the transfer an error? When each
position derives the answer for itself, the derivations disagree, and each disagreement is a
leak, a double free or a lost write. This design makes the answer ONE function (`classify()`,
§4) behind ONE seam (§5), over a CLOSED set of positions (§3.1).

## 2. Vocabulary

The concept is ownership; the industry already names it. Adopting the established terms rather than
inventing new ones:

| language | the position | the classification |
|---|---|---|
| Swift (SIL) | a **consuming use** (lifetime-ending use); operand is `@owned` vs `@guaranteed` | **ownership convention**; surface `consuming` / `borrowing`, the `consume` operator |
| Rust | a **place** a value is moved into; rustc models moves out of move paths | ownership + move semantics |
| Hylo | `sink` — a parameter-passing keyword beside `let`, `inout`, `set` | passing conventions |
| Mojo | an `owned` parameter; the `^` transfer operator | `owned` / `borrowed` / `inout` |
| C++ | a "sink argument" (Sutter/Meyers idiom) | move semantics |

Sushi adopts Swift's decomposition, which is the one that survives the case that breaks the others:

> A **consuming use** is a position that requires ownership of a value.
> The **ownership convention** at that use is how a given source satisfies the requirement.

The distinction matters when a position is fed a copy. The source is *not* consumed — but the use is
still a consuming use, because the position requires ownership and the copy is how it is satisfied. Words like
*transfer*, *handoff* and *move* are all false in that case; *consuming use* is not. This is exactly
what SILGen does when an `@owned` operand is fed from a `@guaranteed` value.

**Sushi does not use the word "sink".** It is a genuine term of art — a Hylo keyword and a C++
idiom — but LLVM uses the word in an unrelated sense: to sink is to move instructions down
the CFG, as `InstCombine`, `LICM` and `LoopSink` do in the O2 and O3 pipelines. So the word
does not carry its own meaning here.

## 3. The two enumerations

### 3.1 The consuming positions — where (a closed set)

The list below names each consuming position. The `borrow` pass finds each one from its
SHIR node (`consuming_uses` and its table `CONSUMED`, `semantics/shir/ownership_check.py`,
pinned by `tests/unit/test_ownership_results_are_complete.py`), so the names are the
vocabulary of the rule and not members of an enum.

```text
    CALL_ARG          # f(x), including struct/enum constructor calls and indirect calls
    LET               # let T x = <source>, and the hidden slot of a `next()` foreach
    REBIND            # x := <source>
    FIELD_ASSIGN      # obj.field := <source>
    STRUCT_FIELD      # S(field: <source>)
    ENUM_PAYLOAD      # E.Variant(<source>), incl. Result.Ok / Maybe.Some
    ARRAY_ELEMENT     # from([<source>, ...]) and [<source>, ...]
    ELEMENT_ASSIGN    # arr[i] := <source>
    RETURN            # return Result.Ok(<source>)
    CAPTURE           # a lambda's captured environment slot
    OWN_ALLOC         # Own.alloc(<source>)
    MATCH_SCRUTINEE   # match nom <source>: -- ruling R11
    RECEIVER          # h.close() on a `nom self` method -- ruling R25
    TRY               # <source>?? -- the unwrap spends a wrapper the writer owns
```

**Closedness is the property that matters, not the naming.** The set is closed: a new position
cannot be added without a declaration here, and coverage is assertable. For example,
`arr[i] := v` is `ELEMENT_ASSIGN`, so the (BORROWED, MOVE) cell rejects `arr[0] := arr[1]` on an
owning element type.

`RETURN` is a genuine special case and must stay a distinct variant: a returned value is emitted
*before* scope cleanup runs, so that `return Result.Ok(w.items)` never hands the caller an
already-freed buffer. It is not merely `LET` at a different address.

### 3.2 `Ownership` — how the source satisfies it

```python
class Ownership(Enum):
    MOVE   # the source owned it; mark the source moved, store as-is
    ADOPT  # nothing owned it; store as-is
    REJECT # the source may not be consumed at all -- CE2411
```

There is no `COPY` answer: the compiler never inserts a deep copy, and a `string` moves like every
other heap-owning type (§4.1). `REJECT` is the (BORROWED, MOVE) cell.

## 4. The classification rule

Two inputs: the **type class** of `T`, and the **provenance** of the source expression.

### 4.1 Type class

Two classes, not three:

| class | definition | examples |
|---|---|---|
| **PLAIN** | owns nothing | `i32`, `bool`, `f64`, a struct of only these |
| **MOVE** | `owns_resource(T, drops)` — transitively contains `T[]`, `List@(T)`, `Own@(T)`, `HashMap@(K,V)`, `string`, or a capturing closure, **or declares a resource by implementing `Drop`** | `i32[]`, `struct W { i32[] }`, `Maybe@(Own@(T))`, `Buffer[2]`, `string`, `struct { string name }`, `File`, `TcpStream` |

**Two ways to own, one predicate.** Most types own HEAP, and the answer is STRUCTURAL —
the predicate walks the fields. A file or a socket holds one `i32` descriptor, so no field
walk can find what it owns; such a type must be able to SAY that it owns a resource. It says
so by implementing the predefined `Drop` perk. The compiler declares it; a program does
not (a user declaration is [CE4001](../error-catalog.md#ce4001)). Its contract is:

<!-- docs-sweep: skip (the predefined contract; a program that declares it is CE4001) -->
```sushi
perk Drop:
    fn drop(poke self) ~
```

A type that implements it MOVES, and its `drop()` runs at scope exit — before its own
owning fields are destroyed, so a handle is still readable while its owner closes itself
down. Scope exit destroys in **reverse declaration order**: the last binding opened is the
first closed.

`drop()` is bare by construction, because a destructor has nowhere to put a `Result`; a
channel on it is [CE0133](../error-catalog.md#ce0133) like any other contract mismatch. Only the unit that DECLARES a
type may implement `Drop` for it ([CE4012](../error-catalog.md#ce4012), ruling R2b) — the orphan rule, narrowed to one
perk, because `PerkImplementationTable.replace` would otherwise let a consumer silently
stop a handle from closing. A GENERIC target reads its **base** name for that rule: the
key the implementation registers under carries the type arguments (`Crate<T>`,
`Box<i32>`), which matches no declaration record, so the rule would go silent on the one
shape a generic `Drop` needs. The rule holds for a type that a library declares too: the
library's units are units of the build, so the type is in the consumer's Drop set and moves
there, and a consumer `Drop` on it is [CE4012](../error-catalog.md#ce4012).

**`drops` is a required argument, with no default.** `owns_resource` and `type_class_of`
both take the set of types that implement `Drop`, and a caller that cannot supply it does
not compile (ruling R2a). The reason is the failure mode: a forgotten argument answers
False for every handle in the program, and a false answer here is a leaked descriptor with
no diagnostic. The semantics side reads it from the perk table; the backend side reads it
through `drops_of(codegen)`, and every backend caller already holds `codegen`.

**One predicate.** "Does this need freeing?" and "does this move?" are the same question for
every type, `string` included. The predicate is `owns_resource`
(`sushi_lang/semantics/typesys.py`); the backend's `needs_cleanup`
(`sushi_lang/backend/destructors.py`) is the same rule with the tables supplied, and it is the
ONLY backend cleanup predicate: the destructor walk and the container emitters ask it. SLIR
lowering gives a `Drop` only to a local that `owns_resource` says owns, so the decision of WHERE
to free reads the same rule (`docs/design/ir.md` 8.10). A `Drop` type shows why: a field walk
finds nothing in a handle, so a second predicate would move the value correctly and never drop
it, and its `drop()` would never run.
`tests/unit/test_cleanup_predicates_agree.py` is the gate that keeps them one.

**The string exception lives on the BINDING, not the type.** A `string` bound directly from a
string literal (`let string s = "hi"`) owns nothing — it points into `.rodata` with the runtime
`owned` bit clear — so classifying it as PLAIN for *that binding* is exact, not an approximation.
This is "option B": the flag (`BorrowState.owns_no_heap`) is recorded on the binding by the borrow
checker, re-derived on every rebind (never inherited — a rebound string may now own a heap buffer),
cleared by every `poke` borrow of the binding (the borrow can store an owned string in it),
and is invisible to `owns_resource`/`type_class_of`, which always answer MOVE for `BuiltinType.STRING`.
It is a binding-level fact because `BuiltinType.STRING` is a bare enum member with nowhere to carry
a per-value flag, unlike `FunctionType`, which is a dataclass and carries `captures` the same way.
A `poke` borrow of a binding of a function type clears the answer `captures=()` too, in the same
place (`BorrowState.lend_for_write`).
One consequence worth stating plainly: **a struct with a string field is a MOVE type**, full stop —
`Named(name: "hi", id: 1)` handed to a consuming position (`eat(nom n)`) moves, even though the string it was built from is a
literal, because the option-B flag is a fact about a *bare `string` binding*, not about a value
nested inside a struct field. See `docs/memory-management.md` for the worked example.

### 4.2 Source provenance

Three, not four:

| provenance | meaning | expression shapes |
|---|---|---|
| **OWNED** | a registered owner in this scope | a bare `Name` bound by `let`, a `nom` parameter, **and a marked field TAKE** — `nom s.field`, the one field read that is not a borrow (P7 ruling R28, `docs/design/borrow-model.md` S10c) |
| **BORROWED** | names storage owned elsewhere, for a shorter lifetime | a `match` payload binding, a `foreach` binding, an unmarked parameter (a borrow by default), a `peek`/`poke` parameter, a `let` bound from any of these, **and every read THROUGH a still-live owner** — `s.field`, `own.get()`, `arr[i]`, `list.get(i)` (also under `.or_err(nom e)??`) |
| **FRESH** | nothing owns it yet | a constructor, a call result, `.clone()`, a literal, `arr.pop()` / `List.pop()` (which REMOVE the element, so the container stops owning it) |

**A read through a live owner is `BORROWED`.** The compiler inserts no automatic copy at a read
(§8 supplies the escape — an implicit borrowed `let` binding, not a hard error), so a field read,
an index and a container get-out have the same outcome as a `match`/`foreach` binding at every
type class.

### 4.3 The table

The table is 3x2:

|  | PLAIN | MOVE |
|---|---|---|
| OWNED | ADOPT | **MOVE** |
| BORROWED | ADOPT | **REJECT — [CE2411](../error-catalog.md#ce2411)** |
| FRESH | ADOPT | ADOPT |

(`sushi_lang/semantics/ownership.py:_TABLE`, unit-tested cell by cell in
`tests/unit/test_ownership_table.py`.)

The cell that matters is **(BORROWED, MOVE)**. Per §8 it is not a code-generation question at
all — it is rejected ([CE2411](../error-catalog.md#ce2411)), with `.clone()` as the explicit escape.

**A reference has the type class of its REFERENT.** The two halves of a decision must not answer
each other's question: the borrow is the PROVENANCE (a `peek`/`poke` parameter is BORROWED, per
the table in §4.2), and the type class asks only "does this value own heap?". `type_class_of`
classifies a `ReferenceType` as its `referenced_type`, so the (BORROWED, MOVE) cell is reachable
through a reference: a consume through one is [CE2411](../error-catalog.md#ce2411), and `.clone()` (which derefs a reference
receiver) is the escape. If a reference classified as PLAIN, the checker would answer ADOPT for a
transfer that the type of its TARGET says must be REJECT.

**Two different consuming uses read `REJECT` two different ways** (§5), and this is what makes the
table stable across the merge in §4.2: a genuine consuming use — a call argument, a constructor
field, a return — turns `REJECT` into the **[CE2411](../error-catalog.md#ce2411)** diagnostic; a
`let` turns the identical `REJECT` into "the binding BORROWS instead of owning" (§8), no diagnostic
at all. A `let x = s.field` and `take(s.field)` see the same table cell and reach opposite surface
behaviour, because a `let` does not require ownership the way a call argument does.

### 4.4 The rejected cell

Consuming a borrowed binding or a read-through-owner whose type owns heap is **[CE2411](../error-catalog.md#ce2411)**
(`sushi_lang/internals/errors/borrow.py`), rendered as:

```
error [CE2411]: cannot consume 'copied': another owner keeps this value.
  |     sink(copied)
  `          ---+---
  = note: 'copied' borrows here, and the owner keeps the value
    demo.sushi:8:5
    |     let Own@(i32) copied = outer.get()
    `     ^
  = help: clone it to take an independent value: `copied.clone()`
```

It is a **relational** error, so it carries a second location per the tier-3 rule in `CLAUDE.md`:
the use, and the binding site it borrows from (or the owner's declaration, for a direct read like
`h.inner`). Rendering it with one location is a bug.

**The help names only an escape that compiles** (`escape_help`, `passes/borrow/diagnostics.py`).
A type that declares or holds a resource has no clone ([CE2431](../error-catalog.md#ce2431)), so
its second owner is `.share()`, when the type has a `share` with no argument that answers the same
type. A type parameter has a clone only when a constraint promises `Clone`
([CE4018](../error-catalog.md#ce4018)), so the help names that constraint. A `nom` parameter is no
escape for a write through a pattern binding. The help of a refused write follows the same rule.

**Mutating through a binding needs no new code for the `peek`/`poke`-parameter case.** A
reference parameter is read-only/exclusive per the ordinary borrow rules, so a write through a
`peek` one is **[CE2408](../error-catalog.md#ce2408)** ("cannot modify through peek reference"). The rule is total: the same
three write shapes [CE2414](../error-catalog.md#ce2414) rejects for a binding — a mutating method on or under it, a field
assignment, and a `poke` borrow of it — are rejected for a `peek` reference, and so is a rebind.
One helper, four call sites, keyed on the `mutates` column of `borrow/methods.py:METHOD_EFFECTS`
so the method list is never copied. A *bound* borrow
(a `let` reading through an owner, §8) gets its own diagnostic instead — **[CE2412](../error-catalog.md#ce2412)**, "cannot mutate
the owner while this binding borrows from it" — because the thing being protected is not the
binding's own mutability but the owner changing out from under it.

## 5. The seam

The seam is ONE decision for each consuming use, made in the borrow pass on SHIR:

1. The pass knows where the value came from (its `Provenance`: the scopes and the borrow state
   are there) and the type at the position. It asks `classify(provenance, type_class)` once.
2. One function of the pass writes the answer, an `Ownership`, as the row of the consuming use in
   `OwnershipResults` (`docs/design/ir.md` 7.9). The pass refuses REJECT with its diagnostic
   ([CE2411](../error-catalog.md#ce2411) for a borrow of an owning value). When it ends a body with
   no error, it checks that each consuming use has a row (`check_ownership`): a missing row is the
   internal error [CE0157](../error-catalog.md#ce0157).
3. SHIR-to-SLIR lowering reads the row: MOVE gives a `Move` operand and the source is dead after
   it, ADOPT and a plain value give a `Copy`. Drop placement (`semantics/slir/drops.py`, ir.md 8.10)
   places every drop from the same facts.
4. The emitter of a `SlirFunction` decides nothing: a `Move` is a load, and a `Drop` goes through
   the one destroy seam (`emit_value_destructor`).

`copy_out` (`sushi_lang/backend/ownership.py`) is the one place outside the clone engine that
reaches `emit_value_clone`: a family that hands out an independent copy of a value that a
container still owns calls it (`tests/unit/test_clone_entry_is_copy_out.py`).

**A conditional move carries a runtime drop flag.** "Mark the source moved" is a
compile-time fact, but a move inside an if arm, a match arm, or a loop body does not dominate the
owner's scope exit: on the paths that skip the move, a static skip would leak the value. The borrow pass
gives no error for a use after a move: it writes the `Ownership` of each consuming use. SHIR-to-SLIR lowering
tracks the state of each owning local from the `move` rows, and where two paths that meet at a
join give a local two states, it gives the local an `i1` drop flag (`DropPlacement.join`,
ir.md 8.10, rule 4) — set live at declaration (again on every loop iteration and at a rebind),
cleared at each move site — and the drop of a flagged local is `DropIfSet`. A local moved in
each arm of an `if` is moved on every path and gets no drop; the gate
`tests/memory/conditional_moves/` holds the leak batch.

### 5.1 The decision is computed in semantics, not in the backend

This is what makes it a *single* authority rather than a backend-local one. The borrow pass has the
scopes, the types and the borrow state, so it *knows* that a match binding is a binding and where a
value came from. A cleanup-registry lookup ("is this name registered for cleanup?") is not a proxy
for "is this a borrow of something still live?": the two diverge for a pattern binding. So the
backend keeps no move state and no cleanup registry at all.

The borrow checker uses the answer to decide whether the source is moved (and therefore whether a
later use is [CE2405](../error-catalog.md#ce2405), or — for a `let` — whether the binding borrows
instead, §8), and lowering uses the same row to decide the operand. One row, two readers: they
cannot disagree. So `l.push(a)` moves `a`, a later use of `a` is
[CE2405](../error-catalog.md#ce2405), and a `foreach` binding is a typed binding with a real
`Provenance` (§8.1), so a consuming use of it is [CE2411](../error-catalog.md#ce2411) at the
correct span.

### 5.2 Nothing may bypass the seam

A shared helper that callers may decline to call is not an authority. One function of the borrow
pass writes the row of a consuming use, and it writes what `classify()` answers; the pass checks
the table when it ends a body; and one module of lowering builds a `Drop` or a `DropIfSet`. The
gates are `tests/unit/test_consuming_use_coverage.py` and
`tests/unit/test_slir_drop_placement_is_one.py`. The dispatch of the borrow pass is total over
the SHIR statement and expression unions (`tests/unit/test_borrow_dispatch_is_total.py`), and a
class with no arm is an internal error at the span of the node (docs/design/ir.md 7.9).

## 6. Collapsing the predicate

One function, `owns_resource` (`sushi_lang/semantics/typesys.py`), answers "does this type own a
resource?" for semantics, the borrow checker and the backend alike (the backend's `needs_cleanup`
is the same rule with the tables supplied, §4.1). Two consequences:

- The closure environment destructor's field set and the capture's move decision cannot
  disagree, because both read `owns_resource`.
- `owns_resource` names `HashMap` explicitly (`GenericTypeRef.base_name` in the container bases,
  and `generic_base_of(ty)` on a monomorphized `StructType`, which reads `generic_base` and never
  the name). It does not infer ownership from the placeholder `buckets: i32[]` field.

## 7. Pairing clone with destruction

`sushi_lang/backend/lifecycle.py` holds one handler table per composite type kind (dynamic
array, fixed array, struct, enum), each registering a `destroy` emitter
(`sushi_lang/backend/destructors.py`) and a `clone` emitter (`sushi_lang/backend/expressions/memory.py`)
under one shared identity key (`composite_type_key`) and one shared symbol mangler
(`lifecycle_symbol`). A kind with one half and not the other is a loud `KeyError` at dispatch, and
`tests/unit/test_lifecycle_handlers.py` asserts totality statically.

A self-referential type's out-of-line clone and destructor bodies must swap **both**
`codegen.builder` and `codegen.func`, and `get_or_emit_lifecycle_func` is the one place that does
it for both halves, so they cannot drift apart.

**When clone runs.** The compiler never invokes `emit_value_clone` automatically at a consuming
use — only an explicit `.clone()` call and a small number of reader positions that need an
independent copy (`copy_out`, §5) reach it. "Pairing clone with destruction" is therefore about
**every clone the compiler can emit** staying the exact structural inverse of the matching
destructor.

A missing clone arm is a missing method on a handler, not a silently-skipped
`isinstance` branch.

A site that asks "is this an `Own`, a `List` or a `HashMap`?" asks `generic_base_of` /
`is_instance_of` (`semantics/type_predicates.py`), not the interned name.

## 8. Decided: a binding is a read-only borrow

**A `match` payload binding and a `foreach` loop binding are read-only borrows of storage their
scrutinee or container still owns.** Reads are free and copy nothing. Writing through one is
**[CE2414](../error-catalog.md#ce2414)** — a mutating method, a field assignment, and a `poke` borrow of the binding are all
rejected (the compiled binding is a private copy, so such a write could never reach the
owner). A rebind of the binding ITSELF (`n := 99`) is **[CE2414](../error-catalog.md#ce2414)** too: the compiled copy is
shallow, so the store frees a payload the scrutinee still owns. Rust's `Some(mut n) => n = 99`
is not a model here: Rust's binding either moves the payload out or is a reference, and Sushi's
bare binding is neither. The mode
is the answer here as it is for every other write: `poke` to reach the owner, `nom` to take
the payload. Consuming a binding whose type owns heap is **[CE2411](../error-catalog.md#ce2411)**, with `.clone()` as the
escape.

### 8.1 How the binding is typed

The borrow pass gives each `match` binding (`bindings.declare_bare_binders`,
`references.declare_reference_binders`) the type that the typecheck pass resolved for its
local, and the `foreach` binding is stamped from
the container's element type, so `owns_resource` has a type to answer on. A write through a
binding is **[CE2414](../error-catalog.md#ce2414)**, and a consuming use of an owning binding is **[CE2411](../error-catalog.md#ce2411)**.

### 8.2 Why, from precedent

| language | binding is | mutate through it | take ownership out |
|---|---|---|---|
| **Rust** | chosen by the scrutinee form — `match x` moves, `match &x` borrows, `match &mut x` borrows mutably (RFC 2005 match ergonomics) | yes, via `&mut` | yes, via `match x`; partially moves the scrutinee |
| **Zig** | copy; `\|*item\|` gives a pointer | only with the explicit `*` | n/a |
| **C#** | copy, and **readonly** — assigning a `foreach` variable is compile error CS1656 | no; `foreach (ref var x in span)` was added later as an opt-in | n/a |
| **Swift** | copy (value semantics + COW); `borrowing` / `consuming` made explicit for `~Copyable` types | local only, discarded | explicit `consuming` |
| **Go** | copy | local only, **silently discarded** | n/a |
| **OCaml / Haskell** | immutable binding | impossible by construction | n/a |

Two things fall out.

**No language chooses a binding that looks mutable, is a copy, and discards the write.** Every
language that copies either makes the binding immutable (C#, the ML family) or has value semantics so the copy is what the user already
expects (Swift, Go). A binding that *looks* mutable, *is* a copy, and silently discards the write is
the one combination no design picked. Go is closest, and its loop-variable semantics were considered
enough of a footgun to change scoping in 1.22.

**Every language that lets you mutate through the binding makes you ask for it** — Rust's `&mut`,
Zig's `*`, C#'s `ref`. None makes it the silent default, because it is an aliasing hazard.

C# is the closest precedent for the choice made here: a mainstream language that hit this exact
problem, made the binding read-only with a compile error on mutation, and added the mutable opt-in
later, only where it was demonstrably needed.

### 8.3 What the rule rejects

Only `(BORROWED, MOVE)` is affected. Reads, plain bindings and unmarked arguments are not:

```sushi
foreach(i in 0..10):              # PLAIN                -- unaffected
foreach(n in numbers.iter()):     # i32, PLAIN           -- unaffected
match name_opt:
    Maybe.Some(s) -> println(s)   # reading s is free    -- unaffected
```

A `string` payload is MOVE, but `println(s)` is not a consuming use, and `take(s)` is fine too,
because an unmarked parameter is a borrow. Only a consuming position rejects the binding:
`take(nom s)` where `take` declares `nom string s` is **[CE2411](../error-catalog.md#ce2411)**, escaped with
`take(nom s.clone())`.

### 8.4 Mutable and reference bindings

**How to opt into a mutable binding.** The spelling is the binding site, with Sushi's own vocabulary:
`foreach(poke r in rows.iter())`, `Own(poke x)`, and a top-level match binding
`Shape.Poly(poke p)` bind a POINTER into the owner's storage, so a write through the
binding reaches the owner in place; `peek` is the copy-free read-only twin, and value and
reference bindings mix in one pattern. The binding registers with its full `ReferenceType`,
which wires in every existing rule by construction: a write through `peek` is [CE2408](../error-catalog.md#ce2408), a
consuming use is [CE2411](../error-catalog.md#ce2411), and the owner is FROZEN for the binding's scope ([CE2412](../error-catalog.md#ce2412)) exactly
like a `let`-borrow's — including the tag-change hazard (rebinding the scrutinee under a
live payload borrow, Rust's E0506). The match half rests on the enum layout
(`{i32 tag, [K x i64] data}`, naturally aligned payload offsets from one authority), which
makes an interior payload pointer safe to hand out.
Fences: an iterable whose items have no address (a range, `.entries()`) is **[CE2423](../error-catalog.md#ce2423)**; a
`poke` binding out of a `peek` owner is [CE2408](../error-catalog.md#ce2408); out of a constant is [CE2400](../error-catalog.md#ce2400); a scrutinee
that is neither a place nor a temporary the match owns is [CE2404](../error-catalog.md#ce2404) (a `poke` binding into a
temporary scrutinee is legal: the match owns the temporary); and a reference binding in a NESTED pattern
is **[CE2424](../error-catalog.md#ce2424)** — nested extraction walks through temporary copies, so a pointer into one is
a silently lost write. Rust's scrutinee-side spelling (`match &mut x`) stays
foreclosed-by-none but unimplemented.

A pattern binding and a `let x = s.field` binding are borrows by PROVENANCE: each declares an
ordinary value type `T`, both reject a consuming use with [CE2411](../error-catalog.md#ce2411), and both escape with `.clone()`
— which is what Rust requires (`match &x { Some(v) => take(v.clone()) }`). `let peek T x = <place>`
and `let poke T x = <place>` are the reference-typed form: a checked, block-scoped POINTER binding
with the mode on the declaration, and the zero-copy mutation path into an `Own@(T)` payload
(`docs/design/borrowing.md` mechanism 3b).

## 8.5 Where a reference type may appear (decided, R4)

The grammar's `?type` rule is recursive and universal, so `peek T` / `poke T` parses in EVERY
type position. Semantics defines **three**, and rejects the other positions at the declaration until
each is designed. A borrow is a promise about a lifetime, and every rejected position is one where
nothing relates the borrow to the value it names.

| position | status | code |
|---|---|---|
| function parameter — `fn f(peek T x)` | **supported** — the position the whole subsystem is built for | — |
| parameter inside a function type — `fn(peek i32) -> i32`, and the lambda `\|peek i32 x\|` that satisfies it | **supported** | — |
| `let` binding — `let poke T x = <place>` / `let peek T x = <place>` | **supported** — a block-scoped borrow binding; `borrowing.md` mechanism 3b | — |
| struct field | rejected | [CE2415](../error-catalog.md#ce2415) |
| enum variant payload | rejected | [CE2416](../error-catalog.md#ce2416) |
| return type | rejected | [CE2417](../error-catalog.md#ce2417) |
| nested reference — `peek peek T` | rejected | [CE2418](../error-catalog.md#ce2418) |
| generic type argument — `List@(peek T)` | rejected | [CE2419](../error-catalog.md#ce2419) |
| extension / perk-impl target — `extend peek T` | rejected | [CE2420](../error-catalog.md#ce2420) |
| FFI signature | rejected | [CE5003](../error-catalog.md#ce5003) |
| variadic element — `...peek T` | rejected | [CE0114](../error-catalog.md#ce0114) |

Three notes on the shape of this, because each was a decision rather than a detail:

- **One walk, six sites.** `contains_reference` (`semantics/type_predicates.py`) is the single
  question; the six emits live at the collect/validate sites, which is the convention the `ptr`
  gates already follow (the predicate module stays free of the reporter). **The function-type
  carve-out is load-bearing**: the walk does not descend into `FunctionType.param_types`, because
  a borrow parameter inside a function type is the supported position wherever that function type
  appears — as a struct field, as a generic argument, anywhere. It DOES reject a reference in a
  function type's RETURN, by the same reasoning as [CE2417](../error-catalog.md#ce2417).
- **Six codes, not one parameterized code.** Each position has its own rationale and its own way
  out, which is what the registry's long-form text carries, and each will be lifted separately as
  its feature is designed — a shared code could only be retired all at once. Precedents: foreign
  `ptr` ([CE5002](../error-catalog.md#ce5002)/5008/5009/5012) and the variadic marker ([CE0114](../error-catalog.md#ce0114)/0115/0116).
- **No `Maybe`/`Result` exemption on [CE2419](../error-catalog.md#ce2419)**, unlike the `ptr` twin [CE5012](../error-catalog.md#ce5012). `Maybe@(peek T)` and
  `Result@(peek T, E)` are how a returned borrow would escape into a `match`, so exempting
  them would leave open the hole [CE2417](../error-catalog.md#ce2417) closes.

Rejecting a position is reported and then **kept** where the declaration is a table entry (a
struct field, an enum payload): dropping it would be error recovery that reports a spurious arity
error at every construction of the type. The report already stops the compile before codegen,
which is what the internal errors needed protecting from.

## 8.6 Method receivers and method parameters

> **The parameter modes are in `docs/design/borrow-model.md`.** An unmarked parameter
> is a borrow in every kind of callable, and a consume is spelled `nom` at both ends. Read
> that document for what the modes are. This section states what a borrow parameter may not
> do, and that applies to the parameters of every callable, `self` included: a write through
> one is [CE2421](../error-catalog.md#ce2421) (the receiver) or [CE2422](../error-catalog.md#ce2422) (any other parameter), and consuming one is [CE2411](../error-catalog.md#ce2411)
> with `.clone()` as the escape.

**A borrow parameter is enforced in both directions.** A parameter is materialized as a private
SHALLOW copy, so the two things a borrow must not do would both corrupt memory:

- **Writing through one.** A write would be lost, or would free an owning field that the caller
  still holds. A write is **[CE2421](../error-catalog.md#ce2421)** for the receiver and **[CE2422](../error-catalog.md#ce2422)** for any other borrow
  parameter, with the same relational rendering [CE2414](../error-catalog.md#ce2414) uses, and the same three shapes [CE2414](../error-catalog.md#ce2414)
  rejects: a mutating method under it (`self.items.push(9)`), a field assignment, and a `poke`
  borrow of it.
- **Handing one to a position that takes ownership.** The value would get a second owner, and
  both would free it. `return self`, `eat(nom self)`, `sink.push(self)` and the same three for
  an explicit parameter are **[CE2411](../error-catalog.md#ce2411)**, with no per-sink work: the parameter's provenance is
  BORROWED, and the (BORROWED, MOVE) cell says REJECT.

**There is no `string` carve-out (ruled 2026-08-15).** A `string` parameter is a borrow like
every other owning type, and every consuming use of one is **[CE2411](../error-catalog.md#ce2411)**. A returned `string` self
would be a non-owning VIEW of the receiver's buffer, and nothing relates the view's lifetime to
the receiver's, so the `Display` idiom is spelled `return self.clone()`:

```sushi
extend string say_it() string:
    return self.clone()            # `return self` is CE2411

fn make_tag() string:
    let string s = "tag-{1}"
    return s.say_it()
```

A method body can never free the caller's buffer: a borrowed receiver or parameter is never
dropped, because SLIR gives no `Drop` to a `Guaranteed`, an `InGuaranteed` or an `Inout`
parameter (`docs/design/ir.md` 8.10, rule 5). A `Guaranteed` `string` keeps the `owned` bit of
the caller's value (`ir.md` 8.3), and no consuming use of it compiles. `.clone()` on a `string` copies unconditionally, a view included;
the destructor keeps its owned-bit guard. So `.clone()` is always a deep copy.

The mutable receiver is spelled **`poke self`**, an opt-in first parameter carrying the borrow
vocabulary the language already has —

```sushi
extend Counter bump(poke self) ~:
    self.n := self.n + 1
    return ~
```

— the receiver arrives by POINTER, so the write reaches the caller's value and an owning
field's old buffer is freed exactly once. It inherits the write gates at the call site,
because a `poke self` call IS a write to the receiver root: through a `peek` parameter
it is [CE2408](../error-catalog.md#ce2408), on a binding [CE2414](../error-catalog.md#ce2414), on a temporary [CE2404](../error-catalog.md#ce2404), on a constant [CE2400](../error-catalog.md#ce2400).
`peek self` states the read-only default explicitly; a perk declares the mode in its
signature and the impl must match ([CE4004](../error-catalog.md#ce4004)); the receiver stays a borrow for consuming
purposes ([CE2411](../error-catalog.md#ce2411), `.clone()` escapes); and the parameter is [CE2425](../error-catalog.md#ce2425) anywhere but first in
an extension/perk method.

**Reads are unaffected.** A field read, a read-only method under the receiver, `.clone()` of
an owning field, and `.clone()` of the whole receiver are all legal — the last is the escape
[CE2411](../error-catalog.md#ce2411) names. `peek self` and `peek self.field` work. A PLAIN parameter — an i32, a struct of
primitives — is never affected in either direction: it copies, and (BORROWED, PLAIN) adopts.

**Four read-only receivers, one gate.** A `match`/`foreach` binding ([CE2414](../error-catalog.md#ce2414)), a `peek`
reference ([CE2408](../error-catalog.md#ce2408)), the method receiver ([CE2421](../error-catalog.md#ce2421)) and a by-value parameter ([CE2422](../error-catalog.md#ce2422))
are the same rule with four rationales: a write through any of them cannot reach the value
it appears to write. The checker holds them as a TABLE of kinds behind one dispatcher
(`reject_readonly_write`, `passes/borrow/writes.py`), called from the four write sites, so a
fifth kind is one row rather than a fifth walk; `tests/unit/test_readonly_receiver_matrix.py`
fails if a kind in the table has no code. The codes stay separate for the reason the six
position codes do (§8.5): each carries its own escape. Here the escapes are what separate the
last two — a by-value parameter is redeclared `poke T`, and a receiver `poke self`.

The mechanisms themselves — the six ways a borrow is created, their extents, and the gate
that backs each rule — are `docs/design/borrowing.md`.

## 8.7 The end of a value: `destroy`

`P.destroy()` ends the value of the place `P`: a local, a field, a tuple element, a field of
`self`, the payload that a `poke` binder names, or the place that a `let poke` names.

- **A use after it is [CE2406](../error-catalog.md#ce2406).** A use is a use of `P`, of a part
  of `P`, or of a value that holds `P` (`f(w)`, a clone, a move, a `match`, a `poke self`
  call after `w.o.destroy()`): the reader can read the destroyed part. A second `destroy` is a
  use. A part that does not overlap `P` stays valid.
- **A new value ends the rule.** A rebind of `P`, or of a value that holds `P`, makes it valid.
  A `destroy` on one path counts after the join, and one in a loop counts in the next round.
- **The `next()` of a `foreach` is called in a loop.** So a `next()` that destroys a part of its
  iterator is refused at the `foreach`, also when it does so only in the round that answers
  `Maybe.None()`: the check does not read that no round comes after the `None`. The way out is
  to leave the part to the scope exit of the iterator, which frees it, or to give the part a new
  value.
- **A `drop()` is a use.** The scope exit of a value runs the `drop()` of its type and of each
  part that implements `Drop`, and that body can read the destroyed part. So the `destroy` of
  a part of such a value is CE2406, unless the part gets a new value first. The drop of any
  other value is no use: the storage of a destroyed part holds nothing.
- **Four kinds of place have no `destroy`: [CE2450](../error-catalog.md#ce2450).** The compiler
  cannot follow them to the end of their life. An element of a container (the index is not
  always known), a value that a lambda captured (its next call reads the value), a part
  of a unit `var` (each function can read it), and a part of the state of an `Iterator.new` that
  its `next()` destroys (the next round reads it). A write into the place destroys the old
  value, and `match xs.pop():` gives an element that its arm can destroy
  (`Maybe.Some(nom x) -> x.destroy()`).
- **A callee destroys for its caller.** A function that destroys a `poke` parameter, `poke self`
  or a part of one, and that gives the place no new value before it returns, destroys the place
  of the argument. The form of the callee changes nothing: free, generic, extension, static,
  perk, a call in a call. A function that destroys nothing gives no error, whatever the names of
  other functions are. The body decides, and not the name: a method of the program named
  `destroy` ends only what its body destroys.
- **A call through a function value takes the union of the possible targets.** It destroys what
  one function destroys whose value the program takes at that type.
- **In a template, the copies decide.** The template does not know the target of a method that a
  constraint gives (the `Self` of a default body is such a constraint), of a function value, of
  the `next()` of a generic type or of a `drop()` of its type argument. So the check of the
  template gives no error for it. Each copy knows the target, and an unsafe copy is refused, with
  a note at the call that asked for it. A safe copy of the same template stays legal.

## 9. Invariants

**Table completeness.** Each consuming use of a body has its `Ownership` row when the borrow pass
ends the body with no error. A missing row is **[CE0157](../error-catalog.md#ce0157)** (internal),
so a gap surfaces loudly and never silently misclassifies.

**`RETURN` and `CAPTURE` need per-use behaviour** beyond the plain table. A `RETURN` is a `Move`
into the return slot `_0`, and drop placement drops the other locals after it (ir.md 8.10); it
needs no new table cell. `CAPTURE` reads its `Provenance` off a `Param`, not an `Expr`
(`Lambda.captures` is a list of `Param`, not a list of expressions) — a plumbing difference, not a
rule difference; `classify` answers it exactly like every other use.

**The seam is not a cleanup-registry lookup.** The row comes from `Provenance` and the type class
alone, and no registry exists to ask. `resolver_for` (`backend/ownership.py`) resolves an
`UnknownType` name to its struct or enum table entry before a type class is read — a type lookup,
not an ownership-registry lookup.
