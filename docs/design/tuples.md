# Design: Tuples

**Status:** phases 1, 2 and 3 are implemented. Phase 1: the tuple type in every type
position, the tuple literal, element access (`.N`, `.N.M`), the element write and the
element take, the `let` destructure, the derived contracts, generic inference through a
tuple, the `| E` return, the `.slib` round trip and the `--lib-info` report. Phase 2: the
`foreach` destructure and the destructuring rebind. Phase 3: tuple patterns in a `match`,
an integer literal in every pattern position, the tuple-literal scrutinee that builds no
tuple, and ONE pattern-matrix exhaustiveness checker for every match (section 5b).

## 1. Why

A function returns exactly one value. Before tuples, a function that returns two values
needed a named struct for the pair. A field read is a borrow, so the two halves of that
struct could not both come out owned: consuming `s.a` is **[CE2411](../error-catalog.md#ce2411)**, and `nom s.a` spends
the whole struct (borrow-model.md S10c). A tuple is an anonymous, fixed-size,
heterogeneous product type that a function can return, a value can store, and a `let` can
DESTRUCTURE into owned parts.

A tuple is not a record. A value with a meaning (a file status, a size report) is a struct,
because a struct names its fields and a tuple does not.

## 2. The surface

```sushi
error DivError:
    DivisionByZero

fn divmod(i32 a, i32 b) (i32, i32) | DivError:
    if (b == 0):
        return Result.Err(DivError.DivisionByZero)
    return Result.Ok((a / b, a % b))

fn main() i32:
    let (i32, string) t = (42, "Arthur")       # a type and a literal
    t.0 := 43                                  # an element write
    let (i32 q, i32 r) = divmod(7, 2).realise((0, 0))
    let (q2, _) = divmod(9, 4).realise((0, 0)) # a bare binder infers; `_` discards
    println("{t}")                             # (43, "Arthur")
    return q + r + q2 - 6
```

| Position | Example | Phase |
|---|---|---|
| Return type | `fn f() (i32, string)`, `fn f() (i32, string) \| E` | 1 |
| Parameter | `fn f((i32, i32) p)`, `fn g(nom (string, string) p)` | 1 |
| Field and payload | `(i32, i32) p` in a struct, `Pt((i32, i32))` in an enum | 1 |
| Generic argument | `List@((string, i32))`, `HashMap@((i32, i32), string)` | 1 |
| Array element | `(i32, i32)[]`, `(i32, i32)[4]` | 1 |
| Function type, lambda | `fn((i32, i32)) -> (i32, i32)`, `\|(i32, i32) p\| (p.1, p.0)` | 1 |
| Element read, write, take | `t.0`, `t.0.1`, `t.0 := v`, `nom t.0` | 1 |
| `let` destructure | `let (i32 a, string b) = f()`, `let (a, _) = f()`, `let ((a, b), c) = g()` | 1 |
| `foreach` destructure | `foreach((k, v) in pairs.iter()):` | 2 |
| Destructuring rebind | `(a, b) := (b, a)`, `(p.x, xs[0]) := f()` | 2 |
| `match` on a tuple | `match (x, y):` / `(Maybe.Some(a), _) ->` | 3 |

What is not in the surface, by design:

- **No tuple constant and no tuple unit variable** (ruling 11). A `var` takes a constant
  initializer, so the second rule follows from the first. A tuple literal is not a
  compile-time constant expression (**[CE0108](../error-catalog.md#ce0108)**). This is a design decision, not a known
  limitation.
- **No named elements** (ruling 9). `(i32 quot, i32 rem)` in a type position is **[CE6105](../error-catalog.md#ce6105)**.
- **No one-element tuple and no empty tuple.** `(x)` is grouping, `(x,)` is a parse error,
  and `~` is already the unit type and the unit value.
- **No index by a value** (ruling 10). The element type depends on the index, so the index
  is a literal, `.0`, and it starts at 0. `t[i]` is not a tuple access.
- **No written `Tuple@(i32, string)`.** The one spelling is `(i32, string)`.
- **No tuple in an FFI signature.** A tuple has no C layout (**[CE5003](../error-catalog.md#ce5003)**).
- **No tuple bloom and no `expand` over a tuple** (ruling 15): `f(t...)` is **[CE2006](../error-catalog.md#ce2006)**,
  `expand(x in t)` is **[CE0119](../error-catalog.md#ce0119)**. A value pack is not a tuple (ruling 14).
- **No mode on a destructure element** (decision D1): `let (peek i32 a, b) = t` is
  **[CE6107](../error-catalog.md#ce6107)**.
- **No extension and no perk implementation on a tuple type** (ruling 5): **[CE2110](../error-catalog.md#ce2110)**, the
  rule of a function type.

## 3. The grammar

The parser is Lark LALR with the basic lexer. The change adds no LALR conflict, and every
file of the corpus parses to the tree it had before.

- **One list rule for a type and a destructure.** `let (A, B) t = e` and `let (a, b) = e`
  are the same tokens up to the `)`, and LALR(1) cannot tell a type from a binder at
  `let ( NAME ,`. So `tuple_list` takes `type NAME?` or `_` for each element, and the token
  after the `)` decides: `=` (or `in`) is a destructure, a NAME is a typed binding. The AST
  builder judges each element by its position (`ast_builder/types/tuples.py`): a type
  position takes types alone (**[CE6105](../error-catalog.md#ce6105)**), a destructure position takes a bare name, a typed
  name, a `_` or a nested destructure.
- **`t.0.1` lexes as `t` `.` FLOAT(`0.1`).** The FLOAT terminal takes `0.1` before INT can.
  `member_access` takes `"." INT` (`tuple_index`) and `"." FLOAT` (`tuple_index_pair`), and
  the builder splits a FLOAT into two steps. A FLOAT after a dot is valid nowhere else, so
  this adds no conflict. A number with an underscore, an exponent or a leading zero is
  **[CE6106](../error-catalog.md#ce6106)**.
- **`(expr)` and `(expr, expr)`.** The comma decides, with a shift. `(fn(i32) -> i32)[]` is
  still grouping.
- **A statement with its own parentheses.** `println(1, 2)` stays a parse error; write
  `println((1, 2))`. `if ((a, b)):` is refused by the bool rule.
- **`| E` after a tuple return type** is the function's channel. In a function type,
  `fn(A) -> (B, C) | E` keeps the rule that a `| E` after a function type is that type's.

The grammar of phases 2 and 3 came with phase 1: `foreach_destructure`, `tuple_pattern`
(and a literal inside a pattern item), and a tuple literal as a rebind target. Phase 2 gave
the `foreach` destructure and the rebind target their meaning (section 5a), and phase 3
gave a tuple pattern and a literal inside a pattern theirs (section 5b). A tuple pattern is
the one arm that starts with `(`, so it adds no conflict.

## 4. Representation (rulings 1 and 2)

**A tuple is an interned `StructType`.** `(i32, string)` is the struct `$Tuple<i32, string>`
with `generic_base = "$Tuple"`, `generic_args = (i32, string)` and the fields `0` and `1`.

- The base name is one that no user can write. `NAME` is `CNAME`, so a `$` cannot start a
  written name. A user `struct Tuple` and a user `struct _Tuple@(A, B)` are other types.
- The interned name is built through `interned_name`, never by hand.
- **One interner**, `intern_tuple` (`semantics/generics/tuples.py`), builds the instance, as
  `intern_wrapper_enum` builds a `Result`. It resolves each element RECURSIVELY, so one
  interned name has one resolution depth, and it interns a nested tuple first. It derives
  `hash()` and `clone()` at the intern. An abstract tuple (an element still names a type
  parameter) and a tuple whose element names an instance that is not built yet are handed
  back and kept out of the table.
- A tuple has a variable arity and no declaration, so it never goes through
  `monomorphize_struct`, whose arity check would refuse it. A written tuple type reaches
  the builder as `GenericTypeRef("$Tuple", ...)`, and each producer routes that base to the
  interner: the monomorphize pass (`TypeMonomorphizer.intern_tuple`), the substitution of a
  template (`TypeSubstitutor`), the typecheck pass (`intern_declared_wrapper`), and the late
  intern seam. A tuple literal is interned by the typecheck pass from its element types.
- A tuple has no declaration record, so it is public by absence. The leak fence and the
  `ptr` quarantine read its elements, so `public fn f() (Secret, i32)` is **[CE3009](../error-catalog.md#ce3009)** for a
  private `Secret`.

Why a struct: identity stays nominal (two equal element lists give one interned name), and
almost every type-kind dispatch already answers a struct: the type walk, finite types,
`Eq`, `Ord`, `Display`, hash, `clone`, the lifecycle pair, `owns_resource`, the LLVM type,
the field read, the field write and the field take.

**Display.** A user reads `(i32, string)` and never the interned name. `display_type`
renders a tuple from its elements, `display_type_name` rewrites every `$Tuple<...>` in a
bare name (innermost first), and the `slib-info` tool and the Python `--lib-info` report
apply the same rule. A value prints as `(1, "a")`, with a held string quoted, as a struct
prints its fields.

**Symbols.** `$` is the unit separator in a symbol (`semantics/unit_symbols.py`). The
type-argument sanitizer (`name_mangling.py`) and the lifecycle symbol (`lifecycle.py`)
change the `$` of `$Tuple` to the digit `0`. No written type name starts with a digit, so
the symbol of a tuple is never the symbol of a user type: `show@(T)` on `(i32, string)` is
`show__0Tuple_i32_string`, and on a user `_Tuple@(i32, string)` it is
`show___Tuple_i32_string`.

## 5. Ownership

A tuple is a composite. It owns a resource if and only if an element owns one
(`owns_resource`, structural). A plain tuple copies. An owning tuple moves. `.clone()` is
total and deep, and it is refused when an element declares a resource (the escape is
`.share()` on that element).

| Operation | Rule | The same rule as |
|---|---|---|
| `(a, b)` literal | each element is a consuming position (by position) | a struct construction |
| `t.0` read | a borrow; consuming it is **[CE2411](../error-catalog.md#ce2411)** | a struct field read |
| `t.0 := v` | consumes `v`, destroys the old element | a struct field write |
| `nom t.0` | a field take: spends all of `t`, destroys the other owning elements | borrow-model.md S10c |
| `let (a, b) = <temporary>` | each binder owns its element | a `nom` binding of a temporary |
| `let (a, b) = t` (an owned local) | spends `t` whole (a later use is **[CE2405](../error-catalog.md#ce2405)**), then splits it | `let x = t` |
| `let (a, b) = p` (a parameter, a field, a binding) | each binder is a borrow; consuming one is **[CE2411](../error-catalog.md#ce2411)**, and a change of the owner while a binder lives is **[CE2412](../error-catalog.md#ce2412)** | `let x = s.f` |
| `let (_, b) = <temporary>` | the `_` element is destroyed at the destructure | a discarded `_` in a whole-variant take |
| `let (a, b) = m.or_err(nom e)??`, where `m` is a `Maybe` of a tuple of views (`s.split_once(":")`) | each binder is a view of the owners of the receiver; a `let` of a part of a temporary string is **[CE2437](../error-catalog.md#ce2437)** | borrow-model.md S10i |
| scope exit | the elements are destroyed in field order, first to last | the fields of a struct |

**How the destructure is built.** A `let` destructure is a `Let` with a `targets` list
(`DestructureTarget`). The `Let` binds the whole value under a hidden name that the grammar
refuses (`#tuple0`, `#tuple1`, ...), so every pass that already reads a `let` reads it unchanged: the
whole takes the provenance of its value by the rule of `let x = v`. Then the targets split
it:

- The scope pass declares each binder. The typecheck pass types each binder (a typed binder
  takes the type mismatch of a `let`, **[CE2002](../error-catalog.md#ce2002)**; a bare binder takes the element type) and
  hands a typed binder's type to the element of a tuple literal first, so
  `let (u8 a, i32 b) = (7, 1)` types the literal `7` as a `u8`.
- The borrow pass (`check_destructure`) gives each binder the class of the whole: an owned
  whole gives owned binders, a borrowed whole gives `let`-borrows of the whole's owner.
- SHIR-to-SLIR lowering moves each element of an owned whole into its binder, drops each
  `_` element at once, and drops nothing of the whole after that, so nothing is freed twice.
  A borrowed whole gives views that free nothing.

**Ruling 4.** A bare binder in a `let` destructure OWNS its element (from an owned value).
A bare pattern binding in a `match` BORROWS (S10b). Both rules stay; borrow-model.md states
them in one place (S10e).

**Ruling 3** (phase 3). `match (a, b):` matches in place: a tuple-literal scrutinee builds
no tuple (section 5b).

## 5a. The `foreach` destructure and the destructuring rebind (phase 2)

Both shapes are desugared in the AST builder to the `let` destructure, so there is one rule
for the split and no pass has a second implementation of it.

**The `foreach` destructure.** `foreach((k, v) in xs.iter()):` binds the item under a
hidden name (`#fe_itemN`) and opens the body with `let (k, v) = #fe_itemN`, as the `??`
binder opens it with `let x = #fe_itemN??`. The `let` takes the item by the rule of
`let x = item`, so the ownership of each binder follows from the item: the items of
`.iter()` are borrows, so the binders borrow; a `next()` protocol item is owned by the
iteration, so the binders own it and the body may hand them away. The binders are locals of
the body, so the scope exit destroys them at the end of each iteration, at a `break` and at
a `return`. The span of the `let` is the element list in the loop head, so a note of a
binder points there.

**The destructuring rebind** (rulings 13 and 16). `(a, b) := v` becomes three statements:

```
let (#rb0, #rb1) = v       # a let destructure into hidden binders
a := #rb0                  # a plain rebind of each place, from left to right
b := #rb1
```

- The whole right side is evaluated by the `let`, before the first assignment (ruling 13).
  Each place is then assigned in source order, and an index expression in a place is
  evaluated when its place is assigned: `(i, xs[i]) := (1, 9)` reads the new `i`.
- Each target is an ordinary `Rebind`, so a name is a rebind, a field and an element are
  a field write, and each destroys the old value and is checked as `x := v` is (a
  read-only target, a constant, an external variable, a character of a string).
- The right side is taken by the rule of the `let` destructure: a temporary is owned, an
  owned local is spent whole, and a borrow gives borrowing binders. A rebind from a
  borrowing binder of an owning type is the consuming use of a borrow (**[CE2411](../error-catalog.md#ce2411)**), once
  for each element, as `a := p.0` would be.
- An owning swap `(s, t) := (t, s)` moves `t` and `s` into the literal, the binders own
  the two values, and each rebind moves a binder into a name that was moved out of. A
  rebind re-initializes the name, so nothing is destroyed and nothing is freed twice.
- **A function value.** A place of a function type takes the fact "can hold an environment" from
  its part, as `x := v` takes it from `v` (`docs/design/closures.md`). A part that the source
  does not show, for example a part of a call answer, can hold one.
- **The type of each place.** A plain `x := 7` types the literal from `x`. The hidden
  binders have no written type, so the `Let` is marked (`Let.rebinds`), and SHIR lowering
  joins the split again: one `Destructure` with a `Place` for each place
  (`docs/design/ir.md` 7.5). The typecheck pass gives each `Place` the type of its place
  before it checks the value, and hands that type to the element of a tuple literal, as a
  written binder type does, so
  `(small, big) := (200, 5000000000)` types `200` as a `u8`, and a value of the wrong
  type is **[CE2002](../error-catalog.md#ce2002)** at its place.
- **The diagnostics name the element, not the hidden binder.** The borrow pass gives each
  hidden binder a written name, the spelling of its element (`p.0`), so a message reads
  `cannot consume 'p.0'`.
- **One place twice** is **[CE6109](../error-catalog.md#ce6109)**, judged in the builder on the written places (a
  name, a field chain, a tuple element, an index that is a literal or a name), with a note
  at the first one. Two different places of one value are legal: `(p.x, p.y)` and
  `(i, xs[i])`.
- A rebind is one source statement and several AST statements, so the statement parser
  answers a list (`StatementParser.parse_stmts`), which a block and a one-statement
  `match` arm both splice.

## 5b. Tuple patterns and the one exhaustiveness checker (phase 3)

**The pattern.** A `TuplePattern` holds one item for each element. An item is a
`PatternItem`: a binding (a name, `_`, `poke x`, `nom x`), an enum pattern, an integer
literal, a string literal, a tuple pattern, or an `Own(...)` pattern. A tuple pattern
stands at the top of an arm, in an enum payload, and in another tuple pattern. A `bool`,
float or struct position takes only a binding or `_`, because only an enum, an integer, a
`string`, a tuple and an `Own@(T)` have a pattern.

**Decision D3.** An integer literal is legal in every pattern position: a literal arm, a
tuple element and an enum payload (`Maybe.Some(0) ->`). Over a position that is not an
integer it is **[CE2119](../error-catalog.md#ce2119)**; out of range for the position's type it is **[CE2073](../error-catalog.md#ce2073)**. String
arms in a match took the same rule later: a string literal is legal in every position where
an integer literal is, and over a position that is not a `string` it is **[CE2119](../error-catalog.md#ce2119)** too.

**The modes (ruling 4).** A pattern binding takes the S10b modes of borrow-model.md, in a
tuple pattern as in a payload: bare borrows, `poke` points into the element, `nom` takes
it. A tuple pattern is not a `let` destructure: a bare binder of a destructure owns, and a
bare binding of a pattern borrows. `nom` needs a scrutinee that the match owns (**[CE2432](../error-catalog.md#ce2432)**
otherwise), and an arm that takes one owning position of a scrutinee takes all of them
(**[CE2433](../error-catalog.md#ce2433)**). A `poke` binding is legal at the top of an arm: a payload of the arm's enum
pattern, or an element of the arm's tuple pattern at any tuple depth. In a pattern nested
in an enum payload, and in the payload of an enum pattern inside a tuple pattern, it stays
**[CE2424](../error-catalog.md#ce2424)**.

**Ruling 3: the tuple-literal scrutinee.** `match (a, b):` builds no tuple. Each element is
a ROOT of its own: the typecheck pass types the literal as a tuple, so the patterns are
checked against `(A, B)`, but the borrow pass and SLIR read the elements one by one. The
typecheck pass, the borrow pass and SLIR read one rule (`in_place_parts`, `leaf_items` and
`whole_binders`, `semantics/shir/tuple_scrutinee.py`). Each element is evaluated once, from left to right,
and it takes the rules of a named scrutinee: a name or a place is borrowed (a `poke`
binding writes through to it), a temporary is owned.

The rule applies at each depth (#1470). A tuple literal in a tuple-literal scrutinee builds
no tuple either: in `match ((a, b), c):`, the roots are the LEAVES `a`, `b` and `c`, and
each leaf takes all the rules below, as an element at the top level does. The pattern item
of a leaf is the item at the same path in each tuple pattern, and `|` gives each leaf the
items of its own path in each alternative. `_` at a nested position gives its leaves no
item.

A binder of a WHOLE nested position (`t` in `(t, 3)` against `((a, b), c)`), in any mode
(bare, `peek`, `poke`, `nom`), is **[CE2445](../error-catalog.md#ce2445)**. The nested
literal builds no tuple, so no value exists to bind there. The typecheck pass reports it at
the binder, with a note at the nested literal, and the borrow pass and SLIR never read such
a match. A hidden temporary for that position would make a `poke` write go to storage that
nobody reads, and it would move an owning leaf that the match only borrows. To get the
tuple, bind it with `let` first and use that name in the scrutinee; or bind the leaves.
`_` at a nested position is no binder, and it is legal. So a nested literal NEVER builds a
tuple: every leaf is a root, at every depth.

The rule is the same for Copy elements and Move elements, with or without a `peek` or
`poke` binder (#1457):

- A `peek` or `poke` binder of an element that is a name or a place borrows that place.
  A change of the place while the binder is live is
  **[CE2412](../error-catalog.md#ce2412)**, and a write through a `poke` binder changes it.
- A bare binder of a Copy element is a copy. It freezes nothing, so the arm can change
  the place, and the binder keeps the old value.
- A Copy element has its value at its position. When a later element can call a function, the
  match copies the place first (`settled`, `semantics/slir/lower_aggregate.py`), as a binary
  operator and a call do. So `match (h.n, bump(poke h)):` gives the OLD value of `h.n`, the
  same as `h.n + bump(poke h)`, and `match (h.xs[2], clear(poke h)):` reads no freed memory
  (#1617, ruling of 2026-12-20). A `peek` binder of such an element points at the copy.
- An element that a `poke` binder of an arm writes is the one exception: it stays in place
  for each arm (`written_leaves`), because the write must reach it. The binder then reads the
  value that the later elements left. A later element that can free or take the storage of
  such an element is an error: a change of the owner of an element of a dynamic array is
  **[CE2412](../error-catalog.md#ce2412)**, and a move of the owner is
  **[CE2401](../error-catalog.md#ce2401)**.
- A `nom` binder of an element that is a name or a place is
  **[CE2432](../error-catalog.md#ce2432)**, as for a named scrutinee: the match only
  borrows the element. `match nom (a, b):` takes the elements, and then a `nom` binder is
  legal.
- A `poke` binder of an element that is a temporary (`(a + 1, b)`) writes the temporary.
  The name that the temporary was computed from does not change.
- A `poke` binder of an element that is a constant is
  **[CE2400](../error-catalog.md#ce2400)**: a constant cannot be written.

`match nom (a, b):` consumes each element (the `MATCH_SCRUTINEE` position), and
`match nom ((a, b), c):` consumes each leaf, so a later use of an owning element is
**[CE2405](../error-catalog.md#ce2405)**. The all-or-nothing rule of [CE2433](../error-catalog.md#ce2433) holds per root, so an arm can take `a` and
leave `b`; the match then destroys `b` at its end.

**Lowering.** A `match` over an enum scrutinee is a `SwitchInt` on the `Discriminant` in
SLIR. A tuple scrutinee has no tag, so each arm tests its whole pattern, and the first arm
that matches runs. A `string` scrutinee has no tag either, and it takes the same path: a
string literal test is one call of the equality of the contract family (`emit_value_eq`).
Every test of an arm comes first (a tag compare, a literal compare, through tuple elements,
payloads and `Own(...)` cells), and a failed test goes to the next candidate arm (the next
arm of the same tag after a switch, the next arm after a tuple match). Only after every
test passed does the arm clear the drop flag of a root it takes from, and make its
bindings. So a failed test takes nothing and binds nothing. The match groups (A3, A4, C4)
build this lowering. A `poke` binding computes
its pointer into the root's own storage: a field of a tuple, a payload offset of an enum.
After the last candidate arm is the run-time error **[RE2023](../error-catalog.md#re2023)**, the backstop that
exhaustiveness makes unreachable.

**Ruling 17: one checker.** `passes/types/exhaustiveness.py` is the usefulness algorithm
of Maranget ("Warnings for pattern matching", 2007) over a pattern matrix. Each arm is one
row. A position is `WILD` (a binding, `_`, `Own(x)`) or a constructor with sub-positions.
An enum column splits into its variants, a tuple column into its elements (one
constructor), and an `Own@(T)` column into its pointee (one constructor). An integer
column holds the values of its type from the lowest to the highest (`IntegerColumn`, from
`integer_range`), and its constructors are INTERVALS: the key of a literal is `IntRange(v,
v)` and the key of a range is `IntRange(low, high)`, both read as values of the column type
(`semantics/integer_patterns.py`, so `0xff` on an i8 is -1). The rows split the column at
the bounds of their keys (`PatternMatrix._split`) into pieces, and each piece is inside a
key or outside it. A piece is one constructor of no arguments: a row matches it when the
row's key contains it, and the column is complete when a key contains each piece. So
literals and ranges can cover the whole type, and then a `_` after them is a dead arm. The
pieces stay intervals: the checker never lists the values one by one, so a u64 column costs
no more than a u8 column. A witness in an integer column is a piece that no row holds,
rendered as a value or a range (`Maybe.Some(128..=255)`). A string column is the one
column whose values cannot be listed: each string literal is a constructor, and only a
`WILD` covers the rest. The key of a string literal is `("string", value)` (`string_key`), so it never
equals a variant name or an integer. The value in the key is the value after escape
processing, so `"a"` and `'a'` are one constructor. The same checker reads an enum match, a
nested enum match, an integer match, a string match and a tuple match. It gives two
answers:

- **The missing patterns.** A value vector that no row matches is a witness. [CE2040](../error-catalog.md#ce2040) lists
  the witnesses in source syntax (`(Color.Red, _)`, `Maybe.Some(Color.Green)`), at most 16.
  A plain enum match, where no arm tests inside a payload, keeps the list of variant names.
  An integer or a string scrutinee keeps its own code, **[CE2074](../error-catalog.md#ce2074)**, which names the first
  integer value that no arm matches.
- **The dead arms (ruling 18).** An arm that is not useful against the arms above it is
  **[CE2118](../error-catalog.md#ce2118)**, an error. Its notes name the arms above it that share a value with it; those
  arms cover it together, because an arm that shares no value with it covers none of its
  values.

Where an older rule names the fault, it is the one diagnostic for the arm: a second arm for
the same enum pattern is **[CE2041](../error-catalog.md#ce2041)**, a `_` arm that is not last is **[CE2041](../error-catalog.md#ce2041)** (and the arms
after it get no [CE2118](../error-catalog.md#ce2118)), and a second literal arm for the same value is **[CE2075](../error-catalog.md#ce2075)**. For an integer
arm the value is an interval, and the rule reads overlap: a literal whose value an arm or an
earlier alternative above matches, and a range that shares some values with them and has
values of its own, are [CE2075](../error-catalog.md#ce2075) at the first shared value. A range that they cover completely
adds no value, so it is a dead arm and the checker reports [CE2118](../error-catalog.md#ce2118). An arm
with an error in its pattern stops the checker for that match: its coverage is not known,
and a second report would only repeat the first fault.

**`|` alternatives: the or-expansion.** An `OrPattern` (`1 | 2`, `Shape.Circle(r) |
Shape.Ring(r)`) stands at the top of an arm and in every pattern position. In the matrix it
is a third kind of position, `Or(alts)`, beside `WILD` and a constructor. The algorithm
takes it by the standard expansion: a row whose first position is an `Or` is one row for
each alternative (`PatternMatrix._expand`, before every specialization), and a vector whose
first position is an `Or` is useful when one of its alternatives is useful. `intersects`
answers for an `Or` when one of its alternatives intersects. So an enum is covered through
alternatives with no `_` arm, and a witness never holds an `Or`.

A dead alternative is found per alternative, not per arm. For an arm that is useful as a
whole, alternative i of each `Or` in its row is dead when the row with that alternative in
the place of its `Or` is not useful against the rows above AND the rows that put the
earlier alternatives 0..i-1 of the same `Or` there (`_dead_alternatives`). The walk goes
into a live alternative only, so a nested `Or` inside a dead alternative is not reported a
second time. Each dead alternative is one [CE2118](../error-catalog.md#ce2118) at its own span, with a note at each arm
above and at each earlier alternative that shares a value with it. An arm that is dead as
a whole is one [CE2118](../error-catalog.md#ce2118) at the arm. The labels that map an alternative back to its span
ride on the `Or` and take no part in the comparison. The older rules keep their place: an
alternative that repeats a literal value is [CE2075](../error-catalog.md#ce2075), in one arm or across arms, and one that
repeats an enum variant is [CE2041](../error-catalog.md#ce2041); the repeat gets no place in the row, so
[CE2118](../error-catalog.md#ce2118) does not speak again.

The bindings of an `OrPattern` are the bindings of its first alternative, and every other
alternative binds the same names with the same types and modes (**[CE2126](../error-catalog.md#ce2126)**). The backend
tests the alternatives in order: a failed alternative goes to the test of the next one, the
last one to the arm's failure target. A binding has a value on each path, so it is not one
SSA value: each name gets one slot in the entry block, each alternative stores its value
(the address, for a `peek` / `poke` binding) there, and the binding reads the slot at the
join. An integer match adds one switch case for each literal alternative. An enum match
with an `OrPattern` at the top of an arm takes the sequential path, because one arm then
stands for several tags.

Before ruling 17 the checker compared only the outer variant names, so a nested match that
did not cover a value compiled and stopped at run time with [RE2023](../error-catalog.md#re2023). It is a compile error
now.

## 6. Derived contracts

Free under the struct representation, because the derive pass treats a tuple as a struct:
`==` and `!=` compare element by element; `<` and the other orders are LEXICOGRAPHIC by
element; `hash()` reads the elements in order; `Display` prints `(1, "a")`. A tuple is a
`HashMap` key when every element has a hash and an `Eq`. Two tuples of different element
types are a mixed comparison (**[CE2513](../error-catalog.md#ce2513)**), as two structs are.

## 7. Generics

- `fn swap@(T, U)(nom (T, U) p) (U, T)` infers `T` and `U` through the tuple: the argument
  is the struct `$Tuple<...>` and the parameter is `GenericTypeRef("$Tuple", (T, U))`, and
  the leading type-argument solver unifies through `generic_args`.
- A written `(T, U)` in a template substitutes in every position: a signature, a struct
  field, a `let` type, a destructure binder type.
- A constraint on a tuple argument (`@(K: Hashable)` with `K = (i32, string)`) reads the
  derived contract.

## 8. Refusals

| Fault | Code |
|---|---|
| A name or a `_` inside a tuple TYPE; a named element | [CE6105](../error-catalog.md#ce6105) |
| `t.1e3`, `t.0_1`, `t.01` | [CE6106](../error-catalog.md#ce6106) |
| A mode on a tuple element: a destructure element (D1) or a tuple type element | [CE6107](../error-catalog.md#ce6107) |
| A tuple pattern names a count that is not the tuple's count | [CE2120](../error-catalog.md#ce2120) |
| A tuple pattern over a value that is not a tuple | [CE2117](../error-catalog.md#ce2117) |
| An integer literal pattern over a value that is not an integer, or a string literal pattern over a value that is not a `string` | [CE2119](../error-catalog.md#ce2119) |
| A match that does not cover a value | [CE2040](../error-catalog.md#ce2040) ([CE2074](../error-catalog.md#ce2074) for an integer or a string scrutinee) |
| A match arm that the arms above it cover | [CE2118](../error-catalog.md#ce2118) |
| `t.N` past the last element | [CE2106](../error-catalog.md#ce2106), with the type rendered as `(i32, string)` |
| A destructure count that is not the tuple's count (a `let`, a `foreach`, a rebind) | [CE2120](../error-catalog.md#ce2120) |
| A destructure of a value that is not a tuple (a `let`, a `foreach`, a rebind) | [CE2117](../error-catalog.md#ce2117) |
| The same place twice in the target of a destructuring rebind | [CE6109](../error-catalog.md#ce6109) |
| A destructure of an unhandled `Result` | [CE2505](../error-catalog.md#ce2505) |
| A typed binder whose type is not the element type | [CE2002](../error-catalog.md#ce2002) |
| A `const` or a `var` of a tuple (ruling 11) | [CE0108](../error-catalog.md#ce0108) |
| A tuple in an FFI signature | [CE5003](../error-catalog.md#ce5003) |
| An extension or a perk implementation on a tuple type (ruling 5) | [CE2110](../error-catalog.md#ce2110) |
| `f(t...)` (ruling 15) | [CE2006](../error-catalog.md#ce2006) |
| `expand(x in t)` (ruling 15) | [CE0119](../error-catalog.md#ce0119) |
| `x as (i32, i32)` | [CE2014](../error-catalog.md#ce2014) |

## 9. Rulings

| # | Question | Ruling |
|---|---|---|
| 1 | Representation | An interned `StructType` |
| 2 | The internal name | A name that no user can write: `$Tuple` |
| 3 | `match (a, b):` | Match in place; a tuple-literal scrutinee builds no temporary |
| 4 | Bare binders | A bare binder owns in a `let` destructure and borrows in a `match` pattern |
| 5 | Extensions on a tuple type | Refused |
| 6 | Phase 3 scope | The full pattern matrix |
| 7 | The swap `(a, b) := (b, a)` | In phase 2 |
| 8 | Stdlib adoption | Later, after the language phases |
| 9 | Named elements | None. A record with names is a struct |
| 10 | Element access | `.N`, and the index starts at 0. `t[i]` is not a tuple access |
| 11 | Tuple constants | None, and no tuple `var`. A design decision, not a limitation |
| 12 | Packs as tuple values | Closed by rulings 14 and 15 |
| 13 | The evaluation order of a rebind | Evaluate the whole right side first, then assign from left to right |
| 14 | Is a value pack a tuple? | No. A pack stays a pack. No `(args...)` and no `(Ts...)` |
| 15 | Tuple bloom and `expand` over a tuple | Neither |
| 16 | The destructuring rebind | Any tuple value on the right, any `:=` place as a target, one name twice refused |
| 17 | Exhaustiveness | One pattern-matrix checker for every match, not only for tuples |
| 18 | An arm that no value can reach | An error, with a note at the covering arms |

Decisions taken for the execution: **D1**, no mode on a destructure element (a later change
can add one); **D2**, the whole grammar lands in phase 1, and the builder refuses the shapes
of the later phases until their phase; **D3**, an integer literal is legal in every pattern
position, a tuple element and an enum payload included, and the one checker reads an
integer column the same way in each.

## 10. Notes for phase 3: done

Phase 3 removed the temporary code CE6108 and its two fixtures, and every shape of the
grammar of section 3 has its meaning now. A one-statement `match` arm can hold a
destructuring rebind, so a pass that reads an inline arm reads a `Block` of any length.
A hidden destructure binder has no `name_span`.
