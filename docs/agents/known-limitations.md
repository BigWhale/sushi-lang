# Known limitations (current)

This file holds the list of what the language and the compiler cannot do today, and the
workaround for each where one exists. Read this file before you report a gap as a bug,
before you design a feature that is near one of these items, and when a program is refused
and the reason is not clear. A limitation that is fixed leaves this list; the history is in
`CHANGELOG.md` and the GitHub issues.

1. A constant is built from literals, other constants (including an element of an array
   constant), operators, `as`, a STRUCT construction whose every argument is itself
   constant -- positional or named, and nested (`Segment(Point(3, 4), 7)`) -- and an
   ENUM VARIANT whose every payload is (#551): `Sign.Plus`, `Shape.Circle(5)`, a string,
   a struct or an enum in the payload, and `Maybe.None` against the declared
   `Maybe@(T)`. A generic struct or enum is built against the DECLARED type. Another
   unit's public constant, type, constructor and variant are all reachable, flat or
   behind an alias (`const sh.Shape S = sh.Shape.Circle(2)`, #561), and a foreign
   initializer is folded in ITS unit's scope; a stdlib constant folds with its import
   (`PI / 2.0` under `use <math>`, #560). It cannot call a function or a method or name a
   local, and there is no compile-time loop. A table that is a RUN of one value is writable --
   `[8;144, 9;112]` (#446, Ruling 2) -- and so is one that counts, `[0..=5]` (#478). A
   table whose value changes with the index in any other way still has to be spelled
   out. Interpolation in a constant is evaluated (#447): a hole takes any constant
   expression and prints as the run-time formatter would; a struct or an enum in a hole is
   CE0108 and a comparison of one is CE0110 there, because `Display`, `Eq` and `Ord` run
   only on run-time values (a body compares and prints a constant). A struct or enum constant is
   `.rodata` like any other: writing a field is refused, and so is a `poke self` method on one,
   because `.rodata` may not be written. A `peek self` method READS one, and so
   does `let peek T x = C` (#713).
2. A nested array is not an array extension TARGET (`extend T[][]`, `extend i32[3][]` are CE2101; `extend@(T) T[]` binds `T = i32[]` and covers the receiver).
3. A named argument names a FIELD, so a struct construction is the only place that takes
   one: a function call, a method call and an enum variant construction read their
   arguments by position, and a name written there is an error. A struct construction
   cannot mix positional and named arguments (the grammar refuses it).
4. Perks (the rules are `docs/design/perk-contracts.md`; `Self`, superperks and bundles, statics
   and default bodies are in the language): a perk has no type parameters (an error on the perk
   or an implementation method; a type parameter on a method in the perk DECLARATION is a parse
   error) and no associated type. A body cannot construct with `Self(...)`: it writes the type
   name (PC20). An override cannot call the default that it replaces (PC9); shared logic goes
   in a function. The predefined perks have no default bodies (PC10). An array type has no
   spelling before a dot (`i32[].default()`, PC6): a static of an array target is reached
   through `T.default()`, or `Self.default()` in its implementation. `| Self` in the channel of
   a perk method is CE4023 (PC2).
5. Libraries: a `.slib` holds source text, so it is portable as text, but not in behaviour: there is no conditional compilation, so an FFI-heavy library is still platform-specific.
6. Generic inference gaps: a bare-param lambda argument to a generic cannot be inferred (annotate: `|i32 x| ...`) — the same rule for a method-level type parameter on an extension (`map@(U)`); a method call has no explicit `@(...)` slot at all (inference-only); a type parameter that only the return type names needs explicit type arguments.
7. Closures: `peek`/`poke` borrow capture, bound-method values, and C callbacks are still missing (Tier 2); a lambda parameter cannot have an owning type (`T[]`, `List@(T)`, `Own@(T)`, a struct that owns, a `Drop` handle, a function type), while a `string` parameter is legal; a NAMED function with an owning parameter is a legal function value. A GENERIC function is a function value wherever a position states the function type (`let fn(i32) -> i32 g = ident`); the error is only for a position that solves nothing (`map(xs, identity)`).
8. Variadics: no pack forwarding (`g(pack...)`) and no pack indexing; a value pack is not a tuple, by design (tuple ruling 14, `docs/design/tuples.md`); variadics are not allowed in perk/extension methods (CE0115).
9. An index position takes a value of any integer type (docs/adr/0001-index-width-i64.md): `arr[i]`, `s[i]`, a slice bound, a repeat count, and the position or count argument of a built-in method (`get`, `insert`, `remove`, `truncate`, `swap`, `resize`, `s`, `ss`, `extend_range`, `extend_back` on `T[]`; `insert`, `get`, `remove`, `reserve`, `index_of_from` on `List@(T)`; `List.with_capacity`; `get` on a string; the offset of a `ptr` method, with no bounds check). A bare literal there takes `i64`, and a float is refused. The value is widened to `i64`, and the bounds check compares at 64 bits. The length and the capacity of a `T[]` and a `List@(T)` are `i64` in every read, write and growth (#1374): a count (a repeat or range run, `resize`, `List.with_capacity`, `reserve`) that the memory cannot hold is RE2021, and only a `u64` count above the `i64` maximum is RE2033. The count of `sleft`, `sright`, `repeat`, `pad_left` and `pad_right` of a string is no index position but a plain `i64` parameter, so an `i32` variable needs `as i64` (CE2006). A range (`a..b`) takes the type of its bounds: a literal bound takes the type of the other bound, and two typed bounds of different types are `CE2121` (`let i64 a`, `let u8 d`, then `a..d` needs `d as i64`). `len()`, `size()`, `capacity()`, `count`, `tombstone_count()` and the position in `index_of`, `index_of_from`, `find` and `find_last` answer `i64`, and an `i32` binding needs `as i32` (`let i32 n = xs.len() as i32`). `let f32 x = 5` needs `5.0`.
10. A bare `Own@(T)` local cannot be matched with `Own(poke h)` (nested-only); the checked `let poke Holder h = o.get()` binding (#409) is the mutation path into its payload.
11. A fixed array's size is a literal in any base or the name of an integer constant **of the same unit** — the size is read while that unit's AST is built, so a constant next door is a value and not a size. A size that cannot count elements is an error, and there is no zero-length array.
12. A TYPE is one per program: two units still cannot each declare a `Node` (the duplicate-type error), and a consumer cannot declare a TYPE name a library declares privately (the library-name clash, #814; the analysis stops after it). A FUNCTION of that shape coexists, and shadowing a library's PUBLIC function is legal. A consumer's constant beside a library's private one of the same name coexists (#507). A `fn` and a `const` coexist across units and against a source library (in one unit it is an error); the type half is `docs/design/type-identity.md`'s to rule. A private FIELD does not exist: a struct is public or private whole. A static on a built-in generic obeys the alias: `hm.HashMap.new()` behind `use <collections/hashmap> as hm`, and the bare `HashMap.new()` is then refused like the bare type (#506). `List.new()` and `f64.from_bits(b)` are always bare, because nothing imports those names.
13. Iterators: a lent iterator binds no type parameter: a parameter written as `T`, in each mode, or as `Result@(T, E)`, does not take one, also at `T = Iterator@(...)` and when the body does nothing with it (CE2449 at the call; only a WRITTEN `Iterator@(...)` parameter takes one), as the `init` of `fold`; an iterator that can own storage cannot be stored in an iterator parameter (CE2426); a `peek T` return refuses each iterator, an owned one too (CE2447); the source set of a `peek` return is by parameter, not by flow, so a lent iterator parameter freezes its owner also when no return reaches it; no `poke` items.
14. `!` is a return marker, not a bottom type (docs/design/never-return.md): it stands only in the return of a free function or of an extern. A method, a lambda and a function type cannot be `!`, so a `!` function is no value (CE0163), and a `!` call stands only as a statement: a value position (`let i32 x = fail("x")`, an argument, an operand) is CE0164.
15. The check of a move and the check of a view run on SLIR (`slir/borrowck/`), and the SLIR stage lowers nothing while the program has an error that is not one of their codes (`SLIR_CHECK_CODES`: CE2412, CE2401, CE2403, CE2407, CE2405, CE2435, CE2406). So a type error or another error in any body hides each use after a move and each change of an owner under a live view of the whole program, until that error is fixed. The stop is decided when each body comes to the SLIR stage, in the order of the units and of the bodies: a body that comes before the first such error is lowered and checked, and one that comes after it is not. So a fault in `fn a` is reported when the type error is in a later `fn b`, and hidden when `fn b` is above `fn a`. A fixture that expects such a fault must have no other error; put the second fault in a file of its own. A per-body gate, or a stop that is decided before any body lowers, is a later change: the SLIR stage of a body runs inside the loop of its unit, with the reporter of the unit and the tables of a template check.
