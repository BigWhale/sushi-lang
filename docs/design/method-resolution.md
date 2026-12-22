# Method resolution

How `x.method(args)` is resolved, in what order, and why a user extension method can never
displace a built-in one.

Status: **decided**. The rule is enforced by [`CE2097`](../error-catalog.md#ce2097).

## The rule

> **Built-in beats perk beats extension.** A method the compiler defines is always chosen
> before a user extension method of the same name. A perk implementation is the only
> sanctioned way to replace one.

Stated as precedence, highest first:

| | provider | example | can a user replace it? |
|---|---|---|---|
| 1 | **built-in** | `arr.len()`, `n.to_str()`, `p.hash()`, `xs.push(1)` | not by an extension -- [`CE2097`](../error-catalog.md#ce2097) |
| 2 | **perk implementation** | `extend Point with Hashable: fn hash() u64` | this *is* the replacement mechanism |
| 3 | **extension method** | `extend i32 squared() i32` | only for names no built-in carries |
| 4 | **the lend of a `List@(T)` as a `T[]`** | `xs.min()`, `xs.map(f)` on a `List@(i32)` | no: it is the fallback of rows 1 to 3 |

Row 4 applies only to a `List@(T)` receiver, and only when rows 1 to 3 answer nothing for
it. Then the built-in methods and the extension methods of `T[]` answer the call, and the
`List` is lent to the method as a `T[]` view that owns nothing (`semantics/list_lend.py`).
The method must read its receiver: a plain or a `peek` `self`. A `T[]` method that writes or
takes `self` (`fill`, a `poke self` or a `nom self` extension) is not reached through the
lend: the call is [`CE2134`](../error-catalog.md#ce2134), and the help says why. Because the
`List` rows come first, `xs.clone()` stays a `List@(T)`, and an extension of `List@(T)` wins
over an extension of `T[]` with the same name. A user `extend@(T) List@(T)` method that hides a `T[]`
method reached through the lend compiles with no diagnostic: it wins, and the call calls it.
The full lend rule is in [Slices](slices.md), section 3.4.

An extension of `List@(T)` that the calling unit cannot see (a private extension of a
different unit, or a public extension of a unit that it does not import) is not a candidate
for rows 1 to 3. Thus row 4 answers the call. Two or more visible imported extensions of
`List@(T)` with the name are a candidate: the call is [`CE3023`](../error-catalog.md#ce3023),
and row 4 does not answer it.

The consequence that motivates the error: because every layer resolves a built-in first, an
extension method whose name collides with one is *compiled and then never called*. It is not
lower-priority; it is unreachable.

A public method that a Sushi-source stdlib module declares on a built-in type (`s.ieq(t)`,
`xs.map(f)`, `n.checked_div(d)`) is in row 1 for this rule: it is visible in every unit
(R1 of `extension-visibility.md`), so an extension of its name is
[`CE2097`](../error-catalog.md#ce2097) too. Its help names only the rename:
a perk method of that name is [`CE4007`](../error-catalog.md#ce4007).

**Which extensions a call can reach depends on the unit of the call**
(`extension-visibility.md`). Row 3 holds the unit's own extensions, the public extensions
of the home unit of the receiver type, the stdlib methods of row 1's kind, and the public
extensions of the units that the calling unit imports. One predicate answers it,
`extension_reach` in `semantics/visibility.py`. A private extension of another unit is
[`CE3005`](../error-catalog.md#ce3005), a public one of a unit that the caller does not import is
[`CE3022`](../error-catalog.md#ce3022), and two imported public ones are
[`CE3023`](../error-catalog.md#ce3023) at the call.

**Row 2 reads the unit of the call too** (#1522, R8 of `extension-visibility.md`). A
written call of a method of a perk implementation on a concrete type, instance or static,
needs the implementation in reach: in the home unit of the receiver type, in the unit of
the call, or in a unit that it imports. Else the call is
[`CE3022`](../error-catalog.md#ce3022), and no lower row answers it. `perk_rung`
(`passes/types/calls/methods.py`) asks `extension_reach`, the one predicate, for both
ladders. A call through a type parameter or `Self`, a template copy, a default copy, a
library body and the `foreach` protocol do not read the reach.

## The layers

One table reads the precedence: the family table, `METHOD_TYPE_REGISTRY` in
`semantics/passes/types/method_registry.py`. Each of its family rows carries the CLAIM, the
argument count and the parameter modes of its methods. The ladder of the typecheck pass,
`resolve_dotted` (`semantics/passes/types/calls/dotcall.py`), asks the claim first, then a
perk implementation, then an extension, and the arm of the call in `visit/calls.py` checks
what answered and writes its type as a row of `TypeckResults`. Its last rung is row 4: for a
`List@(T)` receiver that no extension of its own answers, it asks the claim and the
extension again on the `T[]`. When that answer reads its receiver, the arm writes the lend
row of the receiver (`TypeckResults.record_list_lend`) and types the call on the `T[]`, so
the callee row and the copy of an extension template are keyed on the `T[]`. A template
that writes or takes `self` gets no copy: `resolve_extension_method` reads the receiver
mode of the template before it cuts the copy (`lent_receiver`). SLIR lowering
reads the row and passes the whole-list view as the receiver (`lower_arrays.lent`). The backend keeps no
dispatcher of its own: the `Callee` of each SLIR `Call` (`docs/design/ir.md` 7.6) names the
body that runs.

Two rules follow, and both are load-bearing:

1. **A family must claim only what it can actually type.** The table claims through
   one `claim()`, and the families claim DISJOINTLY
   (`tests/unit/test_method_family_dispatch_is_one.py`), so an over-broad claim is an
   overlap that the gate refuses, not a missing family that nobody notices.
2. **A semantics pass must not read the builtin-method registry** except for the struct/enum
   `hash`/`clone` pair, which the derive pass registers *from semantics*. Everything else in that
   registry is backend-populated, so from semantics it answers differently depending on what
   else the process imported. `semantics/generics/builtin_methods.py` exists to give that
   question one deterministic answer.

## The built-in families

`builtin_method_exists(receiver_type, method_name)` in
`semantics/generics/builtin_methods.py:builtin_method_exists` is the question [CE2097](../error-catalog.md#ce2097) asks,
and it holds no list of its own: it asks the family TABLE
(`semantics/passes/types/method_registry.py`). Each family carries an ANSWER -- does the
compiler define this name on this receiver, with no perk question -- and the claim the
typecheck pass reads is that answer, less a call that a perk implementation takes for a
family that yields to one. So the seam and the pass read one list:

- **arrays** (fixed and dynamic) -- `len`, `get`, `push`, `pop`, `iter`, `clone`, `hash`, ...
- **string** -- the stdlib string methods, plus the primitive `to_str`/`hash`
- **primitives** -- `to_str`, `hash`, `clone`, the float-only `to_bits`, the
  unsigned-only `reverse_bits`, `leading_zeros` and `trailing_zeros`, `min` and `max` on
  the numbers, `clamp` on the numbers (a float `clamp` gives NaN for a NaN operand), and on
  the integers `swap_bytes`, `rotate_left`, `rotate_right`,
  `div_floor`, `rem_floor` (with the checks of `/` and `%` before the call), the wrapping
  and saturating
  methods, and `checked_add`, `checked_sub`, `checked_mul` and `checked_neg`; `abs` on the
  signed integers and the floats; `saturating_neg` and `saturating_abs` on the signed
  integers; the ten ASCII methods of `u8` (`is_ascii_digit`, ...,
  `hex_value`) and the methods of `char`. Each of these is one instruction or intrinsic, or
  a few integer instructions, at the call (`abs` of an integer is the negation of the
  unary minus and a select), and loads no unit. A checked method and `u8.hex_value` answer
  `Maybe@(T)`: the typecheck pass makes the `Maybe` of the type of its row
  (`PRIMITIVE_METHOD_MAYBE` in `semantics/generics/primitives.py`)
- **containers** -- `Result`, `Maybe`, `Own`, `List`, `HashMap`
- **function values** -- `clone`
- **the compiler-derived pair** -- `hash()` and `clone()`, auto-derived in the derive pass for every
  struct and enum
- **the contract methods** -- `eq`, `compare` and `to_str`, the methods of the derived `Eq`, `Ord`
  and `Display` ([derived-contracts.md](derived-contracts.md)). The derive pass registers none
  of them: the family answers each call from the receiver type, through the contract walk.
  It covers every struct and enum, and `eq` and `compare` cover every primitive

A perk implementation changes the claim and not the answer: it is the sanctioned override,
so an extension of a built-in name is still [CE2097](../error-catalog.md#ce2097). It overrides
only a family that yields to a perk (`beats_perk` is false). A perk method with the name of a
built-in of a family that beats a perk could never be called, so it is CE2097 too
(`builtin_method_beats_perk`, #1504). `tests/unit/test_builtin_method_seam.py`
holds the seam and the table equal over a matrix of receivers and names, with the names
read from each family's own table. Two places answering one question drift (*if the same
question is asked in six places, the fix is a seam, not a fallback*).

## The family order

Inside the built-in step, both layers try the families in one canonical order:

> perk -> derived hash -> derived clone -> contract -> function-value clone -> primitive -> extension fallback

The receiver kinds are disjoint -- a primitive is a `BuiltinType`, the derived pair and the
contract methods apply to `StructType`/`EnumType` (`eq` and `compare` also to a primitive),
the function-value clone to `FunctionType` -- and the method names are disjoint, so the order
is arbitrary. What matters is that the one table states it once.
`tests/unit/test_method_resolution_family_order.py` pins the order of the table and of the
ladder in `calls/dotcall.py:resolve_dotted`.

**The families claim pairwise disjointly, and a gate proves it.** At most ONE family claims any
(receiver kind, method name), over a space proved to reach every family
(`tests/unit/test_method_family_dispatch_is_one.py`). So the order cannot decide an answer.
The one thing the order decides is where the PERK rung sits: the ladder asks the perk implementation between the two
halves of the table, and each row's `beats_perk` says which side it is on.

## Why extensions lose

Precedent is one-sided. Every language with extension-method-like features resolves the type's
own members first:

| language | rule |
|---|---|
| **C#** (the model `docs/language-guide.md` cites) | instance methods always win; extension methods are considered only when no instance method applies |
| **Kotlin** | "members always win over extensions", with a docs section warning about it |
| **Rust** | inherent methods beat trait methods silently; two applicable traits is **E0034**, a hard error; `#[derive(Hash)]` plus a manual `impl Hash` is **E0119**, a hard error |
| **Go** | no extension methods at all -- methods must live in the type's package, and redeclaration is a compile error |
| **Java** | no extension methods; static methods *hide* rather than override, a long-standing source of confusion |
| **JavaScript** | user wins -- which produced SmooshGate: TC39's `Array.prototype.flatten` broke MooTools-patched sites and had to be renamed `flat` |

Sushi's auto-derived `hash`/`clone` (and the derived `Eq`/`Ord`/`Display`) are the `#[derive]` analogue, and **Sushi has no opt-out
from derivation**. So a colliding extension is not merely lower-priority, it is unreachable by
construction -- which meets the project's own bar for erroring rather than warning: *if the situation
cannot possibly do what the user wrote, it is an error, not a warning*. [`CE4007`](../error-catalog.md#ce4007) (perk vs
extension) and [`CE0101`](../error-catalog.md#ce0101) (duplicate extension method) are hard errors for strictly milder collisions.

## Why perks win

A perk implementation is Sushi's equivalent of writing a manual trait impl, and it takes
precedence over every family that yields to a perk: the derived `hash`/`clone` pair, the
contract family (`eq`, `compare`, `to_str`), the function-value `clone` and the primitive
family (`beats_perk=False`). The typecheck pass
asks the perk implementation between the two halves of the family table
(`calls/methods.py` for the check), and the
codegen dispatcher runs its perk step before the auto-derived ones. The array, string,
`Result`, `Maybe`, `Own`, `HashMap` and `List` families are `beats_perk=True`: a perk
implementation does not take a name from one of them. `tests/perks/hashable/test_perk_override_hash.sushi` pins it.

The one exception is the `hash` of an array. It is a family of its own, `array_hash`, and it
yields to a perk (#699): a `Hashable` implementation wins in every position, so a direct
`xs.hash()` reads it as a struct field and a `HashMap` probe do. The row of the family
(`passes/types/method_registry.py`) has `beats_perk=False`, and the emitter comes from
`_make_array_hash_emitter` (`backend/types/arrays/methods/hashing.py`).

```sushi
struct Point:
    i32 x
    i32 y

# The supported way to replace the compiler-derived hash. `Hashable` is predefined:
# every type with a derived hash satisfies it, and this is the override.
extend Point with Hashable:
    fn hash() u64:
        return 999999 as u64
```

A method with a default body in a perk is a method of each implementation of the perk, also
when the implementation does not write it (#1476). The implementation that omits it gets a copy
of the default, and the copy is in the default slot of `PerkImplementationTable`. So the perk
rung answers a call of the method as it answers a written method, and the name has its one
home there: an extension method of the same name on the type is [`CE4007`](../error-catalog.md#ce4007).

A superperk adds no rung (#1474). On a type parameter `T: Loud`, with `perk Loud: Named:`, the
perk rung reads the whole closure of the constraints (`PerkTable.closure`), so `x.name()` finds
the method of `Named`. On a concrete type, the rung finds that method in the implementation of
`Named` itself, which `extend X with Loud` requires (PC16, [`CE4022`](../error-catalog.md#ce4022)).

Perk implementations are collected into `PerkImplementationTable` and never enter
`ExtensionTable`, so [`CE2097`](../error-catalog.md#ce2097) cannot see them. That is a structural property, not a special
case in the check -- and it is pinned by a test so a future refactor merging the two tables
trips over it.

## [CE2097](../error-catalog.md#ce2097)

```
error [CE2097]: method 'hash()' collides with the built-in 'P.hash()'.
  | extend P hash() u64:
  `          --+--
  = note: 'P.hash()' is defined by the compiler
  = help: a built-in method is always chosen before an extension method, so this one could
          never be called -- rename it, or provide 'hash()' through a perk implementation
          ('extend P with <Perk>'), which does take precedence
```

The check (`semantic_analyzer.py:_check_extension_shadows_builtin`) walks `ExtensionTable` and
asks the seam about each `(target type, method name)` pair. Its placement is constrained at
both ends:

- **after the derive pass**, which registers the struct/enum `hash`/`clone`;
- **after the generic-extension merge loop**, because a monomorphized `extend Box@(i32) hash()`
  only enters the extension table there. An earlier check does not see that shape.

It keys on whether a built-in genuinely exists for that pair, never on the bare method name --
so a type that carries no such built-in (a struct the compiler could not derive `hash` for, say)
can still be extended with a `hash()` of its own.

An `extend@(T) T[]` template and an `extend@(T) Iterator@(T)` template are judged where they are
written, on the receiver `T[]` or `Iterator@(T)`, with no call: every iterator has `next()`,
`clone()` and the adapters, so `extend@(T) Iterator@(T) map(...)` is CE2097 at the template. An
iterator is no target of a perk implementation, so the help of that CE2097 names only the
rename (`docs/design/iteration.md`, ruling 13).

A method-generic extension on a concrete target (`extend i32[] len@(U)`, `extend string
len@(U)`, `extend Iterator@(i32) next@(U)`) is judged on that target, with no call, as the
same extension with no method parameter is: the built-in answers each call first, whatever
the method arguments are (#1431).

## Which types an extension applies TO

A separate question from precedence, and settled by the same principle. Status: **decided**.

> **A concrete type argument in an extension target is a CONSTRAINT, not a type-parameter
> name.** `extend Box@(i32)` applies to `Box@(i32)` and to nothing else.

| declaration | applies to |
|---|---|
| `extend@(T) Box@(T) f()` -- fully generic | every instantiation of `Box` |
| `extend Box@(i32) f()` -- fully concrete | `Box@(i32)` only |
| `extend Box@(i32) f()` **and** `extend Box@(string) f()` | legal -- two types, two methods |
| `extend@(T) Box@(T) f()` **and** `extend Box@(i32) f()` | **rejected** -- [`CE0101`](../error-catalog.md#ce0101), relational |
| `extend@(U) Pair@(i32, U) f()` -- partially concrete | **rejected** -- [`CE2098`](../error-catalog.md#ce2098) |
| `extend@(T) T[] f()` -- an array template | every dynamic array |
| `extend@(T) T[] f()` **and** `extend i32[] f()` | **rejected** -- [`CE0101`](../error-catalog.md#ce0101), relational, in either order |
| `extend@(T) Iterator@(T) f()` -- an iterator template | every iterator, in each item mode; `T` is the value type of the item |
| `extend@(T) Iterator@(peek T) f()` -- a lent-item iterator template | every iterator that lends its items (an item that owns nothing: each mode); `T` is the value type of the item |
| `extend Iterator@(i64) f()` -- a concrete iterator | `Iterator@(i64)` only; `Iterator@(peek string)` and `Iterator@(string)` are two targets |
| `extend Iterator@(peek i64) f()` **and** `extend Iterator@(i64) f()` | **rejected** -- [`CE0101`](../error-catalog.md#ce0101): an item that owns nothing makes one type in each mode, so the two are one target |
| `extend Iterator@((i64, i32)) f()`, `extend Iterator@(Maybe@(i32)) f()` | the iterator of that tuple or instance (`enumerate()` over an `i32` iterator gives the first) |
| `extend@(T) Iterator@(T) f()` **and** `extend Iterator@(i64) f()` | **rejected** -- [`CE0101`](../error-catalog.md#ce0101), relational, in either order |
| `extend@(T) Box@(T) with P` **and** `extend Box@(i32) with P` | **rejected** -- [`CE4002`](../error-catalog.md#ce4002), relational, in either order |
| `extend@(T) T[] with P` **and** `extend i32[] with P` | **rejected** -- [`CE4002`](../error-catalog.md#ce4002), relational, in either order |

The overlap rule has three positions: a generic extension, an array or an iterator extension,
and a perk implementation (a generic target or an array target). In each position the SECOND
declaration is refused, and a note points at the first. Two templates of one perk on one
base are the same fault. A library's implementation is the one exception: a consumer may
replace it (decision 11 of `docs/design/visibility.md`), so the consumer's concrete
implementation wins and the library template's copy for that type is not registered.

**A generic-target extension copy is cut at the call.** `extend@(T) Box@(T) m()`, a static, and
a concrete-argument target (`extend Box@(i32) m()`) get a copy only when a call reaches the
method: one copy for each instance, method and declaring unit, the same mechanism as an
array template and a method-generic. A method that no call reaches is not checked as a copy
and is not emitted. One lookup answers which template gives an instance a method
(`target_templates_of` / `target_methods_of` / `templates_by_instance`,
`semantics/generics/extensions.py`), and CE2097, CE4007 and the other checks of the methods
of an instance ask it. **An own template wins, also when its target bound fails for the
instance**: the call is CE4006, as for `T[]`, and this agrees with CW3007 (C3).

**A PERK IMPLEMENTATION reads the same table.** `extend@(T) Box@(T) with Show` is a template
and `extend Box@(i32) with Show` is a constraint, exactly as above, and a partially
concrete target is the same [CE2098](../error-catalog.md#ce2098). The template is re-filed out of `Program.perk_impls`
and into `Program.generic_perk_impls` -- the same move a generic extension makes, and for
the same reason: the typecheck pass, the backend's declaration and definition loops and
the unit fingerprint all walk `perk_impls` assuming a concrete `self`. One copy per
instantiation the program names is registered in the perk-impl table under the
instantiation's interned name and appended to the DECLARING unit's AST, so it is an
ordinary implementation from there on.

**The instantiation runs before the functions are monomorphized**, and that order is
load-bearing: a `@(S: Show)` constraint is checked while a generic function is
monomorphized, so `Box@(i32)` has to already say it implements `Show` or the call is
[CE4006](../error-catalog.md#ce4006) for a type that does. It also puts `Drop` within reach: `TypeQueries.drops` reads
the perk table, so the copy registered here is in the set before `derive`, `effects` and
the `borrow` pass ask whether the instantiation owns a resource.

**A LATE instantiation gets its copy too.** A type named only inside a generic body
-- `let Box@(T) b` in `outer@(T)`, or the return of a generic it calls -- is interned while
that body is substituted, after the first cut. Every instantiation the tables hold with no
copy yet is cut afterwards, to a fixpoint, so `Box@(string)` has its `show()` whether the
program spelled it or a substitution produced it. The constraint check reads the templates
beside the registered copies: a template applies to every instantiation of its base name by
construction, so `@(S: Show)` holds for a late `Box@(string)` before its copy is cut.
The late copy's signature and `let` annotations are collected by the instantiate pass's
own walk in the same round, as the pass collects them for an early copy: the
`Maybe@(Result@(string, Bad))` that a late `Feed@(string)` names in its `next()` is an
instance too, and the next round cuts its own copies (#1146).

**An ARRAY template is cut on demand (#699).** `extend@(T) T[] with P` covers every dynamic
array, and the collect pass files it under the array base `$array`. An array type has no
instantiation set, because a program writes, infers and nests `i32[]` anywhere. So the copy
for one array type is cut when a lookup of the perk-implementation table misses for that
type: `PerkImplementationTable.on_perk_miss` is the hook, and `PerkCopies`
(`semantics/generics/perk_copies.py`) is the one seam that cuts. An instance of a generic
target that comes after the cut per instantiation (the return of a copy that a call cut)
takes the same hook. The hook cuts only a
template that gives the perk or the method that the lookup asked for, so a `u8[]` in a
stdlib body does not get a copy that no question needs. Every reader of the table then
agrees with no edit: a method call, a constraint, a contract walk and the hash override.

The analyzer installs the hook with the monomorphizer, because the constraint check of the
`monomorphize` stage is the first reader that can miss, and it removes the hook at the end of
the analysis. In the backend a miss is a miss. A cut copy is registered at once, so the
lookup that asked gets its answer. Its body waits until `_check_array_extensions`: the
analyzer puts the copy in the home unit of its template and checks it with the passes of that
unit, after the per-unit loop, so no body is checked twice. A fault in the body is told for
each element type that has it, and one time for each of them.

A template header is judged once, where it is written (#811): `fn take(T x)` against a
contract `fn take(i32 x)` is [CE4004](../error-catalog.md#ce4004). A method name the template shares with an `extend@(T) T[]`
extension or with an extension on one array type is [CE4007](../error-catalog.md#ce4007), and a name that another perk
gives an array type is [CE4015](../error-catalog.md#ce4015). `extend T[][] with P` is [CE2101](../error-catalog.md#ce2101), as for an extension.

**Why the overlap is rejected rather than resolved by most-specific-wins.** Under
specialization, whether the template's body is dead code would depend on which instantiations
exist ELSEWHERE in the program: with only `Box@(string)` live the template method is compiled
and never called, and one `Box@(i32)` anywhere makes it live again. That is a reachability rule
keyed on the rest of the program, and [`CE2097`](../error-catalog.md#ce2097) above is built on the opposite rule -- an
unreachable declaration is a diagnostic. Rejecting is also forward-compatible: an error can
become working code later, while removing specialization later breaks programs.

**Why the partial form is rejected too.** It removes the ordering question entirely. Two fully
concrete targets cannot overlap, and template-versus-concrete is strictly ordered, so
`Pair@(i32, U)` against `Pair@(T, string)` -- equally specific, neither more so -- cannot
arise. Partial ordering is where Rust's specialization has stalled for years. Rust and Haskell
reject overlap unless you opt in (`E0592`; `{-# OVERLAPPING #-}`); C++, C#, Swift and Kotlin
allow it and pay for a formal specificity ordering.

**The escape** is a perk implementation on the concrete target, which already outranks
extension methods in the ladder above and already scopes correctly.

## Array targets, method type parameters and the error channel

Three extension capabilities sit outside the ladder and move no rung. An **array target**
resolves like any other concrete type, and `extend@(T) T[]` instantiates per element type
at the CALL SITE (`$array` templates; ruling 3). A **method-level type parameter**
(`name@(U)`) is solved from the arguments and never enters the ExtensionTable — the
template answers by unification, and the copy's symbol carries the solved arguments.
An **error channel** (`| E`) changes what a resolved call YIELDS (the interned
`Result@(T, E)`), not how it resolves. The one resolution-adjacent diagnostic is
**[CE2515](../error-catalog.md#ce2515)**, a FALLBACK where [CE2008](../error-catalog.md#ce2008) would fire: the method is missing on a
Result/Maybe receiver and present on its payload type, which is an unhandled channel,
not a typo. Resolution runs first — a method found on the wrapper itself
(`.realise`) is rung 1. The decision record is
[ufcs-combinators.md](ufcs-combinators.md).

## The static method: a name behind the TYPE's dot

A separate question again, and the constructor half of method resolution. Status:
**decided**.

> **A name behind a type's dot is a MEMBER of that type: a variant, or a static method.
> Never both. A local of the same name wins first.**

One namespace, reached with a dot. Rust reaches the same place with `::`; Sushi does not
need a second path operator, because "a name has exactly one home" already says it.

### The spelling

A `static` marker before the method name. It is read AFTER the target type, so a generic
target, a namespaced target and a method-level type parameter all fall out with no
lookahead.

```sushi
struct Vec:
    i32 x
    i32 y

extend Vec static at(i32 x, i32 y) Vec:
    return Vec(x, y)

let Vec v = Vec.at(3, 4)
```

`static` is a reserved word. It is not re-admitted in `method_name`, so `v.static()` and
a method named `static` are not writable.

### What a static IS, and is not

| | a static | an instance method |
|---|---|---|
| receiver | **none** -- no implicit `self`, and no mode to declare | implicit `self`, borrowed unless marked |
| call site | on the TYPE name: `Vec.at(3, 4)` | on a value: `v.sum()` |
| parameters | ordinary, and the modes are the ordinary four | the same, plus the receiver's |
| return | ordinary; `\| E` opts into the channel exactly as elsewhere | the same |
| visibility | its own `public` marker, private by default; a public one travels with a type that its unit declares, and comes with an import of its unit otherwise (`extension-visibility.md`) | the same |
| in a perk | `static fn` in the contract and in the implementation (`perk-contracts.md` 2.3, PC14); a disagreement is [CE4014](../error-catalog.md#ce4014) | that is what a perk contracts |

Everything in the right column that is not about the receiver is the same for a static. A static's
parameters BORROW unless marked `nom`; its owning return is the caller's; its `| E`
channel spells `Result.Ok(...)` and `Result.Err(...)` as a free function does. The one thing it lacks is a receiver,
and the two positions that could name one are one fault with one code:

- a receiver MODE in the signature -- `extend Vec static at(poke self)`,
- a mention of `self` in the body.

Both are **[CE0134](../error-catalog.md#ce0134)**, tier 2, with the caret on whichever was written.

### Which targets

Every target an extension may name, **except an array**. A struct, an enum, a
**primitive** (`extend f64 static of_int(i32 v) f64:`), a built-in generic
(`extend List@(i32) static of_one(i32 v) List@(i32):`) and a **generic** target, which
is a template like any other: one copy per instantiation that a call reaches. A generic static's type
arguments are solved in two steps, as ONE resolution. First from the ARGUMENTS,
for every target type parameter that a parameter names (`nom R src` names `R`), exactly
as a generic free function solves its own. Then from the PROPAGATION STAMP at the
binding site, for every type parameter still unsolved -- there is no receiver to read
it from. `Cage.holding(9)` with a plain `T item` is solved by the first step and needs
no annotation; `Cage.empty()` is solved by the second, and `BufReader.new(nom f, 8192)`
is the stdlib's example of the first: `R` comes from the handle, in every position.
The first step is also what lets a `| E` static be written at all: a Result-valued call is never
stamped, so the stamp alone could not solve `match`, `.realise` or `??` over it.

An ARRAY target is **[CE2104](../error-catalog.md#ce2104)**. An array type has no spelling in an expression position
-- `i32[].two()` is a parse error, and no form reaches it -- so the declaration would
compile and never be callable. That is [CE2097](../error-catalog.md#ce2097)'s hazard, and the answer is the same one:
if the situation cannot possibly do what the user wrote, it is an error. An ITERATOR target
(`extend@(T) Iterator@(T) static make()`) is CE2104 too: `Iterator.name()` reaches only the
built-in statics of the iterator (`Iterator.new`), so no form reaches the declaration.

A type parameter that NEITHER step reaches is **[CE2060](../error-catalog.md#ce2060)**, and the text names both
sources: no argument names it, and this position declares no type. `Cage.empty()` in a
`println` hole is the shape; `Pair.of_first(3)` in one names `B` alone, because the
argument solved `A`. Binding the result answers it when the return names the target
(`let Cage@(i32) a = Cage.empty()`); when the return does NOT name the target, a
parameter that names the type parameter or the signature is what has to change, because
a method carries no call-site `@(...)` slot at all. The test is
narrow on purpose -- it fires only when the base name declares a static of that name --
because a generic ENUM in an unstamped position is a variant construction whose stamp
the surrounding statement supplies, and `Result.Ok(0)` is 6,559 of those. The built-in
twin (`println("{List.new().len()}")`) is [CE2060](../error-catalog.md#ce2060) too, and its help line says that the
built-in static reads its type from the binding alone.

```sushi
struct Cage@(T):
    T item

extend@(T) Cage@(T) static holding(T item) Cage@(T):
    return Cage(item)

let Cage@(i32) a = Cage.holding(9)      # T from the argument; the declared type agrees
println("{Cage.holding(9).item}")       # T from the argument alone
```

The instantiate pass collects what the arguments solve, through the same solver, so the
instance `Cage<i32>` exists before the typecheck pass looks it up; an argument only the
typecheck pass can type interns the instantiation late, through the seam the method-generic
rung uses. In both cases the typecheck pass cuts the copy of the static at the call and
queues it for the fixpoint round. An inference in an EARLY pass reads the substituted
signature of the static and queues nothing.

The stamp is the reason a static is not only ergonomics. A free function whose `T`
names only the RETURN cannot be inferred ([CE2060](../error-catalog.md#ce2060)) and has to spell `box_new@(i32)()`; a
static reads the binding site instead. It is also why `new` is available as a static's
name and not as a free function's ([CE6001](../error-catalog.md#ce6001)).

### The two collisions, and a third for perks

A name has exactly one home, so both are refused where they are written:

| written | refusal |
|---|---|
| a static and an instance method of one name on one type | **[CE0101](../error-catalog.md#ce0101)**, the duplicate-extension rule |
| a static and a VARIANT of one name on one enum | **[CE2103](../error-catalog.md#ce2103)**, relational -- the variant would always win, which is [CE2097](../error-catalog.md#ce2097)'s hazard |
| a static perk method and a built-in static of one name on one type | **[CE2097](../error-catalog.md#ce2097)** -- the built-in static would always win |

[CE2045](../error-catalog.md#ce2045)'s help names both escapes for the same reason: a name behind an enum's dot could be
either member.

**Two perks cannot share a method name on one type: [CE4015](../error-catalog.md#ce4015).** `extend Score with Ord` and
`extend Score with Ranked`, where both provide `compare`, leave a call of `compare` naming
neither. The two bodies would also take one symbol. The error is relational, with a note at
the first perk. The same rule gives [CE4007](../error-catalog.md#ce4007) for a perk method beside an extension method.

**A derived method is not a home.** A type that derives `compare` from `Ord` may implement a
user perk that provides `compare`. An explicit `a.compare(b)` reads the implementation,
because the contract family yields to a perk. `a < b` still reads `Ord`, because the
operator asks the contract and not the method name.

### The built-in statics are static methods

`List.new`, `List.with_capacity`, `HashMap.new`, `Own.alloc`, `f64.from_bits`,
`f32.from_bits`, `string.from_bytes`, `char.from_u32`, and `min_value` and `max_value` of
the eight integer types are static methods on their types -- one rule, not two. They are NAMED
in one table (`semantics/statics.py:BUILTIN_STATICS`) and each is emitted by its
container's own narrow handler, because a container static has no `ExtendDef` to resolve
and so has nothing yet to converge onto. The general path DEFERS to that table rather
than refusing what it cannot find. The narrow handlers stay until a test proves that the
general path covers them.

### The seams

| question | where |
|---|---|
| does this name denote a TYPE, of any kind | `semantics/statics.py:names_a_type` -- the scope pass and the typecheck pass both ask it |
| does this bare name in a TARGET's argument position name a declared thing (a type, or a perk) | `semantics/generics/extension_targets.py:DeclaredTypeNamer` -- the type half is `names_a_type`, the perk half is the classifier's own rule; the extension path, the perk-implementation path and the array path all hand it to the classifier. Gate: `tests/unit/test_declared_type_predicate_is_one.py` |
| which type does this receiver name, and does it declare that static | `passes/types/calls/statics.py` -- the validation half and the inference half both read it |
| instance or static (they share one table) | ONE filter at the end of `resolve_extension_method`; the perk table filters on the marker in its one lookup (`get_method(..., static=)`), and `resolve_method(..., static=True)` asks the perk rung first, then the extension statics |
| what modes do the arguments cross in | `CalleeKind.STATIC_METHOD` -- a kind of its own, not a widened `METHOD`, because a receiver-less callee asks a different question. Gate: `tests/unit/test_callee_mode_matrix.py` |
| the alias fold | `_qualified_type` (`semantics/shir/lower_nodes.py`): it asks whether the namespace holds a type, so `geo.Vec.origin()` folds like `hm.HashMap.new()` |

### The static rung order

A call on a type name (`Point.default()`) asks, in this order: a built-in static
(`BUILTIN_STATICS`, `PRIMITIVE_STATICS`), then a static perk method, then an extension static.
It is the order of an instance call: built-in, perk, extension. A name has one home on a type, so
a static perk method beside an extension static of one name is
[CE4007](../error-catalog.md#ce4007), and the order cannot decide between the two. It decides
only which table answers first.

### A type parameter and `Self` before the dot (#1475)

A type parameter of the body (`T.default()`) and `Self` in a perk implementation
(`Self.make()`) stand before a dot as a type. The scope pass reads the type parameters of the
body in progress (`ScopeAnalyzer.is_type`); `names_a_type` stays a question about the tables.
A local of the name wins. A name rewrite cannot carry the type of a copy, because
`Box@(i32)`, `i32[]` and a type behind an alias have no bare-name spelling. So the call holds
the type in `DotCall.receiver_type`: the AST builder writes `Self` there, the collect pass puts
the target type in the place of `Self` (`normalize_method`), and the monomorphizer writes the
type argument of a copy. SHIR lowering gives `Static(type, name)`. One decision there
(`HeldType.variant_of`, `shir/lower_nodes.py`) reads `Self` as the written name of its target
(the base name of a generic target), so on an enum `Self.Some(1)` and `Self.Nothing` are the
variants that the name gives; a type parameter names no variant, and its call is a static.
In a template check, the opaque `T` has the statics that its constraints promise
(`get_method(..., static=True)` on a `TypeParameter`); in a copy, the type argument is the
owner, and the static rung order above applies to it.

A static of a perk template on a generic base (`Box.default()`) follows #573: the arguments
first, then the declared type of the position, else CE2060. The call judges the bound of the
template (CE4006), and `PerkCopies` cuts the copy.

The refusal for a type whose dot holds no such member is **[CE2102](../error-catalog.md#ce2102)**. The fault is the
POSITION, not the name: the scope pass lets a type name through in a receiver position and
leaves the answer to the pass that has the method tables.

### Prior art

| | the term | how it is spelled |
|---|---|---|
| **Rust** | associated function | no marker; a method is one that takes `self`. `::` is a different operator from `.` |
| **Swift** | type method | `static func origin() -> Vec` |
| **C++** | static member function | `static Vec origin();` |
| **Java, C#, Dart, PHP, JavaScript** | static method | `static Vec origin()` |
| **Python** | static / class method | `@staticmethod`, `@classmethod` |
| **Ruby, Objective-C, Smalltalk** | class method | `def self.origin` |
| **Kotlin, Scala** | companion object member -- no statics | `companion object { fun origin() }` |
| **Go, Zig** | no term -- a package or namespace function | `bufio.NewReader(f)` |

Sushi says **static method**, which is what most of that table says.
`docs/design/unit-storage.md` reserves the word: `var` names unit-level
storage, so that "static" means only a function called on a type name.
Sushi has no static STORAGE.

Java's statics *hide* rather than override, a long-standing confusion. It cannot occur
here: Sushi has no type inheritance (a perk can name superperks, and a superperk has no
static to hide).

The Rust route -- no marker, distinguish by an explicit `self` in the parameter list --
was priced at ~416 declarations in the corpus and rejected. The Go route -- no functions
behind a dot at all -- would have turned each of the 230 `List.new()` sites into
`list_new@(i32)()`, and it leaves variants behind the dot regardless: `Type.Variant`
outnumbers a static call 22 to 1 (10,469 to 479).

### What a static does NOT do

- **No `::`.** A second path operator to disambiguate what a dot already means is a
  bigger change than the feature, and on a struct the dot is not ambiguous at all.
- **No static call on a type parameter that no constraint promises.** A perk can hold a
  static method (#1475). A call on a type parameter (`T.default()`) reaches it when a
  constraint of `T` (or a superperk of one) declares it; else the call is
  [CE2102](../error-catalog.md#ce2102) ([Perk contracts](perk-contracts.md), section 2.3).
- **No overloading.** A name has one home; both collisions above are refusals.

A static exports through a library, as an instance method does: a `.slib` ships the
declaration as text (`docs/library-format.md`).

## A perk method and an extension method differ in one thing

> **The target type comes from a different place. Nothing else separates them.**

An extension method names its target in its own declaration (`extend i32 squared()`); a
perk-implementation method takes it from the `extend X with P` header. Every other
property is shared, and the compiler shares the code that reads it: one body validator
(`passes/types/signatures.py:_validate_method_body`), one `CalleeKind.METHOD` for
parameter modes, and one backend path -- a perk method is wrapped as a synthetic
`ExtendDef` and emitted through the extension emitter.

The **error channel** is not an exception either. A perk method declares `| E` in the same shape an extension method does, on the CONTRACT
and on every implementation alike:

```sushi
perk Source:
    fn read_one() i32 | SourceError

extend Counter with Source:
    fn read_one() i32 | SourceError:
        return Result.Ok(self.value)   # both constructors are spelled
```

The channel is part of the signature, so the contract and the implementation must
agree: a contract that declares one and an implementation that omits it, an
implementation that invents one the contract has not got, and two channels over
different error types are all the same mismatch. **[CE0133](../error-catalog.md#ce0133)** is the relational
diagnostic -- the primary at the implementation, a note at the contract method.

A perk method can say "returns another one of me" with `Self` (#1473; see
[Perk contracts](perk-contracts.md), PC1). `.share()` is still written on each handle, and
not on a contract.

**Where the rule lives.** The classification is decided ONCE, in the collect pass
(`semantics/generics/extension_targets.py:classify_extension_target`), because that is the
pass whose tables say which bare names are declared types -- `extend@(T) Box@(T)` and
`extend Box@(Point)` mean opposite things. ONE predicate answers that question for the
extension path, the perk-implementation path and the array path alike: `DeclaredTypeNamer`,
beside the classifier, reads the four type tables through `statics.names_a_type` and the
perk table. A perk is not a type, but a perk name is a declared name: `extend
Box@(Show)` constrains rather than binding a parameter called `Show`, and the name then
fails as a type where every other type position fails it. The answer is carried on the
declaration (`ExtendDef.target_shape`) and on its collected signature
(`GenericExtensionMethod.target_key`), so the instantiate and monomorphize passes read it instead of deciding
again from a different set of visible types. `instantiation_key` is the one authority for the
mangled name a concrete target matches, for the extension table and the perk-impl table
alike.

### Ruling (#1442): an extension declares its type parameters

An extension declares the type parameters of its target in a list after `extend`, in the
form of every other type-parameter list of Sushi (`fn f@(T)`, `struct S@(T)`):

```sushi
extend@(T) Iterator@(peek T) count_all(nom self) i64: ...
extend@(T: Clone) T[] filter(fn(T) -> bool pred) List@(T): ...
extend@(K, V) HashMap@(K, V) holds(K key) bool: ...
extend@(T: Eq) Box@(T) with Show: ...
```

The rules:

1. A bare name at the top level of a target (a `@(...)` argument, the element of an array
   target, the item of an `Iterator@(...)` target, with or without `peek`) is a type
   parameter when the list declares it. Any other bare name names a type. A name that is
   neither is CE2001, so a misspelled type name (`extend Iterator@(peek Strnig)`) is an
   error and not a template over every iterator.
2. A bound stands in the list (`extend@(T: Clone)`). A bound in the target itself is
   CE6110, as in every other type position.
3. A declared parameter that the target does not hold is CE2132: a call of an extension
   method gives no value for it. A generic function can declare such a parameter, because
   its call can write the type arguments; an extension call cannot. A name written twice
   in the list is CE2133. A parameter that the target holds only inside an argument
   (`extend@(T) T[][]`, `extend@(T) Box@(T[])`) is not CE2132: an array target is CE2101,
   and a name inside an argument of a generic target names a type, so it is CE2001.
4. A declared parameter that names a type is CE2124: one name would have two meanings in
   one declaration.
5. A target with no list is concrete (`extend string f()`, `extend Box@(Point) f()`). A
   conversion (`extend A as B:`) takes no list, because its source is never a template;
   the parse error (CE6001) says so in its help.

The rule is one function, `reject_undeclared_target_names` in
`generics/extension_targets.py`, and both collectors call it before the classifier. After it,
a bare name that names no type is a declared parameter, so the classifiers keep their one
question. The AST builder puts the declared parameter at its argument
(`ExtendDef.target_params`) and reports CE2132.

Before #1442 a bare name that the program did not declare was a type parameter by its use
(#393), and a bound could stand in the target (`extend Box@(T: Show)`, `extend (T: Show)[]`,
#1070). The compiler could not tell a type parameter from a misspelled type name. Rust
(`impl<T> Trait for Foo<T>`), Kotlin and C# declare the parameters of an extension too.

A target argument then has two forms, and they do not overlap:

- `Box@(Show)`, `Box@(Point)`: a bare declared name. It constrains the target to one
  instance, and a perk name then fails as a type (CE2001).
- `extend@(T) Box@(T)`: a declared type parameter. It inherits the bounds that `Box`
  declares, and the bounds of the list are ADDED (`extend@(T: Show) Box@(T)`).

The body of a template is checked one time, with `T` opaque: it has the inherited and the
added bounds, and nothing more (`docs/design/checked-generics.md` section 5). A receiver whose
type argument does not satisfy an added bound is CE4006 at the call, and no copy of the
method is made for it. The method is not invisible to that receiver: a template and a
concrete target of one method on one base stay CE0101, so no other declaration could
answer the call, and CE4006 names the reason. `extend@(T: Clone) T[] filter(...)` in
`<collections/iter>` is the stdlib case: a `File[]` gets no `filter`.

## Related

- `docs/design/checked-generics.md` -- the check of a template body, target bounds and implied bounds
- `docs/design/closures.md` -- the same rule stated for `List@(T)` extension methods
- `docs/language-guide.md` -- the Extension Methods section, user-facing
- `docs/design/type-identity.md`, `docs/design/move-semantics.md` -- sibling decision records
