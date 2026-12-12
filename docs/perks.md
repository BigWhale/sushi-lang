# Perks

Perks are Sushi's trait/interface system that enables generic constraints and polymorphic behavior through static 
dispatch. They allow you to define behavior that multiple types can implement, enabling compile-time generic 
programming with zero runtime overhead.

## Table of Contents

- [Overview](#overview)
- [Defining Perks](#defining-perks)
- [Implementing Perks](#implementing-perks)
- [Generic Constraints](#generic-constraints)
- [Generic Functions with Perks](#generic-functions-with-perks)
- [The Predefined Perks](#the-predefined-perks)
- [Multiple Constraints](#multiple-constraints)
- [Superperks and Bundles](#superperks-and-bundles)
- [Common Patterns](#common-patterns)
- [Perk Visibility](#perk-visibility)
- [Error Codes](#error-codes)
- [Known Limitations](#known-limitations)

## Overview

Perks provide a way to:
- Define shared behavior across different types
- Constrain generic types to ensure required functionality
- Enable polymorphic functions through static dispatch
- Achieve zero-cost abstractions through monomorphization

**Key Design Principles:**
- A perk method returns a bare value (not a `Result@(T, E)`) unless it declares an error
  channel `| E`. A bare perk method body has no channel, so `??` is refused there
  ([CE0131](error-catalog.md#ce0131)). Handle a Result in the body with `match` or `.realise(default)`, or declare
  `| E` on the contract and on every implementation (see
  [Error Channels on Perk Methods](#error-channels-on-perk-methods)). A `??` inside a
  lambda in the body is legal when the lambda's type writes `| E`, because the lambda then
  has its own Result channel
- The rule is the one for every callable, a free function included: a channel exists only
  when the signature writes `| E`. A bare function is the exception, and a contract method
  that can fail, or can gain a failure later, declares `| E`. See
  [The error channel is opt-in](design/error-channel.md)
- Static dispatch only (no dynamic dispatch/vtables)
- Explicit implementations required (no structural typing). The one exception is
  the predefined `Hashable`, `Eq`, `Ord`, `Display` and `Clone`, which every type with a
  derived method satisfies (`Eq`, `Ord` and `Display` by the top-level rule; `Clone` by
  holding no resource)
- Full type checking at compile time. A generic body is checked one time, where it is
  written, and a type parameter has the methods of its constraints and nothing more (see
  [Checked generics](design/checked-generics.md))

## Defining Perks

A perk defines a set of method signatures that implementing types must provide:

```sushi
perk Describe:
    fn describe() string
    fn debug() string

perk Ranked:
    fn rank(Point other) i32
```

Five perks ship with the compiler and cannot be declared: `Hashable` (`fn hash() u64`),
`Drop` (`fn drop(poke self) ~`), `Eq` (`fn eq(Self other) bool`), `Ord`
(`fn compare(Self other) i32`) and `Display` (`fn to_str() string`). A unit that declares
any of them is **[CE4001](error-catalog.md#ce4001)**. See [The Predefined Perks](#the-predefined-perks).

A perk method that takes or gives a value of the implementing type writes `Self` (see
[`Self`: the implementing type](#self-the-implementing-type)). A parameter is a borrow by
default, as in every function. The parameter modes `nom`, `peek` and `poke` are part of the
signature, so the implementation must write the same modes as the contract.

The receiver `self` is a borrow by default too. A method that changes its receiver declares
`poke self` on the contract and on every implementation. The io contracts use this form
(see [io contracts](stdlib/io/contracts.md)).

**Rules:**
- A perk method returns a bare value, unless it declares `| E`
- Methods can access `self` implicitly
- Methods can take parameters in any of the four parameter modes
- Multiple methods can be defined in a single perk
- A perk method can be static (`static fn`): it has no receiver, and the call names the type. See
  [Static perk methods](#static-perk-methods)

## Implementing Perks

Use `extend TypeName with PerkName:` to implement a perk for a type:

```sushi
struct Point:
    i32 x
    i32 y

# Point already has a derived hash; this implementation REPLACES it.
extend Point with Hashable:
    fn hash() u64:
        let u64 hx = self.x as u64
        let u64 hy = self.y as u64
        return hx + hy

extend Point with Describe:
    fn describe() string:
        return "Point({self.x}, {self.y})"

    fn debug() string:
        return "Point(x: {self.x}, y: {self.y})"
```

A `{` in a string literal opens an interpolation hole. For a literal brace, write the escape
`\{` (and `\}` for the closing brace).

**Implementation Rules:**
- Each method of the perk with no default body must be implemented
  ([CE4005](error-catalog.md#ce4005)). A method with a default body can be omitted: see
  [Default method bodies](#default-method-bodies)
- Method signatures must match exactly: parameters, modes, return type ([CE4004](error-catalog.md#ce4004)) and error
  channel ([CE0133](error-catalog.md#ce0133))
- Can implement multiple perks for the same type
- Can access struct fields via `self`
- A name has one home: a perk method and an ordinary extension method of the same name on
  one type is [CE4007](error-catalog.md#ce4007). A name is a contract method or a convenience method, never both
- A function type cannot be the target ([CE2110](error-catalog.md#ce2110))

### `Self`: the implementing type

In a perk definition, `Self` is the type that implements the perk. It can be a parameter
type and the return type, and it can be a part of a type: `Maybe@(Self)`, `Self[]`,
`List@(Self)`, `(Self, Self)`, a function type, `peek Self` and `poke Self`.

In `extend T with P:`, `Self` is `T`, in the signatures and in the bodies. The written `T`
stays valid beside it, so an implementation can write either one. With a generic target
`extend@(T) Box@(T) with P`, `Self` is `Box@(T)`; with an array target `extend@(T) T[] with
P`, `Self` is `T[]`.

```sushi
struct Point:
    i32 x
    i32 y

perk Merge:
    fn merge(Self other) Self
    fn split() (Self, Self)
    fn pick(Self[] options) Maybe@(Self)

extend Point with Merge:
    fn merge(Self other) Self:            # Self is Point
        let Self sum = Point(self.x + other.x, self.y + other.y)
        return sum
    fn split() (Point, Point):            # the target type is also valid
        return (Point(self.x, 0), Point(0, self.y))
    fn pick(Point[] options) Maybe@(Point):
        return options.get(0)

fn combine@(T: Merge)(T a, T b) T:
    return a.merge(b)                     # the answer is T

fn main() i32:
    let Point p = combine(Point(1, 2), Point(3, 4))
    println("{p.x} {p.y}")
    return 0
```

In a generic function, a constraint gives the methods of the perk with `Self` read as the
type parameter: `a.merge(b)` above answers `T`.

`Self` is valid in these two places only. In every other place it is
**[CE4023](error-catalog.md#ce4023)**: a function, a plain extension (`extend Point twin()
Self`), a struct field and the target of an implementation. The error channel of a perk
method cannot be `Self` (`fn f() i32 | Self`), and a struct, an enum, an error type or a
perk cannot have the name `Self`. A body cannot construct a value with `Self(...)`; it
writes the type name (`Point(...)`).

### Static perk methods

`static fn` in a perk declares a method with no receiver. The implementation writes `static fn`
too. A call writes the type name before the dot: a struct, an enum, a type behind an alias
(`geo.Point.default()`), or a primitive (`i32.default()`).

```sushi
perk Default:
    static fn default() Self

struct Point:
    i32 x
    i32 y

extend Point with Default:
    static fn default() Point:
        return Point(0, 0)

extend i32 with Default:
    static fn default() i32:
        return 7

fn main() i32:
    let Point p = Point.default()
    println("{p.x} {p.y} {i32.default()}")
    return 0
```

**Rules:**
- The marker is required in the perk and in the implementation. A perk method with no
  parameters is an instance method. A disagreement of the two markers is
  [CE4014](error-catalog.md#ce4014), with a note at the contract.
- A static perk method has no `self`: `peek self`, `poke self` or `nom self` in its signature, and
  `self` in its body, are [CE0134](error-catalog.md#ce0134).
- A static perk method on an enum cannot have the name of a variant
  ([CE2103](error-catalog.md#ce2103)). It cannot have the name of a built-in static of its type
  (`f64.from_bits`, `string.from_bytes`, `char.from_u32`, `List.new`;
  [CE2097](error-catalog.md#ce2097)).
- A perk method cannot have the name of a built-in method that is chosen before a perk method:
  a method of a string, of an array or of a built-in container (`string.len`, `i32[].len`,
  `List@(T).len`; [CE2097](error-catalog.md#ce2097)). A default body that the implementation
  does not write follows the same rule. A perk method can replace a built-in that yields to a
  perk: the derived `hash()` and `clone()`, `eq`, `compare`, `to_str`, and the methods of a
  number.
- A name has one home on a type: a static perk method beside an extension static of one name is
  [CE4007](error-catalog.md#ce4007), and two perks that give one static name to one type are
  [CE4015](error-catalog.md#ce4015).
- A static method called on a value is [CE2008](error-catalog.md#ce2008); the help names the
  call on the type. An instance method called on the type is [CE2102](error-catalog.md#ce2102).
- An array target can implement a perk that has a static (`extend@(T) T[] with Default`).
  `i32[].default()` has no spelling.
- The perk rung is asked before the extension statics
  ([Method resolution](design/method-resolution.md)).

#### A static through a type parameter, `Self`, and a generic base

A generic body calls a static on its type parameter: `T.default()`. The constraints of `T`
must promise the static (a superperk of a constraint counts). Each copy of the body calls the
implementation of its type argument: a primitive, a struct, an enum, an instance of a generic
type (`Box@(i32)`) or an array (`i32[]`). An array type has no spelling before a dot, so
`T.default()`, and `Self.default()` in the implementation, are the calls of a static on an
array target.

In a perk implementation, `Self.make()` is a static call on the implementing type. On a
generic target (`extend@(T) Box@(T) with P`) `Self` is `Box@(T)`. On an enum target, `Self`
before a dot also names the variants, as the enum name does: in `extend Opt with P`,
`Self.Some(1)` is `Opt.Some(1)` and `Self.Nothing` is `Opt.Nothing`. On a generic enum target
the position gives the instance, as for `Opt.Nothing`. A type parameter (`T.Fast()`) names no
variant: its call is always a static.

A static on a generic base (`Box.default()`) follows the rule of an extension static: first
the arguments, then the declared type of the position. The bound of the implementation must
hold for the type arguments.

```sushi
perk Default:
    static fn default() Self

struct Box@(T):
    T item

extend i32 with Default:
    static fn default() i32:
        return 7

extend@(T: Default) Box@(T) with Default:
    static fn default() Box@(T):
        return Box(T.default())

fn make@(T: Default)() T:
    return T.default()

fn main() i32:
    let i32 n = make@(i32)()
    let Box@(i32) b = Box.default()
    let Box@(i32) c = make@(Box@(i32))()
    println("{n} {b.item} {c.item}")
    return 0
```

**Rules:**
- `T.x()` where no constraint of `T` gives a static `x` is [CE2102](error-catalog.md#ce2102),
  with a note at `T` and a help that names the perks that declare `static fn x`.
- A local variable named `T` hides the type parameter: `T.x()` is then a method call on the
  local.
- On a generic base, a type argument that neither an argument nor the position gives is
  [CE2060](error-catalog.md#ce2060). A type argument that does not satisfy the bound of the
  implementation is [CE4006](error-catalog.md#ce4006).
- A static contract method called on a value of `T` is [CE2008](error-catalog.md#ce2008); the
  help says to call it as `T.name(...)`.
- `Self` before a dot outside a perk implementation is [CE4023](error-catalog.md#ce4023), and
  so is a type parameter named `Self`.

### Default method bodies

A perk method, instance or static, can have a body: a default. An implementation that omits
the method gets a copy of the default, with `Self` replaced by its type. An implementation that
writes the method overrides the default. The compiler checks each default one time, at the
perk, also when no type implements the perk. In the body, `Self` is one opaque type: the body
knows of it what the perk and its superperks promise, and nothing more. A fault in a default is
reported one time, at the perk; the copies give no second diagnostic.

```sushi
error ParseError:
    Empty

perk Describe:
    fn label() string
    fn describe() string:
        return "<{self.label()}>"

perk FromStr:
    static fn parse(string s) Self | ParseError
    static fn parse_or(string s, nom Self fallback) Self:
        return Self.parse(s).realise(fallback)

perk Tagged:
    fn tag() string:
        return "tagged"

struct Point:
    i32 x

struct Line:
    i32 n

extend Point with Describe:
    fn label() string:
        return "point"

extend Line with Describe:
    fn label() string:
        return "line"
    fn describe() string:
        return "[{self.label()}]"

extend Point with Tagged

fn main() i32:
    let Point p = Point(1)
    let Line l = Line(2)
    println(p.describe())       # <point>: the copy of the default
    println(l.describe())       # [line]: the override
    println(p.tag())            # tagged
    return 0
```

`extend Point with Tagged` has no body: it is a header-only implementation. It is valid when
each method of the perk has a default. A method with no default that the implementation does
not write is [CE4005](error-catalog.md#ce4005).

**Rules:**
- A default calls the other methods of its perk (`self.label()`, `Self.parse(s)`), the methods
  and the operators of the superperks (`==` of `Eq`, `"{self}"` of `Display`), and the private
  functions of the unit of the perk.
- A default cannot read a field of `self` ([CE2106](error-catalog.md#ce2106)). It clones `Self`
  only when `Clone` is in the closure of the perk ([CE4018](error-catalog.md#ce4018)). The
  receiver is borrowed, so `return self` as an owning `Self` is
  [CE2411](error-catalog.md#ce2411).
- `??` in a default with no channel is [CE0131](error-catalog.md#ce0131). `self` in a static
  default is [CE0134](error-catalog.md#ce0134).
- `dont_panic` stands on a method with a body. On a method with no body it is
  [CE6111](error-catalog.md#ce6111).
- A doc block can stand first in the body of a default, as in a function.
- Only the perk that declares a method gives its default. A subperk that writes the name of a
  method of a superperk is [CE4015](error-catalog.md#ce4015), with a body or without one.
- An implementation that writes the method overrides the default. The override cannot call
  the default that it replaces, and there is no `override` marker. Put shared logic in a
  public function.
- Dispatch is static. A default that calls another method of the perk calls the override of
  the implementation, if it writes one.
- The copy of a default lives in the unit of the perk. So a default calls a private function
  of that unit also for a private type of another unit.
- The methods with a default are methods of the implementation, also when it omits them. An
  extension method of the same name on the type is [CE4007](error-catalog.md#ce4007), and a
  second perk that gives the type the same name is [CE4015](error-catalog.md#ce4015). The
  caret is at the perk name of the implementation.
- The predefined perks have no default bodies.

The stdlib uses these rules. The perk `Default` of [`<default>`](stdlib/core/default.md) has
the static `default()`, and `T.default()` calls it through a type parameter. The perk `Reader`
of [`<io/contracts>`](stdlib/io/contracts.md) gives the default methods `read_text(max)` and
`read_all()` to each reader.

### Error Channels on Perk Methods

A perk method can declare an error channel `| E`. The contract and every implementation
must declare the same channel ([CE0133](error-catalog.md#ce0133)). The body then spells both constructors, as a
function body does: `return Result.Ok(value)` and `return Result.Err(e)`. A bare
`return value` in a channel body is [CE2030](error-catalog.md#ce2030). `??` is legal in the body, and the call answers a
`Result@(T, E)`:

```sushi
error ReadError:
    Empty

perk Source:
    fn next_value(poke self) i32 | ReadError

struct Counter:
    i32 left

extend Counter with Source:
    fn next_value(poke self) i32 | ReadError:
        if (self.left == 0):
            return Result.Err(ReadError.Empty)
        self.left := self.left - 1
        return Result.Ok(self.left)

fn drain@(S: Source)(poke S src) i32 | ReadError:
    let i32 a = src.next_value()??
    let i32 b = src.next_value()??
    return Result.Ok(a + b)

fn main() i32:
    let Counter c = Counter(left: 3)
    println(drain(poke c).realise(-1))    # 2 + 1 = 3
    println(drain(poke c).realise(-1))    # the counter is empty: -1
    return 0
```

### A generic type may implement a perk

The target may name a type parameter, and then every instantiation the program uses gets
its own copy of the implementation:

```sushi
perk Show:
    fn show() string

struct Box@(T):
    T item

extend@(T: Display) Box@(T) with Show:
    fn show() string:
        return "boxed {self.item}"

fn render@(S: Show)(S thing) string:
    return thing.show()

fn main() i32:
    let Box@(i32) n = Box(7)
    println(render(n))
    return 0
```

A concrete type argument is a **constraint** rather than a parameter name, the same rule
an extension target follows: `extend Box@(i32) with Show` applies to `Box@(i32)` and to
nothing else, and a partially concrete target such as `extend@(U) Pair@(i32, U) with Show` is
**[CE2098](error-catalog.md#ce2098)** -- there is no partial specialization. The compiler makes no copy for an
instantiation that the program does not name.

The body puts `self.item` in a hole, so the target adds the bound `T: Display`. A
`Box@(T)` whose `T` has no `Display` then does not implement `Show`, and `render` refuses it
with **[CE4006](error-catalog.md#ce4006)**. An implementation on `Box@(T)` also inherits every bound that `Box`
declares (`struct Box@(T: Hashable)` gives the body `T: Hashable`). A bound in a target is
legal only at its top level; anywhere else it is **[CE6110](error-catalog.md#ce6110)**.

The compiler checks a template implementation one time, on the written template, and not
for each instance: the header and the body. In the body, `T` is opaque and has what its
bounds promise. So `fn f(T x) i32` against a contract `fn f(i32 x) i32` is
**[CE4004](error-catalog.md#ce4004)**, also when every instance uses `T = i32`. To implement the contract for one
instance, write the concrete target: `extend Box@(i32) with Pk`. The compiler also checks a
template that has no instance, and a concrete implementation that the program does not
use.

`Drop` is no exception: a generic target may implement it, and each instantiation's copy
carries it. A `Drop` implementation adds no bound: `extend@(T: Clone) Guard@(T) with Drop` is
**[CE4019](error-catalog.md#ce4019)**, because an instance that the bound excludes would release nothing. The orphan rule still applies and reads the target's BASE name, so only the
unit that declares `Box` may write `extend@(T) Box@(T) with Drop` (**[CE4012](error-catalog.md#ce4012)**). A wrapper
whose fields already own needs no `Drop` of its own -- destroying its fields destroys the
handle -- so declare one when the wrapper has something of its OWN to say, such as
flushing a buffer before the handle closes.

There is no specialization. A template and a concrete target of one perk on one base are
two implementations for that instance, and the second one is **[CE4002](error-catalog.md#ce4002)**, in either order,
with a note at the first. Implement the perk on the template, or on each concrete target.

### Every array may implement a perk

`extend@(T) T[] with P` is a template over the element type. It covers every dynamic array:
`i32[]`, `string[]`, a nested `i32[][]` (with `T = i32[]`) and an array of a struct. The
compiler makes the copy for an array type when the program uses that array type with the
perk:

```sushi
perk Named:
    fn name() string

extend@(T) T[] with Named:
    fn name() string:
        return "{self.len()} items"

fn show@(N: Named)(N thing) string:
    return thing.name()

fn main() i32:
    let i32[] xs = from([1, 2])
    let string[] names = from(["arthur", "ford", "trillian"])
    println(xs.name())          # 2 items
    println(show(names))        # 3 items
    return 0
```

The body may name `T`: `let T head = self[0]` holds an element. The compiler checks the
body one time, with `T` opaque, so the body can do with an element only what a bound
promises. The array form of a bound is `extend@(T: Display) T[] with P`: an array whose
element has no `Display` then does not implement `P`.

The predefined perks are legal on an array template. `Display` gives `println(xs)` and a
hole their string form. `Eq`, `Ord` and `Hashable` are read by a direct call and by an array
that a struct holds, a struct that is a `HashMap` key included. An array is not an operand
of `==` or `<` at the top level, and it is not a `HashMap` key, with an implementation or
not. A `Hashable` implementation also answers a direct `xs.hash()`.

The rules of an array extension apply: `extend i32[] with P` is ONE array type, a nested
target `extend T[][] with P` is **[CE2101](error-catalog.md#ce2101)**, and a library ships an array template. `extend@(T) T[] with Drop` is **[CE4016](error-catalog.md#ce4016)**: no unit declares an array type.

## Generic Constraints

Perks enable type constraints on generic types:

### Struct Constraints

```sushi
# Generic struct requiring Hashable
struct Container@(T: Hashable):
    T value

struct Point:
    i32 x
    i32 y

fn main() i32:
    # Valid: Point has a derived hash, so it satisfies the predefined Hashable
    let Container@(Point) c = Container(Point(10, 20))
    println(c.value.x)

    # Invalid: a struct holding a HashMap has no derived hash and no implementation,
    # so `Container@(Index)` is CE4006

    return 0
```

### Enum Constraints

```sushi
perk Describe:
    fn describe() string

enum Tagged@(T: Describe):
    One(T)
    Nothing()

enum Status:
    Active(i32)
    Inactive()

extend Status with Describe:
    fn describe() string:
        match self:
            Status.Active(n) -> return "Active: {n}"
            Status.Inactive() -> return "Inactive"

fn main() i32:
    let Tagged@(Status) t = Tagged.One(Status.Active(3))
    match t:
        Tagged.One(s) -> println(s.describe())
        Tagged.Nothing() -> println("nothing")
    return 0
```

The compiler checks a constraint at each written type. `Tagged@(i32)` is **[CE4006](error-catalog.md#ce4006)**, because
`i32` does not implement `Describe`.

## Generic Functions with Perks

Perks enable generic functions with constrained type parameters:

```sushi
# Generic function with perk constraint
fn compute_hash@(T: Hashable)(T value) u64:
    return value.hash()

struct Point:
    i32 x
    i32 y

# The override: without it, compute_hash(p) answers Point's derived hash.
extend Point with Hashable:
    fn hash() u64:
        return (self.x as u64) + (self.y as u64)

fn main() i32:
    let Point p = Point(10, 20)

    # Type inference: T inferred as Point
    let u64 h = compute_hash(p)
    println(h)  # Prints 30

    return 0
```

**Features:**
- Automatic type inference from call sites
- Compile-time constraint validation
- Zero runtime overhead through monomorphization
- Works with structs, enums, and primitives

## The Predefined Perks

Six perks ship with the compiler. None needs an import, none can be declared
(**[CE4001](error-catalog.md#ce4001)**), and no alias holds them: `sh.Hashable` is **[CE2001](error-catalog.md#ce2001)**, as `sh.Drop` is.

| Perk | Contract |
|------|----------|
| `Drop` | `fn drop(poke self) ~` |
| `Hashable` | `fn hash() u64` |
| `Eq` | `fn eq(Self other) bool` |
| `Ord` | `fn compare(Self other) i32` (negative, zero or positive) |
| `Display` | `fn to_str() string` |
| `Clone` | `fn clone() Self` |

An implementation of `Eq` or `Ord` writes its own type or `Self` where the contract says
`Self`, as for a perk that you write (see
[`Self`: the implementing type](#self-the-implementing-type)). A generic target writes its own instantiation. A mismatch is **[CE4004](error-catalog.md#ce4004)**, and its help
prints the contract with the target filled in.

```sushi
struct Point:
    i32 x
    i32 y

struct Box@(T):
    T value
    i32 tag

extend Point with Eq:
    fn eq(Point other) bool:
        return self.x == other.x

extend@(T) Box@(T) with Eq:
    fn eq(Box@(T) other) bool:
        return self.tag == other.tag

fn main() i32:
    let Box@(i32) a = Box(1, 7)
    let Box@(i32) b = Box(2, 7)
    println(Point(1, 2) == Point(1, 9))        # true: the override decides
    println(a.eq(b))                           # true
    return 0
```

**`Drop`** (`fn drop(poke self) ~`) declares a resource: a type that implements it
owns something RAII must release, whatever its fields say. It is documented with
[memory management](memory-management.md).

**`Eq`, `Ord` and `Display`** are derived for every struct and enum from what it holds.
The design is in [Derived contracts](design/derived-contracts.md).

- `==` and `!=` read `Eq`. `<`, `<=`, `>` and `>=` read `Ord`. An interpolation hole,
  `print` and `println` read `Display`.
- **The implementation is the override.** It wins in every position: the operator, a field
  of another derived method, `contains` and `index_of`, a `HashMap` key and `print`.
- **Not derived:** a type that holds a function value, a `ptr`, a closure, an iterator or a
  `HashMap@(K, V)`. An implementation gives such a type the contract. A constraint on it
  is **[CE4006](error-catalog.md#ce4006)**.
- **Constraints follow the top-level rule.** `bool` satisfies `Eq` and `Display`. It does not
  satisfy `Ord`, because a bare bool has no order. A bool FIELD orders `false` before `true`.
- **Methods:** `a.eq(b)` and `a.compare(b)` exist on every struct, enum and primitive. `x.to_str()`
  exists on every struct and enum. A wrong argument type is **[CE2006](error-catalog.md#ce2006)**.
- **`Ord` has the superperk `Eq`.** A body with `@(T: Ord)` can use `==` and `!=`. A type
  with an explicit `Ord` and no `Eq` (written or derived) is
  **[CE4022](error-catalog.md#ce4022)**; a struct or an enum derives `Eq`, so it is valid
  there. You keep `compare` and `==` consistent: the compiler does not check it.
  `Eq` declares `eq`, so a perk with a method `eq` in the same closure as `Ord` is
  **[CE4015](error-catalog.md#ce4015)** (`@(T: Ord + Same)`, `perk Ranked: Ord:` with
  `fn eq`). A type can implement both perks.
- **One home per name.** Two perks that give one type a method of the same name are
  **[CE4015](error-catalog.md#ce4015)**. A derived method is not a home: a type can implement a user perk that provides
  `compare`. An explicit `a.compare(b)` then reads that implementation, and `<` still reads
  `Ord`.

The rules of the order, the float equality and the text format are in the
[Language Reference](language-reference.md#comparison).

**`Hashable`** (`fn hash() u64`) is the contract of the derived `hash()`. The rule
is NOMINAL and it reads one perk: a type satisfies `Hashable` when the compiler
derives a `hash()` for it, or when the type implements the perk itself.

- **Satisfied by derivation:** the twelve primitives, `string`, and every struct,
  enum and array whose parts the compiler can hash -- a `List@(T)` and an `Own@(T)`
  hash what they hold. No `extend ... with Hashable` is written, and none is needed.
- **Not satisfied:** a type the derive pass refuses -- a struct holding a
  `HashMap@(K, V)`, a `ptr`, or a function value. A constraint on it is **[CE4006](error-catalog.md#ce4006)**,
  exactly as for any other perk.
- **Overridable:** `extend T with Hashable: fn hash() u64:` REPLACES the derived hash
  everywhere (see [method resolution](design/method-resolution.md)). It also satisfies
  the constraint for a type the derive pass refuses. It gives a hash only: it does not
  make the type comparable, so a type with no equality (for example, a struct with
  a function-typed field) is still not a `HashMap` key (**[CE2055](error-catalog.md#ce2055)**), unless it also
  implements `Eq` (see
  [Key Requirements](stdlib/collections/hashmap.md#key-requirements)).

**`Clone`** (`fn clone() Self`) is the promise that `.clone()` is legal. A type satisfies
it when it holds no resource: it is not a `Drop` type, and no field, element or payload
holds one. So every primitive, `string`, array, `List@(T)` and plain struct satisfies it,
and a `File` or a struct that holds a `File` does not. The built-in `.clone()` is the
contract, so there is nothing to override: `extend X with Clone` is **[CE4017](error-catalog.md#ce4017)**. A generic
body that clones a `T` writes `@(T: Clone)`; without it, the clone is **[CE4018](error-catalog.md#ce4018)**. A handle
gets a second owner with `.share()`, not with `.clone()`.

```sushi
struct Point:
    i32 x
    i32 y

fn pair_of@(T: Clone)(T value) (T, T):
    return (value.clone(), value.clone())

fn main() i32:
    let (Point, Point) p = pair_of(Point(1, 2))
    let (string, string) s = pair_of("towel")
    println("{p.0.x} {s.1}")      # 1 towel
    return 0
```

A perk of your own follows the ordinary rule: only an explicit implementation
satisfies it. `perk Hashy: fn hash() u64` is not satisfied by `i32`, because the
compiler matches the perk's NAME and never its shape.

```sushi
struct Point:
    i32 x
    i32 y

fn compute_hash@(T: Hashable)(T value) u64:
    return value.hash()

fn main() i32:
    # All satisfy Hashable by derivation - no implementation is written
    let u64 h1 = compute_hash(42)               # i32
    let u64 h2 = compute_hash("test")           # string
    let u64 h3 = compute_hash(true)             # bool
    let u64 h4 = compute_hash(Point(1, 2))      # a plain struct
    println("{h1} {h2} {h3} {h4}")

    return 0
```

## Multiple Constraints

Types can require multiple perk implementations using the `+` operator:

```sushi
perk Describe:
    fn describe() string

# Multiple constraints on struct
struct Processor@(T: Hashable + Describe):
    T item

# Multiple constraints on function
fn process@(T: Hashable + Describe)(T item) ~:
    let u64 h = item.hash()
    let string s = item.describe()
    println("Hash: {h}")
    println("Description: {s}")

struct Point:
    i32 x
    i32 y

extend Point with Hashable:
    fn hash() u64:
        return (self.x as u64) + (self.y as u64)

extend Point with Describe:
    fn describe() string:
        return "Point({self.x}, {self.y})"

fn main() i32:
    let Point p = Point(10, 20)
    process(p)
    return 0
```

## Superperks and Bundles

A perk can name other perks as its superperks. Write them after a colon, as in a
constraint: `perk Loud: Named:`. The second colon opens the body. A type that implements
`Loud` must also satisfy `Named`, and a constraint `T: Loud` gives a generic body the
methods of `Loud` and of `Named`.

```sushi
perk Named:
    fn name() string

perk Loud: Named:
    fn volume() i32

fn label@(U: Named)(U x) string:
    return "({x.name()})"

fn shout@(T: Loud)(T x) string:
    return "{x.name()}! {label(x)} {x.volume()}"

struct Dog:
    i32 v

extend Dog with Loud:
    fn volume() i32:
        return self.v

extend Dog with Named:
    fn name() string:
        return "rex"

fn main() i32:
    println(shout(Dog(9)))
    return 0
```

The rules:

- `perk A: B + p.C` names the direct superperks of `A`. A qualified name (`p.C`, through
  `use ... as p`) is valid. The relation is transitive: with `perk C: B` and `perk B: A`,
  `T: C` gives the methods of `A`, `B` and `C`.
- A constraint `T: A` promises all the superperks of `A`: their methods, the operators of
  `Eq` and `Ord`, the `Display` hole in a string, `.clone()` of `Clone`, the `hash()` of
  `Hashable`, and a call to another generic function that asks for a superperk.
- `extend X with A` requires that `X` satisfies each direct superperk of `A`
  ([CE4022](error-catalog.md#ce4022)). A written implementation counts, and so does a
  derived contract: a struct derives `Eq`, `Ord`, `Display`, `Hashable` and `Clone` from its
  fields. There is no implied implementation. The order of the `extend` blocks does not
  matter.
- A method has one home: the perk that declares it. A subperk cannot declare a method of a
  superperk again, and two perks of one closure cannot declare one method name
  ([CE4015](error-catalog.md#ce4015)). A diamond (`D: B + C`, `B: A`, `C: A`) has `A` one
  time, and is valid.
- A cycle of superperks (`perk A: B`, `perk B: A`) is [CE4021](error-catalog.md#ce4021).
  `Drop` cannot be a superperk ([CE4024](error-catalog.md#ce4024)).
- A superperk follows the visibility rules of a constraint: it must be in the scope of the
  unit ([CE4003](error-catalog.md#ce4003)), it cannot be a private perk of another unit
  ([CE4011](error-catalog.md#ce4011)), and a public perk cannot extend a private perk
  ([CE3010](error-catalog.md#ce3010)).

A **bundle** is a perk with superperks and no methods of its own. It has no body. A bundle
is nominal: a type that has all the superperks does not have the bundle until it writes a
header-only implementation, `extend Point with Key`, with no colon and no body.

```sushi
perk Key: Hashable + Eq

struct Point:
    i32 x
    i32 y

extend Point with Key

fn same@(T: Key)(T a, T b) bool:
    return a == b and a.hash() == b.hash()

fn main() i32:
    println("{same(Point(1, 2), Point(1, 2))}")
    return 0
```

A header-only implementation of a perk that declares a method is
[CE4005](error-catalog.md#ce4005). A perk with no methods and no superperk is not valid.

## Common Patterns

### Hashable Pattern

A key type has a derived hash already; implement the predefined `Hashable` to
replace it (a `HashMap` uses the implementation for its keys):

```sushi
struct CustomKey:
    i32 id
    string name

extend CustomKey with Hashable:
    fn hash() u64:
        let u64 id_hash = self.id as u64
        let u64 name_hash = self.name.hash()
        return id_hash * 31 + name_hash
```

### Display Pattern

A struct already prints with a derived `Display`. Implement the predefined `Display` to
replace the text. The replacement applies to a hole, `print` and `println`, and to a field
of another type:

```sushi
struct User:
    string name
    i32 age

extend User with Display:
    fn to_str() string:
        return "{self.name} (age {self.age})"

fn show@(T: Display)(T item) ~:
    println(item)

fn main() i32:
    show(User("Arthur", 42))             # Arthur (age 42)
    return 0
```

### Ordering Pattern

A struct already orders by its fields in declaration order. Implement the predefined `Ord`
to change the rule, and `Eq` to change equality. A comparison of two values reads it:

```sushi
struct Score:
    i32 value

extend Score with Ord:
    fn compare(Score other) i32:
        if (self.value < other.value):
            return -1
        if (self.value > other.value):
            return 1
        return 0

fn find_max@(T: Ord)(nom T a, nom T b) T:
    if (a >= b):
        return a
    return b

fn main() i32:
    println(find_max(nom Score(3), nom Score(9)).value)    # 9
    return 0
```

### Multiple Perks Pattern

Implementing multiple perks for rich functionality:

```sushi
perk Describe:
    fn describe() string

perk Ranked:
    fn rank(Point other) i32

struct Point:
    i32 x
    i32 y

extend Point with Hashable:
    fn hash() u64:
        return (self.x as u64) + (self.y as u64)

extend Point with Describe:
    fn describe() string:
        return "({self.x}, {self.y})"

extend Point with Ranked:
    fn rank(Point other) i32:
        let i32 self_sum = self.x + self.y
        let i32 other_sum = other.x + other.y
        if (self_sum < other_sum):
            return -1
        if (self_sum > other_sum):
            return 1
        return 0

fn main() i32:
    let Point p1 = Point(10, 20)
    let Point p2 = Point(15, 10)

    println(p1.describe())
    let u64 h = p1.hash()
    let i32 cmp = p1.rank(p2)
    println("{h} {cmp}")

    return 0
```

## Perk Visibility

A perk is private by default, as every declaration is. Write `public perk` to export it.
What a private perk hides is the CONTRACT:

- Another unit cannot implement a private perk or constrain a type parameter with it
  ([CE4011](error-catalog.md#ce4011)). A method that the perk provides stays callable, because a unit that can name the
  type can call what the type implements.
- A public declaration cannot constrain a type parameter with a private perk of its own unit
  ([CE3010](error-catalog.md#ce3010)), because the caller would have to name a perk that it cannot see.
  For the same reason, a public perk cannot extend a private perk.

An implementation (`extend T with P`) carries no `public` marker. It is unique in the
program, one for each pair of type and perk, and it satisfies a bound in every unit. A call
of its method on a concrete type follows R8 of
[Extension visibility](design/extension-visibility.md): an implementation in the unit that
declares the type travels with the type, and an implementation in another unit needs an
import of that unit (`i32.default()` needs `use <default>`), else the call is
[CE3022](error-catalog.md#ce3022). A call through a type parameter needs no import.

## Error Codes

Perk-related compiler errors:

| Code | Description | Example |
|------|-------------|---------|
| [CE4001](error-catalog.md#ce4001) | Duplicate perk definition | Declaring `Describe` twice, or declaring `Hashable`, `Drop`, `Eq`, `Ord`, `Display` or `Clone`, which the compiler predefines |
| [CE4002](error-catalog.md#ce4002) | Type already implements perk | Two `extend Point with Hashable:` blocks, or `extend@(T) T[] with P` and `extend i32[] with P` |
| [CE4003](error-catalog.md#ce4003) | Unknown perk, or a perk out of the unit's scope | `extend Point with UnknownPerk:`, or `@(T: Named)` where only another unit imports `Named` |
| [CE4004](error-catalog.md#ce4004) | Method signature mismatch | Wrong parameter types, modes or return type; also a template header that does not match for every `T` |
| [CE4005](error-catalog.md#ce4005) | Missing required method | Perk defines `hash()` with no default body, and the implementation lacks it |
| [CE4006](error-catalog.md#ce4006) | Type doesn't implement required perk | `Container@(T: Hashable)` used with a type that is not `Hashable`. Reported one time, at the type that names the instantiation, with a note at the constraint |
| [CE4017](error-catalog.md#ce4017) | `Clone` implemented by hand | `extend Point with Clone:`; the compiler decides `Clone` |
| [CE4018](error-catalog.md#ce4018) | Clone of a type parameter with no `Clone` | `x.clone()` in `fn f@(T)(T x)` |
| [CE4019](error-catalog.md#ce4019) | `Drop` with a bound in its target | `extend@(T: Clone) Guard@(T) with Drop:` |
| [CE2124](error-catalog.md#ce2124) | Bound on a name that is a type | `extend@(Point: Clone) Box@(Point) m()` |
| [CE6110](error-catalog.md#ce6110) | Bound outside the top level of a target | `fn f@(T)(Box@(T: Clone) b)` |
| [CE4007](error-catalog.md#ce4007) | Method name conflict | A perk method and an extension method of the same name on one type |
| [CE4010](error-catalog.md#ce4010) | Perk cannot have type parameters | `perk Conv@(T):`, or `fn show@(U)(U x)` in an implementation |
| [CE4011](error-catalog.md#ce4011) | Private perk used from another unit | `extend Box with other.PrivatePerk:`, or `@(T: other.PrivatePerk)` |
| [CE4012](error-catalog.md#ce4012) | `Drop` implemented outside the declaring unit | `extend lib.Handle with Drop:` in a consumer |
| [CE4016](error-catalog.md#ce4016) | `Drop` on a type that no unit declares | `extend i32[] with Drop:`, `extend@(T) T[] with Drop:`, `extend string with Drop:` |
| [CE4015](error-catalog.md#ce4015) | Method name with two homes | `extend Score with Ord:` and `extend Score with Ranked:` that both provide `compare`; also `@(T: A + B)` where `A` and `B` both declare one method name; also `perk Loud: Named:` that declares a method of `Named` again |
| [CE4021](error-catalog.md#ce4021) | A cycle of superperks | `perk A: B:` and `perk B: A:` |
| [CE4022](error-catalog.md#ce4022) | A superperk that the target does not satisfy | `extend Dog with Loud:` with `perk Loud: Named` and no `Named` for `Dog` |
| [CE4024](error-catalog.md#ce4024) | `Drop` as a superperk | `perk Gone: Drop:` |
| [CE4014](error-catalog.md#ce4014) | The static marker of the contract and of the implementation do not agree | `static fn get() i32` in an implementation of `fn get() i32` |
| [CE4023](error-catalog.md#ce4023) | `Self` in a wrong place | `extend Point twin() Self`, `fn f(Self p)`, `fn f() i32 \| Self` in a perk, `struct Self`, `fn f@(Self)()`, `Self.make()` in a function |
| [CE0133](error-catalog.md#ce0133) | Error channel mismatch | The contract declares `| E` and the implementation does not, or the two channels differ |
| [CE2110](error-catalog.md#ce2110) | Function type as the target | `extend fn(i32) -> i32 with Show:` |
| [CE3010](error-catalog.md#ce3010) | Private perk in a public constraint or superperk list | `public fn f@(T: MyPrivatePerk)(T x) ~`, `public perk Loud: MyPrivatePerk:` |

## Known Limitations

### 1. No Generic Perks

Perks cannot have type parameters. Declaring one is a compile error:

```sushi
# NOT supported
perk Iterator@(Item):
    fn next() Maybe@(Item)
# CE4010: perk Iterator cannot have type parameters
```

The rule applies to an implementation method too: it cannot declare type parameters of its
own (`fn show@(U)(U x) i32:` inside `extend Box with Shown:`), because the contract has no
slot to match them against. That is the same **[CE4010](error-catalog.md#ce4010)**. In the perk declaration itself,
`fn make@(U)(U x) i32` is a parse error (**[CE6001](error-catalog.md#ce6001)**). A generic method is a plain
extension method: `extend Box pick@(U)(U x) i32:`.

Iteration needs no perk. `foreach` walks any type that has a `next()` method that answers
`Maybe@(T)`. The compiler finds that method by name, not through a contract. See
[Iteration (design)](design/iteration.md), ruling 1.

### 2. No `Self(...)`, and No Static on an Array Type Name

A body cannot construct a value with `Self(...)`; it writes the type name. An array type has no
spelling before a dot (`i32[].default()`): a static of an array target is called through a type
parameter (`T.default()`).

## Best Practices

1. **Keep perks focused**: Each perk should represent a single cohesive concept
2. **Use descriptive names**: `Hashable`, `Describe`, `Ranked` clearly indicate purpose
3. **Minimize method count**: Fewer methods = easier to implement
4. **Document constraints**: Make it clear what perks are required for generic types
5. **Lean on the predefined perks**: a type the compiler can hash, compare or print needs no implementation of `Hashable`, `Eq`, `Ord` or `Display`
6. **Test thoroughly**: Verify implementations work with generic functions

## See Also

- [Generics](generics.md) - Generic types and monomorphization
- [Perk contracts (design)](design/perk-contracts.md) - The rulings for `Self`, superperks, statics and default bodies
- [Language Reference](language-reference.md) - Complete syntax reference
- [Examples](examples/README.md) - Working code examples
