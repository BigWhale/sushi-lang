# Visibility

**Status: IMPLEMENTED.** Every declaration kind that can carry a marker takes one -- `fn`,
`const`, `var`, `struct`, `enum`, `perk` and an extension method (`extension-visibility.md`,
built under epic #1251), and a `public use` re-exports. Private is the
default for every one of them, and the leak fence is in place. Section 1 states the facts
that every ruling below reads.

The question is narrow to state and wide in effect: which declarations carry visibility,
what the default is, and how a method attached to a type gets its answer.

This document is normative for four things:

1. Which declarations carry a `public` marker, and what the default is.
2. How a perk implementation gets its visibility. For an extension method and a static
   method, `extension-visibility.md` replaces this (ruled and built under epic #1251).
3. The rule that stops a private type escaping through a public signature.
4. What this does *not* decide, so a later reader does not think it did.

Two more rulings live in section 9, because both are about the namespace rather than
about a marker: what happens when a consumer declares a name a library already declares,
and who owns the record of a perk implementation. The namespace is per unit
(`docs/design/unit-namespaces.md`).

Read `docs/libraries.md` for what a `.slib` exports, and
`docs/design/method-resolution.md` for the order a method is found in.

## 1. The facts the rulings stand on

### The marker in the grammar

`function_def`, `const_def`, `var_def`, `struct_def`, `enum_def`, `perk_def`,
`use_stmt` and `extend_stmt` carry `PUBLIC?`. On `extend_stmt` the marker is legal only
before an extension method or a static method (`extend_def`); before a perk implementation
(`extend T with P:`) or a conversion (`extend A as B:`) it is a parse error,
[CE6001](../error-catalog.md#ce6001), with a help that tells the user to remove it. A struct or an enum needs no flag in
the tables: the collect pass builds one table for the whole program, and the visibility
seam answers who may name an entry.

### Three seams

| Seam | Where |
|---|---|
| The use-site fence | `semantics/visibility.py:reject_private_cross_unit_use` — one record, one predicate, one [CE3005](../error-catalog.md#ce3005) with a `{kind}` word and a note at the declaration |
| The leak fence | `passes/types/public_signatures.py:check_public_signatures` — one runner over one walk, and each rule brings its own pair of sets |
| The type funnel | `passes/types/utils.py:validate_type_name`, with every arm, over `semantics/type_walk.py:walk_named_types` |

The funnel is reached from every declaration position that names a type: a function's
return and error type, an extension target and return, a perk-implementation target, a
perk method's return, a constant's type, a `let` and a `foreach` item. The funnel does not
reach a struct field, an enum payload or an extern signature;
`semantics/ast_walk.py:signature_types` is the walk that does.

Two total walks and their gates hold the whole thing up:
`semantics/ast_walk.py:declarations` yields every declaration of a unit, and
`semantics/type_walk.py:walk_named_types` yields every type inside a type. The visibility seam is filled
by the collectors as each meets a declaration (`semantics/visibility.py` --
`record_declaration`, one record whether the declaration is kept or refused), and every
predicate over types is one line over the second.

### Every record carries its unit of origin

All six collectors are given `current_unit_name` beside `current_unit_file` in one loop
(`passes/collect/__init__.py`). Every collected record says which unit and which file
it came from, and the perk-implementation owner sits on `PerkImplementationTable` beside
the implementations themselves.

### The back end does not care

`backend/functions/declarations.py` picks `internal` or `external` linkage from
`fn.is_public`. Nothing else needs it, and that one line is load-bearing for section 9. A struct type has no LLVM linkage, a constant is
inlined by `const_eval`, and an extension is a mangled function that follows the
function rule. **Visibility for a type is a pure front-end rule and costs the back end
nothing.**

### The constraint that does not move

Type identity is nominal (`docs/design/type-identity.md`): a `StructType` compares and
hashes on its name alone. One name, one type, for the whole program. So two units cannot
each hold a private declaration of the same name:

<!-- docs-sweep: skip (records today's behaviour; two units, one name each) -->
```sushi
# unit_a.sushi          # unit_b.sushi
struct Node:            struct Node:
    i32 v                   i32 w
```

```
error [CE0004]: duplicate struct 'Node'.
```

The same holds for a perk. A function and a constant are different: each carries the unit
that declared it, so two units may each declare a private `fn helper` or a private
`const SCRATCH` (`docs/design/unit-namespaces.md` section 9). That shape is legal and
nothing is reported. [CE0101](../error-catalog.md#ce0101) and [CE0105](../error-catalog.md#ce0105) answer the same name twice inside ONE unit. For the
kinds that have one winner for the whole program, the loser of a contested name is
recorded, and no rule measures the code of a loser against the declaration of the winner.

**`public` in Sushi controls callability, not namespacing.** This is the deciding fact
for every ruling below, and it holds for TYPES alone. A `fn` and a `const` carry the unit
that declared them, and every unit has a scope of its own
(`docs/design/unit-namespaces.md`), so for those two kinds privacy and coexistence are
separate questions. For a `struct`, an `enum` and a `perk` the sentence stands, because
nominal identity is what it appeals to; section 7 of that document holds the boundary.

## 2. Ruling 1: five declarations carry visibility, and private is the default

`fn`, `const`, `var`, `struct` and `enum` are private to their unit unless they say
`public`. For `var`, the unit-level storage declaration (`docs/design/unit-storage.md`),
the kind is `"variable"` in the walk and the four sets.

<!-- docs-sweep: skip (declarations only; the sweep compiles a block with a main) -->
```sushi
public const i32 MAX_DEPTH = 32     # another unit may name it
const i32 SCRATCH_SIZE = 4096       # this unit only

public struct Point:                # another unit may name the type
    i32 x
    i32 y

enum Cursor:                        # this unit only
    Start
    Mid(i32)
```

The default is private because the keyword must *mean* something. A default of public
makes the keyword decoration: a marker that grants what the reader already has says
nothing. `PUBLIC` has the word guard its keyword neighbours use, so `publication` is a
name.

One reader answers for all five rules: `read_public` in
`ast_builder/utils/tree_navigation.py` hands back the marker AND its span. The span is
what tells a written marker from an absent one, which is what [CE6103](../error-catalog.md#ce6103) points at.

### Enum variants follow the enum

A variant carries no marker of its own. Rust and Swift both make a variant as visible as
its enum, and Sushi has a harder reason to agree: a private variant would make a total
`match` unwritable across a unit boundary, so exhaustiveness checking would break.

## 3. Ruling 2: a method is as visible as its type

> **Replaced for extension methods and static methods** by `extension-visibility.md`
> (ruled 2026-10-10, built under epic #1251). An extension takes a `public` marker, private
> is the default, a public extension on a type that its unit declares travels with the
> type, and a public extension on a type that its unit does not declare is visible only
> where that unit is imported. Method resolution reads the unit of the call
> (`extension_reach`, `semantics/visibility.py`). A perk implementation keeps this ruling,
> and a conversion follows its target type. The text below is the record of the earlier
> rule for an extension method.

An extension and a perk implementation carry no marker. Each is as visible as the type it
is attached to.

<!-- docs-sweep: skip (declarations only; the sweep compiles a block with a main) -->
```sushi
public struct Box:
    i32 n

extend Box doubled() i32:           # public, because Box is public
    return self.n * 2

struct Cursor:
    i32 at

extend Cursor step() i32:           # private, because Cursor is private
    return self.at + 1
```

**This rule needs almost no enforcement code.** It is self-enforcing:

- `Box` is public, so another unit holds a `Box` and calls `.doubled()`. Nothing to check.
- `Cursor` is private, so no other unit can name it, construct one, or receive one through
  a public signature — section 5 stops the last route. `.step()` is already unreachable.
  Nothing to check.

Method resolution is therefore keyed on the receiver's type and blind to the caller.
`collect_extensions` takes no caller unit, and the method registry has no visibility
column. `extend i32 squared()` is public because `i32` is public.

**The marker is refused where it can be written.** A perk-implementation body is built
out of the `function_def` rule, so the grammar accepts `public fn shout()` inside
`extend Box with Loud:`. [CE6103](../error-catalog.md#ce6103) refuses it, with a caret on the marker.

And one thing the leak fence has to know: an extension inherits its target type's marker,
and a builtin target carries none. An extension on `i32` is therefore not fenced by
section 5 -- it has no marker to promise with -- which is what keeps section 7's
undertaking that a single-unit file never notices visibility. The UFCS record
(`ufcs-combinators.md`) states the consequence for an API author plainly: an extension
is as visible as its target, program-wide, so internals stay free functions.

The marker is inherited, and a method name is still claimed for every consumer: a namespace
cannot stand in front of a method, because a method is found on the receiver's type.
`docs/design/unit-namespaces.md` section 8 measures that cost. CW3003 was the warning at
`--lib` build time on a library that extends a type it did not declare. It is retired:
under `extension-visibility.md` R6 such an extension is visible only where its unit is
imported, so the claim does not exist any more.

The alternative was to give an extension its own marker. That makes a method's availability
depend on the calling unit, which makes method resolution unit-dependent — and method
resolution is a global, hot, one-seam path. The cost is real and the gain is small (see
section 6).

## 4. Ruling 3: a perk declaration is a name, its implementation is a method

A perk is two things, and they take different answers.

| | Marker | Visibility decided by |
|---|---|---|
| `perk Loud:` — the declaration | `public perk` | its own |
| `extend Box with Loud:` — the implementation | none | the target type |

The declaration is not attached to anything. It is a standalone name that occupies the one
global namespace, and it collides like a struct does:

```
error [CE4001]: duplicate perk definition: Loud.
```

So it takes a marker for the same reason a struct does. The implementation is a method, so
Ruling 2 answers it.

### The consequence, stated deliberately

A public struct, a private perk, and an implementation joining them:

<!-- docs-sweep: skip (two units; this block is unit.sushi, and it has no main) -->
```sushi
# unit.sushi
perk Loud:                          # private -- the default
    fn shout() i32

public struct Box:
    i32 n

extend Box with Loud:               # public, because Box is public
    fn shout() i32:
        return 0
```

<!-- docs-sweep: skip (two units; needs unit.sushi above, and it shows CE4011 on purpose) -->
```sushi
# main.sushi
use "unit"

struct MyStruct:
    i32 v

extend MyStruct with Loud:          # ERROR: Loud is private to 'unit'
    fn shout() i32:
        return 1

fn main() i32:
    let Box my_box = Box(7)
    my_box.shout()                  # WORKS: Box is public, so its methods are
    return 0
```

`.shout()` is callable from `main.sushi`, and `Loud` is not nameable there. **The perk is
the contract; the method belongs to the type.** Privacy on a perk decides who may write new
implementations of the contract. It does not retract a method from a type you chose to
publish.

### The same pair, with a public perk

Mark the perk `public` and the contract itself becomes part of the API:

<!-- docs-sweep: skip (two units; this block is unit.sushi, and it has no main) -->
```sushi
# unit.sushi
public perk Loud:                   # public -- the contract is API now
    fn shout() i32

public struct Box:
    i32 n

extend Box with Loud:               # public, because Box is public
    fn shout() i32:
        return 0
```

<!-- docs-sweep: skip (two units; needs unit.sushi above) -->
```sushi
# main.sushi
use "unit"

struct MyStruct:
    i32 v

extend MyStruct with Loud:          # WORKS: Loud is public, so another unit may implement it
    fn shout() i32:
        return 1

fn loudest@(T: Loud)(peek T a, peek T b) i32:   # WORKS: Loud may be named in a constraint
    if (a.shout() > b.shout()):
        return a.shout()
    return b.shout()

fn main() i32:
    let Box my_box = Box(7)
    my_box.shout()                  # WORKS -- unchanged by the perk's visibility
    return 0
```

Two things differ, and one does not:

| | private `perk Loud` | `public perk Loud` |
|---|---|---|
| `extend MyStruct with Loud` in another unit | [CE4011](../error-catalog.md#ce4011) | allowed |
| `@(T: Loud)` in another unit | [CE4011](../error-catalog.md#ce4011) | allowed |
| `my_box.shout()` in another unit | **allowed** | **allowed** |

The call is the row that does not move. A perk's visibility governs the **contract** — who
may implement it, and who may demand it in a constraint. It never governs a method on a type
that is already public. That is the whole content of Ruling 3, and the table is the shortest
way to say it.

**An implementation in another unit than the home of its target** (#1522). In the examples
above, `unit` declares `Box` and `extend Box with Loud`, so the method travels with `Box`.
When a unit implements a perk on a type that it does not declare (`extend i32 with Loud`,
or `extend Other with Loud` for a struct of another unit), a call of the method on that
concrete type needs an import of the implementing unit, as a public extension does (R8 of
`extension-visibility.md`). A bound (`@(T: Loud)`) does not need it: the implementation
satisfies a bound in every unit.

**The perk must also be in the unit's own scope** (#1124). Visibility decides who MAY name a
perk; scope decides where the name is written. An implementation (`extend T with P`), a
constraint (`@(T: P)`) and a pack constraint (`@(...Ts: P)`) are legal only when `P` is
declared in the unit, or its own `use` brings it, or a `public use` chain re-exports it. A
flat import gives the bare name; an aliased import gives `p.P` (`extend Dog with p.Named`).
A perk that a library declares follows the same rule at the consumer. A perk out of
scope is [CE4003](../error-catalog.md#ce4003) in every position, one time, with the import in the help: a plain `use` in
another unit does not bring it, because scope is not transitive. The predefined perks
(`Drop`, `Hashable`, `Eq`, `Ord`, `Display`) are in every scope. The check reads the scope
that every other name reads (`reject_out_of_scope_perk`, `passes/types/visibility.py`).

The practical reading: keep a perk private while it is an implementation detail you may still
want to change, because nothing outside can then depend on it. Publish it when you want other
units to implement it, and accept that its method set is API from that point on.

### Java draws the same line

An interface with no modifier is package-private. A public class may still implement it,
and the method stays callable:

```java
// package unit
interface Loud { int shout(); }              // package-private
public class Box implements Loud {
    public int shout() { return 0; }
}
```

```java
// package app
Box b = new Box();
System.out.println(b.shout());               // prints 0
```

The other half fails, exactly as in Sushi:

```java
class MyStruct implements unit.Loud { ... }
```
```
error: Loud is not public in unit; cannot be accessed from outside package
```

Java can do this because a method's visibility is declared on the class, independently of
the interface's. `Box.shout()` is public because `Box` says so.

### Rust decides it the other way, and Sushi cannot copy it

```rust
mod unit {
    trait Loud { fn shout(&self) -> i32; }   // private trait
    pub struct Box { }
    impl Loud for Box { fn shout(&self) -> i32 { 0 } }
}
let b = unit::Box::new();
b.shout();
```
```
error[E0599]: no method named `shout` found for struct `unit::Box` in the current scope
   = help: items from traits can only be used if the trait is implemented and in scope
   = help: trait `crate::unit::Loud` which provides `shout` is implemented but not reachable
```

Rust blocks the call. But Rust splits what Sushi does not:

| Rust form | Sushi form | Callable outside? |
|---|---|---|
| `impl Box { pub fn shout(&self) }` — inherent | `extend Box shout()` | yes |
| `impl Loud for Box` — trait | `extend Box with Loud` | only with `Loud` in scope |

So Rust agrees with Ruling 2 for a plain extension, and differs only on the perk form. The
mechanism it uses is `use crate::unit::Loud` — selecting one name into scope. Sushi has no
name-level import: `use "unit"` brings a whole unit, and `use "unit" as u` puts that whole
unit behind a dot. `docs/design/unit-namespaces.md` is unit-level for exactly this reason,
and its section 12 is where a selective import would be decided. Rust's rule is only
expressible on top of scope-import, and adopting it would make method availability depend
on the call site, which is the cost Ruling 2 exists to avoid.

Sushi's method model is Java-shaped — a method is found on the receiver's type, not through
a scoped bound. It therefore lands on Java's answer, and not as a compromise.

**What this gives up** is the second half of a sealed perk: you cannot say "nobody outside
may call this". The first half survives — a private perk means nobody outside may implement
it, so a method may be added to the perk later without breaking a consumer. That is what
sealing is normally used for.

## 5. The leak fence: a public thing may not name a private type

Privacy on a type is worth nothing if a public signature hands the type out anyway. Rust
answers this with E0446 (private type in public interface) and E0445 (private trait in
public interface). Sushi needs both.

<!-- docs-sweep: skip (declarations only; the sweep compiles a block with a main) -->
```sushi
struct Point:                       # private
    i32 x

perk Loud:                          # private
    fn shout() i32

public struct Box:                  # public
    Point at                        # ERROR: a public struct with a private field type

public fn origin() Point:           # ERROR: leaks Point
    return Point(0)

public fn many() List@(Point):      # ERROR: leaks Point through a type argument
    return List.new()

extend Box where() Point:           # ERROR: Box is public, so this is; Point is not
    return self.at

public fn loudest@(T: Loud)(T x) ~:  # ERROR: names a private perk in a constraint
    return ~
```

One predicate, `first_private_name` (`semantics/type_predicates.py`), is the twin of
`contains_foreign_ptr` and walks the same way. It names the offender rather than answering
yes or no, because a leak diagnostic has to say which type it is.

One runner applies it, `check_public_signatures`
(`passes/types/public_signatures.py:check_public_signatures`), over one walk of every position a signature
names. Each position carries two facts -- what declares it, and which slot it is -- and a
rule reads a set of each, so a rule with a different answer brings its own sets instead of
widening somebody else's:

| Position | Fenced | Visibility read from |
|---|---|---|
| `fn` return, error arm, parameter | yes | the function's own marker |
| Constant's type | yes | the constant's own marker |
| **Public struct field** | yes | the struct's own marker |
| **Public enum variant payload** | yes | the enum's own marker |
| Extension return and parameter | yes | the TARGET type's marker |
| Perk method return and parameter | yes | the perk's, or the target type's |
| Public generic constraint | yes ([CE3010](../error-catalog.md#ce3010)) | the declaring function's, struct's or enum's marker; an extension's TARGET type's, so a builtin target is not fenced |
| Extension or perk-implementation RECEIVER | no | it IS the gate; asking would answer itself |
| A GENERIC target (`extend@(T) Box@(T) with P`) | yes | the BASE type's marker, which is where it is written |
| A target with no declaration (`extend i32`) | no | there is no marker to inherit |

The extension guard reading its *target's* flag mirrors the function guard reading its
*own*.

The predicate stops at a named declaration. A signature hands out the names it SPELLS, and
what one of those names holds belongs to its own declaration -- so a public struct with a
private field hears [CE3009](../error-catalog.md#ce3009) once, at the field, and not again at every signature that
mentions the struct.

The runner does not run over a LIBRARY unit at all. Its signatures were fenced when the
library was built, and at the consumer its templates carry whatever the consumer's call
substituted into them -- a private type of the consumer's included.

Three codes answer the fence, and each family owns its own range:

| Code | Family | Answers |
|---|---|---|
| **[CE3009](../error-catalog.md#ce3009)** | `unit.py` | A public signature names a private type — Rust's E0446 |
| **[CE3010](../error-catalog.md#ce3010)** | `unit.py` | A public signature's constraint names a private perk — Rust's E0445 |
| **[CE4011](../error-catalog.md#ce4011)** | `perk.py` | Another unit implements or names a private perk — the perk twin of [CE3005](../error-catalog.md#ce3005) |

[CE3010](../error-catalog.md#ce3010) and [CE4011](../error-catalog.md#ce4011) both involve a private perk and are not the same error. [CE4011](../error-catalog.md#ce4011) is a
**use-site** rule: the perk is not nameable in that unit at all. [CE3010](../error-catalog.md#ce3010) is a **leak** rule:
the perk is nameable right there, in its own unit, and the signature would hand it to a unit
where it is not.

The two partition on that one question -- may the declaring unit NAME the perk -- and a
constraint answers one code or none, for every kind that carries one:

| where the constraint is written | the declaration's visibility | answer |
|---|---|---|
| another unit than the perk's | any | [CE4011](../error-catalog.md#ce4011), from the collect pass |
| the perk's own unit | public | [CE3010](../error-catalog.md#ce3010) |
| the perk's own unit | private, or an extension on a builtin | allowed |

An extension method's visibility in that table is its own marker
(`extension-visibility.md`); a perk implementation's is its TARGET type's (Ruling 2), a
generic target's its BASE type's. The collect pass drives the use-site rule once per unit off
`signature_constraints()`, the same walk the leak rule reads, so the four kinds that carry
a type parameter meet one call.

The error channel needs no special case. `fn origin() Point | E` answers
`Result@(Point, E)`, but the fence runs on the written `func.ret`, and on the error arm as a
position of its own. A bare `fn origin() Point` has no wrap at all.

[CE6103](../error-catalog.md#ce6103), in the syntax family, answers the marker Ruling 2 refuses: a perk
implementation method cannot say `public`.

A consumer cannot instantiate a public generic at a private type, because it cannot name
the type. No fence is needed there.

## 6. What this costs, measured

### A private helper method on a public type is not possible

> **Replaced** by `extension-visibility.md` R4: an extension with no marker is private to
> its unit. This section is the record of the earlier cost.

That is the only capability Ruling 2 withholds. The cost is zero:

| Multi-unit Sushi source | `extend` count |
|---|---|
| `src_sushi/compression/zlib.sushi` | 0 |
| `src_sushi/encoding/msgpack.sushi` | 0 |
| `src_sushi/toolchain/slib.sushi` | 0 |
| `src_sushi/collections/iter.sushi` | 6 |
| `toolchain/src/slib_info.sushi` | 0 |

The six `collections/iter` method combinators are deliberately PUBLIC surface on public
types, so Ruling 2 costs them nothing. Internal helpers are written as private free
functions
(`docs/design/ufcs-combinators.md`, the stated asymmetry).

Encapsulation is not lost, it moves: make the **type** private and its extensions become
unreachable for free.

### What the rule buys

`src_sushi/compression/zlib.sushi` is the case the whole ruling is for:

| Kind | Declared | Public |
|---|---|---|
| `fn` | 38 | 6 |
| `struct` / `enum` | 5 | 1 (`ZError`) |
| `const` | 8 | 0 |

`ZBits`, `ZHuff`, `ZOut` and `ZCode` are decoder state. `ZLIB_LEN_BASE`,
`ZLIB_DIST_SMALL` and six more are DEFLATE lookup tables. Of the 13 types and constants,
the module exports 1. The other 12 are private, so they can change without breaking a
consumer.

### The doc lints ignore visibility

`check_missing_docs` (`passes/docs.py`) walks `declarations(program)`
(`semantics/ast_walk.py`) with no visibility gate. [CW7002](../error-catalog.md#cw7002)-[CW7006](../error-catalog.md#cw7006) cover every declaration
whatever its visibility.

## 7. The library boundary

Only four Sushi sources cross a unit boundary with a type, and all four are marked:

| Source | Marked `public` | Correctly private |
|---|---|---|
| `encoding/msgpack.sushi` | `MsgValue`, `MpError` | `MpCursor` |
| `toolchain/slib.sushi` | `SlibError`, `SlibSizes` | — both are in public signatures |
| `compression/zlib.sushi` | `ZError` | 4 structs, 8 lookup tables |
| `collections/iter.sushi` | — | declares no types |

`.slib` production carries the gate. `_extract_public_types` (structs and enums) and
`_extract_public_bindings` (constants and variables), in `compiler/library_manifest.py`,
read the marker, as `_extract_public_functions` does, and the constant extractor reads the
library's own units alone. The manifest is an index for `--lib-info`: the consumer compiles
the units of the library, so a consumer naming a library-private type hears
[CE3005](../error-catalog.md#ce3005) from the ordinary visibility rule.

The manifest protocol is **2.3** (`docs/library-format.md`). Every record carries `unit`
(`docs/design/unit-namespaces.md` section 9). An older `.slib` is refused through the
compiler-version gate ([CE3503](../error-catalog.md#ce3503)).

**A single-unit file never notices visibility.** That is an undertaking, and it is what
the leak fence's two gates protect: an extension on a builtin inherits no marker, so it is
not fenced, and a library unit's own bodies are not fenced at the consumer at all.

## 8. What this does not decide

**Struct field privacy.** A struct is public or private as a whole. A private field would
make a struct unconstructible from outside, because Sushi has positional and named
construction and no user-defined constructor. Rust survives this only because you write
`Point::new()`. The cheaper route is a marker that hides *all* fields — the C header
idiom — and not a marker per field.

That marker exists, for the stdlib only: `public opaque struct StringBuilder:` (David,
2026-12-07). Outside the unit that declares it, an `opaque` struct cannot be constructed
with its fields (positional or named), and no field can be read, written or destructured:
[CE3025](../error-catalog.md#ce3025). Inside its unit, nothing changes. The derived
contracts (`Eq`, `Hash`, `Display`, `clone`, the drop) still work, because they are
compiler code and not a field access of the program. The reason is a rule that the fields
must keep: the bytes of `StringBuilder` are valid UTF-8 because only its methods write
them.

- The marker stands after `public` and before `struct`. `sealed` was not used, because
  section 4 already uses that word for a perk.
- Only a bundled stdlib unit may write it: [CE3024](../error-catalog.md#ce3024) in any
  other unit. No flag lifts this. The one predicate is `Unit.may_use_stdlib_internals`
  (`semantics/units.py`); `MarkerGate.stdlib` (`passes/collect/dont_panic.py`) carries it
  to the struct collector, which judges the marker, and to the stdlib-only intrinsics.
- The rule is `fields_sealed` (`semantics/visibility.py`), read from the `is_opaque` bit
  of the struct's `DeclOrigin`. The typecheck adapter is `reject_sealed_fields`
  (`passes/types/visibility.py`), and it has three callers: the construction arm
  (`_constructed_struct`, `passes/types/visit/expressions.py`), the field arm
  (`check_field`, `passes/types/visit/fields.py`) and the call through a field of a
  function type (`check_field_call`, `passes/types/visit/function_values.py`). A field
  read, a field write, a method call on a field and a destructure all go through the
  field arm. Sushi has no struct pattern, so a `match` cannot reach a field.
- The constant evaluator builds no constant of a sealed struct (`_sealed`,
  `semantics/const_eval.py`): it does not compare the arguments with the fields, and the
  construction arm gives CE3025. Thus no diagnostic tells the count or the names of the
  fields.
- The marker is part of the shape of the struct in the cache key (`_struct_signature`,
  `compiler/fingerprint.py`), and the quick test of a stdlib module for its methods
  (`_DECLARED_TYPE`, `semantics/stdlib_registry.py`) reads `public opaque struct`.
- A public form of the marker, for a program or a library, is a later decision.

**Per-unit namespacing.** Nominal identity forbids it for a TYPE (section 1), and two
units cannot each declare a private `Node`. That is a change to type identity, not
to visibility, and it is argued in `docs/design/type-identity.md`. For the other kinds,
`docs/design/unit-namespaces.md` decides: a `fn` and a `const` coexist, an `as` clause
binds an imported unit behind a dot, and a unit's scope is its own declarations plus what
its own `use` statements bring. [CE3011](../error-catalog.md#ce3011) and [CW3002](../error-catalog.md#cw3002) both cite that document.

**Sealed calls.** Section 4 gives up "nobody outside may call this". Recovering it needs a
name-level import, which Sushi does not have. That is a language feature, not a visibility
rule.

## 9. The namespace

Neither ruling here is about a marker: each is about what the namespace means when a consumer and a library reach for the same name.
The namespace is per unit (`docs/design/unit-namespaces.md`).

### 9.1 A consumer may shadow a library's export, and is told that it does

Four combinations, and none of them is a clash:

| consumer writes | library writes | answer |
|---|---|---|
| `fn f` (private) | `public fn f` | legal, **[CW3002](../error-catalog.md#cw3002)** |
| `public fn f` | `public fn f` | legal, **[CW3002](../error-catalog.md#cw3002)** |
| `fn f` (private) | `fn f` (private) | legal, nothing said |
| `public fn f` | `fn f` (private) | legal, nothing said |

Row 1 is legal, and the measurement is why. A private function is emitted with INTERNAL
linkage (`backend/functions/declarations.py`), so the consumer's `f` is invisible
outside its own object file: the consumer's call binds to the consumer's definition, and
the library's own body keeps calling its own. A library with `public fn use_value()`
returning `get_value() * 2` still returns 200 when the consumer's `get_value` returns 7.
The generic case measures the same, and it is the one that should break if any does: a
library's `public fn through@(T)` is transplanted into the consumer's compile and
monomorphized there.

The other three rows are legal because a symbol carries its unit. A collision is reported
only where it is written: [CE3012](../error-catalog.md#ce3012) answers at a bare use where two candidates are really
offered. [CE3011](../error-catalog.md#ce3011) is the TYPE rule alone: a `fn` carries the unit that declared it and each
unit's scope reads its own, so a consumer may declare a function beside a library's
private one. All four rows were
measured with a source library, and in each the consumer's call reads the consumer's
declaration while the library's own body reads its own -- `main$f` beside
`lib$flib$flib$f`, one external and one internal exactly as the marker says.

The consumer's own call resolves to the consumer's declaration, with the consumer's
signature. There is no single winner of a function name, so nothing is dropped and
nothing is booked as a loser. Shadowing an export is legal but rarely intended, so
**[CW3002](../error-catalog.md#cw3002)** says so, and `use <lib/flib> as fl` puts the export behind a dot and the shadow
away.

For a TYPE, a public name of a library stays the plain duplicate ([CE0004](../error-catalog.md#ce0004) / [CE2046](../error-catalog.md#ce2046)),
and a library's PRIVATE type is **[CE3011](../error-catalog.md#ce3011)**: type identity is nominal, so one name is one shape
and the consumer cannot have its own. A library's private CONSTANT is not refused: it is
the function rule's shape and it takes the function rule's answer, so the two coexist and
each unit reads its own. A library's PUBLIC constant stays a duplicate, because
that name is one the consumer can see and read.

A PERK follows the type's rule. `PerkTable.by_name` is flat with no per-unit view,
so one perk name is one perk per program exactly as one type name is one shape, and the
answer follows the substance: a library's private perk is **[CE3011](../error-catalog.md#ce3011)** and a public one
stays the plain duplicate ([CE4001](../error-catalog.md#ce4001)). [CE3011](../error-catalog.md#ce3011) has no note that points into a file the consumer
cannot see.

### 9.2 The perk-implementation override, and its record on the table

A consumer's `extend X with P` wins over a library's, the library's goes to
`shadowed_impls`, and the analyzer drops it from the AST so the method symbol is not
defined twice. This is not the same question as 9.1: a perk implementation is keyed by
`(type, perk)` and not by a name in a scope, and it is the sanctioned override
that `docs/design/method-resolution.md` already names.

"Which unit declared this implementation" sits on `PerkImplementationTable` beside
`implementations`, `by_type` and `by_perk`, the takeover is a method on the table, and the
owner survives the merge.

A PRIVATE perk needs nothing here: [CE4011](../error-catalog.md#ce4011) refuses `extend X with P` in another unit before
the override question arises.
