# UFCS combinators — extension methods with an error channel and method-level type parameters

Status: SHIPPED. This is the decision record. The seven rulings here are David's and are
settled. A channel body spells its success (#848).

The combinators are bare (`docs/design/error-channel.md`). `map`, `filter`, `fold` and
`compose` take bare functions and yield the value, so a call needs no `??`. Ruling 1 (the
channel is opt-in) is the rule for EVERY callable: a free function, an extension or perk
method, a lambda and a function type.

The headline: the `<collections/iter>` combinators exist in method form, written in
Sushi, shipped in the stdlib, on a general language feature users can also write:

```sushi
extend@(T) List@(T) mapv@(U)(fn(T) -> U f) List@(U):
    let List@(U) out = List.new()
    foreach(x in self.iter()):
        out.push(f(x))
    return out              # bare: no `| E`, so the body returns the value
```

Call site: `xs.mapv(|i32 x| x * 2)`. Targets: `List@(T)` and `T[]`. The free
functions stay.

Since #1228 the logic of the filtering methods lives in ONE place, the lazy adapters of
`Iterator@(T)` (`docs/design/iteration.md`), which are compiler code. `filter`, `fold` and
`partition` are one-line forwarders over them, with the same signature and the same
promise:

```sushi
public extend@(T: Clone) T[] filter(fn(T) -> bool pred) List@(T):
    return self.iter().filter(nom pred.clone()).clone_each().collect()
```

The adapter takes its function with `nom`, and the eager method borrows its `f`, so the
forwarder gives a clone. `filter`, `enumerate`, `zip` and `partition` keep their
`T: Clone` bound and clone the items before the list keeps them: in the template `T` is
opaque and may own, and `collect` refuses a borrowed item of an owning type (CE2129).

`map`, `enumerate` and `zip` know the length of the result before they start (`zip`
takes the shorter length). Each of them is a direct loop that fills a list made with
`List.with_capacity(n)`, so the list does not grow and `f` is not cloned. `map` calls `f`
once for each element, in order, as the adapter does. Each method has one body, on `T[]`. A
`List@(T)` receiver is lent to it as a `T[]` (`slices.md` 3.4).

A bare combinator is correct here because it is total over its inputs: it cannot fail
unless its function argument fails, and a bare function argument cannot. A bare function
is the exception, not the default style. Write a channel (`| E`) for a function that does
I/O, parses, allocates on a size it is given, or can gain a failure later. A public
function keeps a channel when there is any doubt, because a channel added later changes
the signature and breaks every caller. The compiler does not
enforce this. `docs/design/error-channel.md` carries the rule.

## The concept

The error channel follows the SIGNATURE, not the KIND of callable: a method that
declares `| E` has it, a method that does not stays bare. That matches the
parameter-mode philosophy — marked at both ends: `| E` at the declaration, `??` at the
call. It also removes a built-in privilege: the built-in methods return
`Result`/`Maybe` (`arr.get(i)`, `xs.pop()`), and a user method can do the same.

## The rulings

### 1. Error channel: opt-in and explicit

The default is the bare return. Only a method that declares `| E` gets the Result
ABI, `??` in the body, and the channel at the call. A bare-return extension refuses `??`
([CE0131](../error-catalog.md#ce0131)) and the Result constructors ([CE2091](../error-catalog.md#ce2091)).

This ruling holds for every callable. A free function, a
lambda and a function type have a channel only when they write `| E` (or an explicit
`Result@(T, E)`). There is no default error type.

### 2. Name claim: accepted

A stdlib extension is an ordinary extension. The resolution ladder — built-in > perk >
extension — is untouched. A user extension named `map` on another type coexists.

The visibility half of this ruling is replaced by `extension-visibility.md` (ruled
2026-10-10, built under epic #1251). A stdlib method on a built-in type, `map` on `T[]` and `List@(T)` included, is
visible in every unit with no import. A user extension of the same name on the same type is
an error at its declaration (`extension-visibility.md` C2).

### 3. Arrays: the element position binds

A name in the element position of an array target that the `extend@(...)` list declares
binds a type parameter: `extend@(T) T[]` applies to every element type
(`method-resolution.md`, ruling #1442; a bound goes in the list, `extend@(T: Clone) T[]`). A declared or built-in name is
concrete: `extend i32[]`, `extend Crate[]`. Anything else in that position — a generic
instantiation, a nested array — is [CE2101](../error-catalog.md#ce2101). A nested array as the element of a dynamic
array target (`extend T[][]`, `extend i32[][]`, `extend i32[3][]`) is refused because
`extend@(T) T[]` already covers it: `T` binds the inner array type, `i32[]` for an `i32[][]`
receiver and `i32[3]` for an `i32[3][]` one.

### 4. Scope: List and T[]; HashMap later

The stdlib method form ships on `T[]` in `<collections/iter>`, and a `List@(T)` reaches it
through the lend (`slices.md` 3.4). A HashMap
module comes later, separately.

### 5. Chain semantics (the matrix)

A channel method stops the chain until it is handled; `??` re-enables it; methods ON
the wrapper stay legal; `??` on a bare method is an error:

| chain | verdict |
|---|---|
| `b.is_true().is_false()` | [CE2515](../error-catalog.md#ce2515) — the channel is unhandled |
| `b.is_true()??.is_false()` | compiles |
| `b.is_false().is_true()` | compiles — bare chains freely |
| `b.is_false()??.is_true()` | [CE2507](../error-catalog.md#ce2507) — `??` on a bare bool |
| `b.is_true().realise(false).is_false()` | compiles — `.realise` answers from the wrapper |

[CE2515](../error-catalog.md#ce2515) is a RESOLUTION FALLBACK, not a receiver-kind ban. Resolution runs first: a
method found on the Result/Maybe enum itself is legal. [CE2515](../error-catalog.md#ce2515) fires only when the
method is missing there but present on the payload type — which is what tells an
unhandled channel from a typo. The diagnostic is relational (it names the missing
method and the call that returned the wrapper) and its help spells the fix. It covers a
`Result` AND a `Maybe` receiver, each found by type identity and never by the names of its
variants: a `Maybe@(T)` is also more than the bare `T`, so `xs.find(p).len()` is the same
[CE2515](../error-catalog.md#ce2515). For a `Result` the help spells `??`; for a `Maybe` it spells `.or_err(nom e)??`,
because `??` takes a `Result` only (section 7).

### 6. Return form in a channel body: both constructors are spelled

The compiler does not wrap a value automatically. A
channel body has the free function's rule and the free function's code:

- the success is `return Result.Ok(x)`, and a `~` success is `return Result.Ok(~)`;
- the failure is `return Result.Err(e)`;
- a bare `return x` (and a bare `return ~`) in a channel body is [CE2030](../error-catalog.md#ce2030), the code a free
  function hears for the same fault.

A BARE body (no `| E`) returns the value itself and refuses both constructors ([CE2091](../error-catalog.md#ce2091)).
`main` is bare, so a `??` in it is [CE0131](../error-catalog.md#ce0131).

The reason: a silent wrap is a value the source did not write. A channel method and a
free function that answer the same Result would then spell it two ways.

### 7. `??` takes a Result only; a Maybe writes its error with `or_err`

This section first said that `??` on a `Maybe` converts absence into a payload-free
`Result.Err`. That rule is retired (ruling C8 of `error-conversion.md`, #1168): the `Err`
was built from no value, so the caller read an error that the program never made, and the
answer changed with `--opt`. Maybe is data and Result is the channel, as before, but the
conversion from one to the other is now written at the site: `m.or_err(nom e)??`. `??` on
a `Maybe` is [CE2507](../error-catalog.md#ce2507), and its help names `or_err`. `or_err` and `map_err` are built-in
methods with a method-level type parameter (`error-conversion.md` sections 4, 5 and 8.3).

## Identity and the symbol

Two different solved `U`s on one receiver are two methods, so the symbol carries three
parts: the receiver, the method name, and the method-level type arguments. ONE helper —
`extension_symbol(receiver_display, method, margs)` in
`semantics/generics/name_mangling.py` — answers for all three consumers: the
declaration (`extension_decl_symbol`, `semantics/generics/name_mangling.py`, read by the
declaration table, `semantics/decl_table.py`), the call site (the `Direct` callee of a SLIR
`Call`, whose symbol SLIR lowering makes from the row of the call), and the dedup of the
copies. The
`__{margs}` suffix appears only when method-level arguments exist, so an extension
with no method-level type parameter keeps its plain symbol. An array receiver folds to
`arr__<element>`, because `[]` is not a symbol character.

There is NO third dimension in the ExtensionTable: resolution answers from the
template plus unification, and concrete per-margs copies exist only as ExtendDef nodes
in `monomorphized_extensions`, deduped by a worklist keyed `(receiver, method, margs)`.

## The home unit of a copy

Every copy of a generic-target or method-generic extension has ONE home: the unit that
declared its template (`ExtendDef.home_unit`, set from `GenericExtensionMethod.unit_name`
when the copy is cut). A copy of a perk implementation on a generic target follows
the same rule, and so does a generic function instance (`synthesis.py`). A template whose
unit is not in the build goes to the entry unit. The rule has three consequences:

- **The check.** The copy is checked with the passes of its home unit: the unit name and
  the namespace table of that unit. A private function of that unit and a name behind a
  `use ... as` alias mean in the copy what they mean in the template. The type
  ARGUMENTS were written at the call site and checked there, so the copy names nothing:
  a home unit that cannot write `Crate` still holds the copy for `List@(Crate)`
  (`in_synthesized_body`, for the extension and the perk copy alike).
- **The emission.** Every module declares the copy; the module of its home unit alone
  defines it, with that unit as the emitting unit. One definition is one symbol, so
  there is no duplicate-symbol link failure, and a private name of the template's unit
  is declared where the copy is defined.
- **The cache.** The home unit's object holds copies that other units ask for, for types
  that other units declare. Its key covers the signature and the body of each copy it
  holds, and the interface of every unit of the program (`compiler/fingerprint.py`), so
  a layout change of a type argument in a unit the home does not import rebuilds it.
  A body-only edit elsewhere changes no interface and rebuilds nothing.

## Call-site-driven monomorphization

**A generic-target extension copy is cut at the call too.** `extend@(T) Box@(T) m()`, a static,
and a concrete-argument target (`extend Box@(i32) m()`) get a copy only when a call reaches
the method: one copy for each instance, method and declaring unit, the same mechanism as an
array template and a method-generic. A method that no call reaches is not checked as a copy
and is not emitted. An own template wins, also when its target bound fails for the
instance: the call is CE4006, as for `T[]`.

An array template's element and a method-generic's solved arguments exist only at the
call (a generic-target copy is cut there too), so the typecheck pass queues instantiations while it resolves calls, and the
analyzer monomorphizes and checks the copies in a bounded fixpoint round after the
per-unit loop (checking one copy can resolve a call that queues another). A solved
argument can name a type instantiation NOTHING else in the program names
(`List@(bool)`), and the copy is created after `resolve`, `finite-types` and `derive`
have run — so the analyzer installs a late interner on the tables: the new types are
monomorphized, resolved and derived at resolution time, and again for the copies'
bodies in the drain.

Inference is call-site-only: there is no `@(...)` slot on a method call. Two shapes
cannot be solved, and the help of [CE2063](../error-catalog.md#ce2063) names the one that applies. The bare-param
lambda (`|x| ...` has no type of its own): annotate the parameter, or pass a named
function. A method-level parameter that no parameter type holds: no argument can solve
it. Each argument type is resolved recursively before the solve, so an annotated
`|P p|`, a `|P[2] a|` or a named `fn tenx(P p) i32` over a struct or an enum `P` solves
as `|i32 x|` does (#1135). A method-level name that repeats a receiver-target parameter
is [CE2064](../error-catalog.md#ce2064).

## Extension visibility

This section first stated an asymmetry: extensions were program-wide and unit-blind, so
ONE unit's `use <collections/iter>` made `.map()` callable in every unit, and a module
could not keep a private helper extension. That rule is replaced by
`extension-visibility.md` (ruled 2026-10-10, built under epic #1251):

- a stdlib method on a built-in type (`.map()`, `.filter()` and `.fold()` on `T[]` and
  `List@(T)` included) is visible in every unit, with no import;
- `use <collections/iter>` brings the free functions of the module, and no method;
- a user extension is private unless it is marked `public`, and a public extension on a type
  that its unit does not declare is visible only where that unit is imported.

## The footgun audit

Every unhandled-Result position has a gate:

| position | gate |
|---|---|
| assignment (`let i32 x = f()`) | [CE2505](../error-catalog.md#ce2505) |
| chaining (`xs.map(f).filter(p)`) | [CE2515](../error-catalog.md#ce2515) |
| an `if` condition | [CE2516](../error-catalog.md#ce2516) |
| an argument | [CE2006](../error-catalog.md#ce2006) |
| a discarded statement | [CW2001](../error-catalog.md#cw2001) |
| `??` on a bare method | [CE2507](../error-catalog.md#ce2507) |

## Scope, and what is parked

**Owned elements**: every combinator is general over the element type. `filter` clones
each kept element, and `fold` clones `init` once, so an owning accumulator works too.

**Lazy chains**: an eager method builds a whole `List`, so a chain of three eager calls
allocates three collections. The lazy form is a chain of adapters on `Iterator@(T)`
(`xs.iter().filter(nom p).map(nom f).collect()`), which walks its source one time and
allocates one result (#1228, `docs/design/iteration.md`).

**Parked open questions**, recorded and not expanded here:

- **(a) A bare free function — SHIPPED.** A function chooses its channel as a method
  does: a function without `| E` is bare (`docs/design/error-channel.md`).
- **(b) The perk-method channel — SHIPPED.** A perk method declares `| E` exactly as an
  extension method does. The contract and the implementation
  declare it in the same shape and must agree, and [CE0133](../error-catalog.md#ce0133) is the relational
  diagnostic that says so: the primary at the implementation, a note at the contract
  method. `_validate_method_body` reads the channel, and the backend emits every perk
  method through the extension path.
- **(c) Extension visibility — SHIPPED.** An extension takes a `public` marker, and private
  is the default (`extension-visibility.md`). The combinators of `<collections/iter>` are
  `public extend`, so they are visible in every unit (R1).

**HashMap combinators** come later, in a separate module (ruling 4).
