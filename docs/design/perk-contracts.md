# Perk contracts

Status: **DONE** (#1473-#1477). The rulings are David's, of 2026-12-09. The status table below
shows what is built, and it names the follow-up issues that hold the defects found on the way.

A perk is a named contract: a set of method signatures that a type implements with
`extend T with P:`. Before this work, a perk could not name the implementing type, extend another
perk, hold a static method, or hold a method body. This record closes those four
gaps. It is the normative source for the rules, and the code comments and the user docs cite
its rulings by id (PC1 and so on).

## Scope

In scope:

- `Self`: the implementing type, named in a perk and in a perk implementation.
- Inheritance: `perk Loud: Named`, and bundles: `perk Key: Hashable + Eq`.
- The predefined `Ord: Eq`.
- A static method in a perk (`static fn default() Self`, `T.default()`).
- A default method body, instance or static, and the header-only implementation.

Out of scope:

- A type parameter on a perk (`perk Foo@(T)`). It stays [CE4010](../error-catalog.md#ce4010).
- An associated type.

## Status

| Rule group | Section | Status |
|---|---|---|
| `Self` | 2.1 | done (#1473) |
| Inheritance | 2.2 | done (#1474) |
| Bundles | 2.2 | done (#1474) |
| Predefined `Ord: Eq` | 2.2 | done (#1474) |
| Statics on a concrete type | 2.3 | done (#1475, step (a)): the declaration, the implementation, the call on a struct, an enum, a type behind an alias and every primitive; an array target implements a perk with a static |
| Statics on a type parameter, a generic base, an array target | 2.3 | done (#1475, step (b)): `T.default()` (the superperk closure included), `Self.x()` in an implementation, the #573 rule for `Box.default()`, an array and a generic instance as the type argument; a type parameter named `Self` is CE4023 (PC23) |
| Default bodies | 2.4 | done (#1476): the syntax and the check one time at the perk (step (a)); the copy for an implementation that omits a default, for the four shapes, and the default slot of the table (step (b)) |
| Header-only implementation | 2.4 | done: for a bundle (PC3, #1474) and for a perk whose methods all have a default (#1476) |
| `<default>` (PC12) | 1 | done (#1477): `public perk Default: static fn default() Self` and its implementations for the standard types, in the Sushi-source module `<default>` |
| `Reader` defaults (PC11) | 1 | done (#1477): `read_text` and `read_all` are default methods of `Reader`; the forwarding extensions and the free functions of those names are deleted. Later (2026-12-17): `read`, `readch` and `read_all_bytes` of `Reader`, `write`, `writeln` and `flush` of `Writer`, and `tell` of `Seek` are defaults too; each perk has one primitive method (`read_bytes`, `write_bytes`, `seek`), and `BufWriter.write_line` is removed |
| Libraries | 3.1 | done (#1477): the manifest records the superperks as written, the static marker and the default marker; `--lib-info` prints them in both halves; the fixtures are `tests/libs/perks/` |

These follow-up issues are fixed on the branch: #1489 (an extension static with the name of a
built-in static), #1490 (an implementation cannot name its target through an alias), #1492 (a
CE4015 refusal silences CE2008 of another instance: a refusal of a concrete implementation is
now keyed by its instance), #1493 (CE4015 two times for a subperk), #1494 (a type parameter and
an alias of one name before a dot: now CE3026), #1495 (a false CE4004 for a name declared three
times), #1496 (the CE4004 help drops `static` and the receiver mode), #1497 (the CE2060 wording
for a static), #1501 (a refusal by a template of another perk: every refusal path of a perk
implementation records its methods, the defaults that it omits included), #1504 (a perk
method with the name of a built-in method gives CE0007), #1505 (CE0000 for a growing instance
of a generic target: the method copies of a perk template, its default copies included, are
links of the CE0151 chain) and #1491 (the mute of a refused derived `Ord` names the held type
that the derived walk names), #1498 (the cache key of a perk and the receiver mode), #1499
(one static ladder), #1500 (`providing_perk` and the array base key) and #1502 (the superperk
wording of CE3010 and CE4011).

## 1. The rulings

| Id | Ruling |
|---|---|
| **PC1** | `Self` is valid in a perk definition and in `extend T with P:`, in signatures and in bodies. In an implementation, `Self` is the target type, and the written target type stays valid. `Self` anywhere else is [CE4023](../error-catalog.md#ce4023) |
| **PC2** | `\| Self` in the error channel of a perk method is refused ([CE4023](../error-catalog.md#ce4023)). Revisit it with a perk for error types |
| **PC3** | A header-only implementation `extend T with P`, that ends at the newline, is valid. If the perk has a required method (a method with no body), it is [CE4005](../error-catalog.md#ce4005) |
| **PC4** | A perk with no methods of its own is valid when it names at least one superperk (`perk Key: Hashable + Eq`). It is a bundle, and it is NOMINAL: a type writes `extend Point with Key`. A perk with no methods and no superperk stays refused. This amends R3 of [Checked generics](checked-generics.md) |
| **PC5** | The predefined `Ord` has the superperk `Eq`. `@(T: Ord)` then allows `==`. This amends R3 of Checked generics |
| **PC6** | A perk with a static method can be implemented on an array target. `T.default()` reaches it through monomorphization. A direct call on an array type (`i32[].default()`) has no spelling for now |
| **PC7** | A perk static on a generic base (`Box.default()`) follows the rule of the extension statics (#573): first the arguments, then the declared type, else [CE2060](../error-catalog.md#ce2060). The bound of the implementation is checked ([CE4006](../error-catalog.md#ce4006)) |
| **PC8** | A static perk method can have a default body. It calls the other statics through `Self.x()`. `self` in it is [CE0134](../error-catalog.md#ce0134) |
| **PC9** | An override cannot call the default that it replaces. Reusable logic goes in a public function. There is no `override` marker |
| **PC10** | The predefined perks get no default bodies. Revisit this with the operator perks. The stdlib can add free generic functions |
| **PC11** | `Reader` gets default bodies (`read_all`, and `read_text` where the contract allows it). This is a consumer of the rules, in the last phase |
| **PC12** | `Default` is a perk of a Sushi-source stdlib module `<default>`. This is a consumer of the rules, in the last phase |
| **PC13** | A method has one home: the perk that declares it. A subperk that writes the name of a superperk method is [CE4015](../error-catalog.md#ce4015), with a body or without one |
| **PC14** | The `static fn` marker is required, in the perk and in the implementation. A perk method with no parameters is an instance method (`fn to_str() string`), so "static" cannot be inferred. A disagreement is [CE4014](../error-catalog.md#ce4014) |
| **PC15** | The supertrait spelling is the colon: `perk Loud: Named:` (with a body) and `perk Key: Hashable + Eq` (header-only) |
| **PC16** | An implementation of a subperk needs an explicit implementation of each direct superperk. A derived contract counts. There is no implied implementation |
| **PC17** | `Drop` cannot be a supertrait ([CE4024](../error-catalog.md#ce4024)). A `P: Drop` bound would make `drop()` callable through `T: P`, which [CE4020](../error-catalog.md#ce4020) forbids |
| **PC18** | A default copy lives in the unit of the PERK, not in the unit of the implementor |
| **PC19** | Dispatch is static. A default that calls another method of the perk reaches the override of the implementor, if there is one |
| **PC20** | A constructor call `Self(...)` is not in this work. A body writes the type name to construct. An opaque `Self` (a default body) cannot construct in any case |
| **PC21** | A perk static is asked before an extension static: the rule "built-in beats perk beats extension" of [Method resolution](method-resolution.md) holds |
| **PC22** | Every primitive type name can stand before a dot: the ten number types, `bool`, `char` and `string` (`i32.default()`, `bool.default()`). Before this rule, only `f32`, `f64`, `string` and `char` could. Rust (`i32::default()`) and Swift (`Int.zero`) accept every type name |
| **PC23** | A type parameter cannot be named `Self` (`struct Box@(Self)`, `fn f@(Self)()`, `extend@(Self) Box@(Self)`): [CE4023](../error-catalog.md#ce4023) at the type parameter, with a help to rename it. A use of `Self` in that declaration gets no second CE4023 (ruling of 2026-12-10) |

### Other languages

- **Rust**: `trait Loud: Named` is the model of PC15 and PC16. `trait Ord: Eq` is the model of
  PC5; the user keeps `compare` and `==` consistent, as in Rust. A Rust default method cannot be
  called from the override that replaces it (PC9). A trait with `Self` in a signature and an
  associated function with no receiver are the models of PC1 and of the statics.
- **Swift**: a protocol inherits with the colon, and `Self` names the conforming type.
- **Go**: an interface embeds other interfaces, and a method has one name in the whole set. This
  is the model of PC13. Go has no `Self` and no default method; Sushi does not follow it there.
- **Python**: a `Protocol` or an abstract base class can hold default methods, and a subclass can
  call the parent version through `super()`. Sushi does not follow it (PC9): dispatch is static,
  and there is no `super`.

## 2. The rules

### 2.1 `Self`

```sushi
struct Point:
    i32 x
    i32 y

perk Merge:
    fn merge(Self other) Self
    fn split() (Self, Self)
    fn pick(Self[] options) Maybe@(Self)

extend Point with Merge:
    fn merge(Self other) Self:            # Self = Point
        return Point(self.x + other.x, self.y + other.y)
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

- In a perk definition, `Self` names the implementing type. It can stand in a parameter, in the
  return type, and nested in a type: `Maybe@(Self)`, `Self[]`, `List@(Self)`, `(Self, Self)`, a
  function type.
- In `extend T with P:`, `Self` is `T`, in the signatures and in the bodies. It is valid as a type
  and, when perk statics exist (2.3), as a static receiver (`Self.x()`). With a generic target,
  `Self` is `Box@(T)`.
- `| Self` in the channel of a perk method is CE4023 (PC2).
- `Self` anywhere else (a plain extension, a function, a struct) is CE4023. The help names the
  valid places. A declaration named `Self` (`struct Self`, `enum Self`, `error Self`, `perk Self`)
  is CE4023.

`Self` is the type kind `ReceiverType`; the predefined `Eq`, `Ord` and `Clone` write it in their
contracts too. The collect pass puts the target type in its place in each perk implementation,
before the body passes, and then refuses each `Self` that is left outside a perk (CE4023). Through
a constraint `@(T: P)`, `Self` is `T`. The contract check fills the target in, at every depth,
and the help of [CE4004](../error-catalog.md#ce4004) prints the contract with the target in the place of `Self`.

### 2.2 Inheritance

```sushi
perk Named:
    fn name() string

perk Loud: Named:
    fn volume() i32

perk Key: Hashable + Eq                   # a bundle: header-only, nominal

fn shout@(T: Loud)(T x) string:
    return "{x.name()}!"                  # Named's method through the closure
```

- `perk A: B + p.C` declares the direct superperks. The relation is transitive. A cycle is
  [CE4021](../error-catalog.md#ce4021).
- `extend X with A` requires that `X` satisfies each direct superperk (PC16). A written
  implementation or a derived contract counts. A missing one is
  [CE4022](../error-catalog.md#ce4022), with a note at
  the superperk in `perk A: B`. The order of the `extend` blocks does not matter.
- A constraint `T: A` also promises the whole closure: its methods, its operators, the `Display`
  holes, `Clone`, `Hashable`, the statics (when they are built, 2.3), and the satisfaction
  of a call to another generic (`f@(U: B)`).
- A method has one home (PC13). A subperk that declares the name of a superperk method is
  [CE4015](../error-catalog.md#ce4015). Two different perks of one closure that declare one name
  are CE4015. A diamond (`D: B + C`, `B: A`, `C: A`) has `A` one time in the closure and gives no
  CE4015.
- A perk with no methods must name a superperk (PC4). A bundle is nominal.
- `Drop` as a supertrait is [CE4024](../error-catalog.md#ce4024) (PC17).
- The predefined `Ord` has the superperk `Eq` (PC5). `@(T: Ord)` allows `==` and `!=`. A type
  with an explicit `Ord` and no `Eq` (written or derived) is CE4022. A struct or an enum
  derives `Eq` from its fields, so `extend Score with Ord` on it is valid. The user keeps
  `compare` and `==` consistent; the compiler does not check it. `Eq` is in the closure of
  `Ord`, so a perk that declares `eq` beside `Ord` in one closure (`@(T: Ord + Same)`, or
  `perk Ranked: Ord:` with `fn eq`) is CE4015. A type can implement both perks.

R3 of [Checked generics](checked-generics.md) allows bundles (PC4), and `Ord` gives `Eq` (PC5).

The compiler implements these rules as follows. The collect pass reads the superperks of each
perk of a unit after it collects the definitions of the unit, and before any closure walk: a
cycle (CE4021) and a `Drop` superperk (CE4024) are reported there, and their edges are cut. Then
it checks the one home of each method in the hierarchy (CE4015). `PerkTable.superperks_of` and
`PerkTable.closure` are the one walk of the edges. An opaque type parameter carries the
superperks of its constraints in `TypeParameter.implied`, and `promises` reads both fields.
`satisfies(X, A)` requires each perk of the closure of `A`, so a call or a type refuses a type
that lacks a superperk. That refusal gives no CE4006: the fault is the implementation's, and
CE4022 is its one diagnostic. A type with a DERIVED `Ord` that holds a type with a written `Ord` and no `Eq` has no implementation of its own to blame: the refusal is kept against each type with a written `Ord` and no `Eq`, and the CE4022 at it is the one diagnostic, with no CE4006. CE4022 asks whether the target has each direct superperk itself
(`holds_own`), so a missing perk is reported one time, at the implementation that names it
directly (with `C: B` and `B: A`, a missing `A` is reported at `extend X with B`, not at
`extend X with C`). The typecheck pass reports CE4022 at the implementation, on a
concrete target and on the opaque target of a template. The analysis can stop at a refused
instance before the typecheck pass, so the analyzer reports the CE4022 of each muted refusal
that no pass reported (`PerkTable.unmet`, one diagnostic for each implementation and
superperk); a muted refusal in a build with no error is an internal error. An instance of a
generic type that no unit reaches (`extend Box@(string) with Key`) is interned in an overlay
for the check, so it is judged as if it were used.

### 2.3 Statics

```sushi
perk Default:
    static fn default() Self

struct Point:
    i32 x
    i32 y

struct Box@(T):
    T item

extend i32 with Default:
    static fn default() i32:
        return 0

extend Point with Default:
    static fn default() Point:
        return Point(0, 0)

extend@(T: Default) Box@(T) with Default:
    static fn default() Box@(T):
        return Box(T.default())

extend@(T) T[] with Default:
    static fn default() T[]:
        return from([])

fn make@(T: Default)() T:
    return T.default()

fn main() i32:
    let Point p = Point.default()             # concrete
    let Box@(i32) b = Box.default()           # generic base, the #573 rule
    let i32[] xs = make@(i32[])()             # type parameter, an array target
    println("{p.x} {b.item} {xs.len()}")
    return 0
```

- `static fn` in a perk declares a method with no receiver. The implementation writes `static fn`
  (PC14). A disagreement in either direction is [CE4014](../error-catalog.md#ce4014), with a note at the
  contract.
- A static perk method takes no `self`: `peek self`, `poke self`, `nom self`, and `self` in a body
  are [CE0134](../error-catalog.md#ce0134).
- Call forms: a concrete type (`Point.default()`, `ns.Point.default()`), a generic base
  (`Box.default()`; PC7), and a type parameter (`T.default()`, `Self.default()`).
- A call on a concrete type, static or instance, follows R8 of
  [Extension visibility](extension-visibility.md) (#1522): the unit of the call must reach
  the unit of the implementation, through the home of the type, an import or a `public use`
  chain. `i32.default()` needs `use <default>`. A call through a type parameter does not
  read the reach: the bound gives the method.
- An array target can implement a perk that has a static (PC6). `i32[].default()` has no spelling.
- A static perk method on an enum must not share a variant name
  ([CE2103](../error-catalog.md#ce2103)). A static perk method must not collide with a built-in
  static (`List.new`, `f64.from_bits`, `string.from_bytes`, `char.from_u32`).
- A static contract method called on a value is [CE2008](../error-catalog.md#ce2008), with the
  help "call it as `T.name(...)`". An instance contract method called on a type is
  [CE2102](../error-catalog.md#ce2102), with the help "'name' is an instance method". `T.x()`
  with no bound that gives `x` is CE2102 with a note that `T` is opaque, and a help that names the
  perks that declare `static fn x`.
- A local variable named `T` hides the type parameter `T` in `T.foo()`. The local wins.

The declaration, the implementation and the call on a concrete type are done (#1475, step (a)).
The type-parameter receiver, `Self.x()` and the generic base are done too (step (b)). The call
holds the type that its receiver name stands for (`DotCall.receiver_type`): `Self` is written
there by the AST builder and filled by the collect pass, and a copy of a template gets its type
argument there from the monomorphizer, because `Box@(i32)`, `i32[]` and a type behind an alias
have no bare-name spelling. See [Method resolution](method-resolution.md).

### 2.4 Default bodies

```sushi
error ParseError:
    Empty

struct Point:
    i32 x

perk Describe:
    fn label() string
    fn describe() string:                 # default
        return "<{self.label()}>"

perk FromStr:
    static fn parse(string s) Self | ParseError
    static fn parse_or(string s, nom Self fallback) Self:     # static default
        return Self.parse(s).realise(fallback)

extend Point with Describe:
    fn label() string:
        return "point"                    # describe() comes from the default

extend Point with FromStr:
    static fn parse(string s) Point | ParseError:
        if (s == ""):
            return Result.Err(ParseError.Empty)
        return Result.Ok(Point(s.len() as i32))

perk Tagged:
    fn tag() string:
        return "tagged"

extend Point with Tagged                  # header-only: every method has a default

fn main() i32:
    let Point p = Point.parse_or("", nom Point(7))
    println("{p.describe()} {p.x} {p.tag()}")
    return 0
```

- A perk method, instance or static, can carry a body. An implementation that omits it gets a
  copy of the default, monomorphized for its type. A written method overrides the default and must
  match the contract ([CE4004](../error-catalog.md#ce4004),
  [CE0133](../error-catalog.md#ce0133), CE4014).
- A missing method with no default is [CE4005](../error-catalog.md#ce4005). A call of it
  (`p.name()`, `Point.make()`) gives no second diagnostic: `declaration_was_refused` asks the
  tables (`_contract_missed`) whether an implementation that the receiver has misses the method.
  A template answers only for an instance that meets its target bounds. A call of a method that
  no contract of the type declares is still CE2008.
- A written method that does not match its contract is [CE4004](../error-catalog.md#ce4004) (the
  type, the receiver mode or the mode of a parameter, #1511). A call of it gives no second
  diagnostic, direct or in the copy of a generic body that calls it through a constraint (before,
  that copy gave the internal error CE0149). A method whose error channel does not match
  ([CE0133](../error-catalog.md#ce0133)) is refused at its calls in the same way. CE4014 is not:
  its calls gave no second diagnostic. `refuse_mismatched_methods`
  (`passes/types/perks.py`) records each such method in the refusal record of the perk
  implementations, for the whole program before the first unit, with the one judgment
  (`_verdict`) that reports CE4004, CE0133 and CE4014; `declaration_was_refused` reads the
  record at the call. The
  arguments of the call are still checked, and a call of a method that matches keeps its own
  diagnostics.
- The compiler checks a default body ONE time, at the perk, with an opaque `Self` that the perk and
  its closure bound. It does this when no type implements the perk too. A fault is reported one
  time, at the perk, and the copies are muted.
- A default body can call the other methods of the perk (`self.x()`, `Self.x()`), the methods and
  the operators of the superperks, and the private helpers and `use` aliases of the unit of the
  perk. It cannot read a field of `self` ([CE2106](../error-catalog.md#ce2106)), clone `Self`
  without `Clone` in the closure ([CE4018](../error-catalog.md#ce4018)), or return a borrowed
  `Self` ([CE2411](../error-catalog.md#ce2411)). `??` in a bare default is
  [CE0131](../error-catalog.md#ce0131). `dont_panic` is valid on a method with a body. On a
  method with a signature only it stays [CE6111](../error-catalog.md#ce6111).
- An override cannot call the default (PC9).
- Only the declaring perk gives a default for a method (PC13).
- [CE4007](../error-catalog.md#ce4007) (perk against extension) and CE4015 (perk against perk)
  read ALL the methods of the perk, required and defaulted, not only the written ones.
- The predefined perks get no defaults (PC10).

## 3. Design of templates

### 3.1 A default body is a template

A generic-target perk implementation is already a template
([Checked generics](checked-generics.md), section 10): the compiler checks it one time with opaque
type parameters, and it cuts one copy for each instantiation. A default body is the same thing.
It is a template over the implementing type.

- **The check, one time.** The compiler checks each default at the perk. `Self` is ONE opaque type
  parameter. Its owner is the perk, its constraint is the perk, and its implied bounds are the
  superperks of the perk. The check uses the check-copy mechanism of Checked generics
  (section 10.2). A fault enters the refused set, so the copies stay quiet. Done (#1476, step
  (a)): the AST keeps the body on the perk method (`PerkMethodSignature.body`), and
  `PerkMethodSignature.default` is the same body as a declaration of its own, which the scope
  pass, SHIR lowering and the check read. The identity of each default is `Perk.method` in the
  unit of the perk (`perk_default_template_id`). The check is `check_perk_default_bodies`, beside
  `check_perk_template`; its overlay maps `Self` to the opaque parameter
  (`TemplateValidator.written_type`).
- **The copies, in the unit of the perk (PC18).** For each implementation that omits a default,
  the compiler cuts one copy with `Self` replaced by the implementing type, when a question
  first reaches the method (#1516): a method call, a call in a generic body through a
  constraint, a call in a method that an operator calls, and a call in another default copy. Each
  of them asks the perk-implementation table for the method by name, and the cut on a miss
  (`PerkCopies`) cuts the copy. A default that no question reaches has no copy. A question
  with no method name (a constraint check, `implements_type`) cuts no default copy: the copy
  of the generic body asks for the method by name when it is checked. The copy lives in the
  unit of the perk, so the names of the body resolve in that unit: its private helpers and its
  `use` aliases. The copy is synthesized, so the visibility check does not refuse a private target
  type of another unit.
- **One helper cuts them all.** One helper, `materialize_default_methods`, serves four shapes: a
  concrete implementation, a concrete instance of a generic implementation that nothing reached
  before, the copy of a generic-target template, and the copy of an array-target template.
  Done (#1476, step (b)): `semantics/generics/default_methods.py`. Its one caller is
  `PerkCopies._cut_defaults`, on a miss with the method name (#1516). The copy of one default
  is one synthesized `ExtendWithDef` in the unit of the perk, and each copy
  carries the identity of its default (`perk_default_template_id`), so a refused default mutes
  its copies. The block goes into the default slot of `PerkImplementationTable`
  (`register_defaults`); `held` yields the blocks directly after the implementation, so every
  reader of the table (`get_method`, `providing_perk`, the SLIR call check) sees the copies. A
  template cut goes through `monomorphize_perk_impl`, the one cut that the early cut and
  `PerkCopies` share; it cuts no default. The block of a default of a template copy waits with
  that copy until the growth rule judges it, and a copy that the rule refuses places no block.
  In a template check, a template answers an omitted default with the contract and the
  opaque instance in the place of `Self`. An implementation that misses a method with no default gets
  no copies: its CE4005 is the one fault.
- **The static receiver.** `T.x()` in a body names a type, not a value. The monomorphizer
  substitutes the type argument into the call node (`DotCall.receiver_type`), because a type such
  as `Box@(i32)` or `i32[]` has no bare-name spelling. In the template check, the receiver is the
  opaque parameter, and the static comes from the constraints through the promise of the parameter.
- **The superperk closure on an opaque parameter.** A type parameter promises its constraints and
  the whole closure of them. One builder writes the implied perks into the opaque parameter, so
  every reader (the bound check, the method lookup, the operator contracts, the entailment of a
  call to another generic) sees one fact. `satisfies(X, P)` requires the closure, so the
  monomorphizer refuses a type that lacks a superperk before it cuts a copy, and one fault gives
  one diagnostic.
- **`Self` as a type.** `Self` becomes a type kind with one substitution seam and one predicate.
  No `Self` reaches a concrete table, the declaration table or the SLIR. An end-of-analysis
  backstop checks it.
- **The cache.** The interface digest of a perk includes its superperks, the static marker of each
  method, and, for a default, the digest of its body. A change of a default body invalidates the
  implementors, so a stale implementor cannot stay.
- **The libraries.** The library manifest records the superperks as the library writes them
  (`p.Named` for a perk of another unit), the static marker and the default marker of each perk
  method, and `--lib-info` prints them. A consumer of a source library does not read these
  records: it compiles the source, so it resolves a superperk there. A unit that receives a
  default copy does not reuse an object. A default copy is not a part of the interface of the
  unit of the perk (`_interface_digest`), because a question cuts it late and a dependent calls
  it by the name that the perk and the target give. So the record of a reused unit holds each
  question for a default that a held implementation omits (`BodyRecord.defaults`), and the
  replay asks it again (#1516). The measurement of #1477 found no loss for
  `<io/contracts>`: a program over `File.read_all()` and a program with its own `Reader` reuse
  the same units on `main` and on this branch.

### 3.2 The one-seam places

Each of these rules has ONE place in the code and a gate. The rows and their gates are in
[One-seam rules](../agents/one-seam-rules.md).

| Rule | The one place |
|---|---|
| A `Self` substitution | `substitute_receiver` and `contains_receiver` |
| The superperk closure | `PerkTable.superperks_of` and `PerkTable.closure` |
| A held perk implementation, written or generated | the iterator and the lookup of `PerkImplementationTable` |
| A default copy | `materialize_default_methods` |

## 4. Diagnostics

| Code | Status | Meaning |
|---|---|---|
| [CE4014](../error-catalog.md#ce4014) | done, new meaning (#1475) | The static marker of the contract and of the implementation do not agree. Relational: a note at the contract. Before #1475 the code meant "a perk implementation cannot hold a static" |
| [CE4015](../error-catalog.md#ce4015) | done, wider (#1474) | Also: a subperk declares a method of a superperk; two perks of one closure declare one name |
| [CE4021](../error-catalog.md#ce4021) | done (#1474) | A cycle of perks. Relational: a note at each edge of the cycle |
| [CE4022](../error-catalog.md#ce4022) | done (#1474) | `extend X with A`, and `X` does not satisfy a superperk `B` of `A`. Relational: a note at `perk A: B` |
| [CE4023](../error-catalog.md#ce4023) | done | `Self` outside a perk or a perk implementation; a declaration named `Self`; `\| Self` in the channel of a perk |
| [CE4024](../error-catalog.md#ce4024) | done (#1474) | `Drop` as a supertrait |

A new code is registered in the phase that emits it. A code with no emitter is not registered, as
for CE4008 and CE4009.

The existing codes of this work keep their meaning: [CE4003](../error-catalog.md#ce4003) (an
unknown perk, also for a parent), [CE4011](../error-catalog.md#ce4011) and
[CE3010](../error-catalog.md#ce3010) (visibility of a parent),
[CE4004](../error-catalog.md#ce4004), [CE4005](../error-catalog.md#ce4005),
[CE4006](../error-catalog.md#ce4006) and [CE4007](../error-catalog.md#ce4007).

## 5. Limits

- No type parameter on a perk and no associated type.
- No `Self(...)` constructor call (PC20).
- No call of the default from an override (PC9).
- No default on a predefined perk (PC10).
- No direct call on an array type (`i32[].default()`, PC6).
- `| Self` in a perk channel is refused (PC2).
- A call of a method of a refused implementation gets no argument check. The refusal record
  holds the names of the methods only (#1501): a call of one of them is silent, so the fault of
  the implementation is the one diagnostic. After the fix of the refusal, the call is checked.
- A perk method that CE2097 refuses stops the analysis after the `shadowing` pass (#1504): a
  generic body that calls it through a constraint reads the contract, and its copy reads the
  built-in, so a later pass would only read the fault back. The other faults of the program show
  after the rename.
