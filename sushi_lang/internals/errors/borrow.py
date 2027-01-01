"""Borrow and reference errors (CE24xx)."""
from __future__ import annotations

from sushi_lang.internals.errors.registry import (
    Category,
    ErrorMessage,
    Severity,
    _add,
)


_add(ErrorMessage("CE2436", Severity.ERROR,
    "cannot move '{name}': it is {kind}, storage the program keeps for its whole run; borrow it instead, or take an independent value",
    Category.BORROW, "This is the rule for UNIT-LEVEL STORAGE, and both kinds read it. A `var` declaration is storage in the data segment and a `const` is one object in `.rodata`: one per program, initialized before `main`, never destroyed at exit (docs/design/unit-storage.md). Neither has an owner that can hand the value away. Moving it out -- a `nom` argument, a `let` bound straight from it, a `return` of it, a `nom self` method such as `close()` -- would give a callee or a binding the right to free storage nothing re-initializes, so the same rule that fences `main`'s argv view (CE2410) fences both. A plain value copies out freely; only a type that owns a resource is refused, which is why `nom` of a `const i32` stays the harmless copy it always was. Pass it as a borrow (`f(v)`, `peek v`, `poke v`), or take an independent value: `.clone()` for a plain owner, `.share()` for a handle. A REBIND is the one way to change what a `var` holds, and it frees the old value. The constant half arrived with #726: a take of a constant compiled and ran, because a `nom` is a CONSUMING use and the borrow pass returned early for a name with no `BorrowState`. It was harmless by accident alone -- a constant could hold nothing but plain data and a literal-backed `string`, whose drop is a no-op -- and the constant surface has widened repeatedly. The home is the borrow pass because every other consuming-use rule is there (CE2405, CE2410, CE2411, CE2401); CE2400 stays the WRITE rule. A name behind an alias (`c.GREETING`) is the same declaration as the flat name and reads the same rule: until #1016 the borrow pass classified it as a field read, and no ownership decision was made, so the backend stopped with CE0129."))

_add(ErrorMessage("CE2410", Severity.ERROR,
    "cannot move '{name}': it is a borrowed view of the process arguments (main's string[] args); borrow it instead with 'peek string[]'",
    Category.BORROW, "main's `string[] args` aliases the process argv, which the runtime owns and frees. Moving it by value (passing it to a by-value parameter, rebinding, or storing it) would make the callee free argv and double-free. Take it by reference with `peek string[]`."))

# Borrow/reference errors (CE24xx)
_add(ErrorMessage("CE2400", Severity.ERROR,
    "cannot borrow '{name}' with `{mode}`",
    Category.BORROW, "This is a WRITE rule. A constant is read-only STORAGE: it is one object in `.rodata`, so a pointer into it exists and `peek` reads through it. `poke` writes through the pointer, and a write to read-only memory is undefined behaviour and not a diagnostic. Declare a `var` for storage that you can write. A TAKE is not this code's: `nom` is a consuming use, so CE2436 answers it for a constant and a unit variable alike (#726). The code has a second half: a name that reaches storage of NO kind -- a top-level function or an FFI namespace -- refuses every mode, `peek` too, because there is nothing to point at. A name that is declared NOWHERE is CE1001 and a TYPE name in a value position is CE2105, so neither is reported together with this one for one token. ONE gate answers the question for every position -- semantics/constant_borrow.py:reject_borrow_of_constant -- because the rule was written five times with four predicates and one of them read the FLAT constant table (#685). ConstantTable.by_name holds one record per NAME over the whole program and is first-wins, so a unit whose own `var` shared a name with an earlier unit's `const` was refused, and a unit whose own `const` shared a name with an earlier unit's `var` was let through to write read-only memory. The `poke` pattern binding was the position nothing asked at all, and it wrote there too. Until #713 the code refused a `peek` as well, in three of its four positions, and the match arm allowed it: the reason line said a constant has no FRAME slot, which is true and is the wrong test, because nothing here needs a frame slot and the match arm already took the address. tests/unit/test_borrow_of_constant_matrix.py is the CI gate."))

_add(ErrorMessage("CE2401", Severity.ERROR,
    "cannot move '{name}' while it is borrowed",
    Category.BORROW, "One statement borrowed a value and also handed it to a position that takes ownership -- `both(peek s, s)`. The new owner frees the buffer while the borrow still points at it, so `both(poke a, a)` is a double free plus a read of released memory, whichever order the arguments are written in. Borrow it twice (`peek` is shareable), or clone the value the owning position needs: `both(peek s, s.clone())`. A borrow lasts only for the statement that creates it, so the same two lines written as two statements are unaffected. The borrow of a read-only receiver ends when its method returns, so `W(n: s.upper().len(), s: s)` is legal, and `W(n: count(s), s: s)`, where `s` is an argument, is refused. An interpolation reads each hole when it joins the holes, so a hole that reads a local and a later hole that moves it (`\"{s} {take(nom s)}\"`) is the same fault, with a note at the early hole (#1408): move the value on its own line after the interpolation. A call reads an operand that owns, and the receiver of a built-in method, where it is, after every argument ran, so a later argument that moves it (`show(s, take(nom s))`, `s.find(take(nom s))`) is the same fault too. A call writes its `Inout` receiver where it is, after every argument ran, so a later argument that moves the owner of the receiver (`rows[0].push(give(nom rows))`, `xs.push(take(nom xs))`) is the same fault, with a note at the receiver (#1406). A call takes an `Owned` operand that owns (a `nom` argument, an operand of a variadic tail `...T`) when it runs, so a later argument that moves the same local (`pair(nom s, take(nom s))`, `show(s, take(nom s))`) is the same fault, with a note at the operand. The move is one fault: a use of the moved local in a later part of the same expression gives no second error (CE2405) (#1443)."))

# CE2402 ("cannot destroy '{name}' while it is borrowed") was RETIRED as unreachable:
# `.destroy()` returns `~`, so
# it is only ever a statement of its own, and
# borrow counters are cleared at the end of every statement -- no borrow can be live when
# it runs. Its intent is covered three ways: CE2408 (destroy through a `peek` reference),
# CE2412 (destroy an owner a `let`-borrow binding reads out of) and CE2406 (use after
# destroy). A registered code that nothing can reach misinforms the registry's own promise.

_add(ErrorMessage("CE2403", Severity.ERROR,
    "'{name}' already has an active poke borrow (only one exclusive borrow allowed)",
    Category.BORROW, "A variable can only have one active poke (read-write) borrow at a time to prevent aliasing issues."))

_add(ErrorMessage("CE2404", Severity.ERROR,
    "cannot borrow '{expr}': expression has no stable address",
    Category.BORROW, "A borrow is a pointer, so it needs storage that the frame keeps. A `peek x` / `poke x` argument takes a name or a field chain off one (`poke obj.field`). A `let peek T x = <place>` / `let poke T x = <place>` takes a place: a name, a member or index chain off one, or an `Own@(T).get()` or a `HashMap@(K, V).get_or_insert(k, v)` on one. A `peek` / `poke` pattern binding points into the scrutinee, so the scrutinee must be a place (a name, or a member or index chain off one, #788), or `get`, `first` or `last` of a `HashMap`, a `List` or an array on such a place when the call is the whole scrutinee, or a temporary that the match owns (ruling R11). A call result, a `??`, a literal and a construction are temporaries and have no address. Bind the value first (`let T x = make()`), and then borrow the name."))

_add(ErrorMessage("CE2405", Severity.ERROR,
    "cannot borrow moved variable '{name}'",
    Category.BORROW, "Attempted to borrow a variable whose ownership has been transferred elsewhere: `f(nom x)`, `match nom x:`, a marked field take `nom x.field`, or `x??` over a `Result` local that owns something in either arm (#548) -- the unwrap moves the payload out, so the wrapper is spent (`docs/design/borrow-model.md` S10d). In a generic body a value of a type parameter moves, because some type argument owns (#1070, R5): the template is refused where it is written, and the escape is `Clone` on the parameter and a `.clone()` before the move."))

_add(ErrorMessage("CE2406", Severity.ERROR,
    "use of destroyed variable '{name}'",
    Category.BORROW,
    "A `destroy()` frees what a value holds, so the value is no longer valid. The rule is "
    "for a place: a variable, or a part of it (`w.o`, `t.0`, `self.o`, a payload that a "
    "`poke` binder names, a place that a `let poke` names). After `w.o.destroy()`, a use "
    "of `w.o`, of a part of it, and of a value that holds it (`f(w)`, `w.clone()`, a move "
    "of `w`, a `match` on it) is this error, because the callee can read the part. A second "
    "`destroy()` is a use too. A part that does not overlap it stays valid. A `destroy` on "
    "one path counts after the join, and a `destroy` in a loop counts in the next round. A "
    "rebind of the part, or of a value that holds it, makes it valid again. The `drop()` of "
    "a type that implements `Drop` can read the fields, so a part of such a value needs a new "
    "value before the scope ends. A function that destroys its `poke` parameter, or a part of "
    "it, destroys that place of the caller, whatever its form is (free, generic, extension, "
    "static, perk, `poke self`). A call through a function value takes the union of the "
    "possible targets (#1664): each function whose value the program takes at its type. The "
    "notes then say that the call can destroy the place, and name one function that does, at "
    "its declaration. A call with a target that only a copy of the template knows (a method that a constraint "
    "gives, a method of `self` in a default body, a function value, the `next()` of a "
    "generic type, a `drop()` of a type argument) is judged in each copy. The error then "
    "names the copy, with a note at the call that asks for it."))

_add(ErrorMessage("CE2407", Severity.ERROR,
    "cannot have peek and poke borrows of '{name}' simultaneously",
    Category.BORROW, "A variable cannot have both read-only (peek) and read-write (poke) borrows at the same time. A marked argument (`peek x`, `poke x`), a plain argument that owns and a `poke self` receiver hold their borrow for the statement, so `count(s) + change(poke s)` is refused. A read-only receiver (`self`, `peek self`) is borrowed only while its method runs: `s.add(poke s)` is refused, and `s.count() + change(poke s)` is legal. A view of the receiver that is an argument (`both(s.sleft(2), poke s)`) is a plain argument."))

_add(ErrorMessage("CE2408", Severity.ERROR,
    "cannot modify '{name}' through peek reference (read-only)",
    Category.BORROW, "peek references are read-only. Use poke for mutable access."))

# CE2413 ("a 'let' binding cannot have a reference type") was RETIRED when #409 landed the
# checked reference-typed `let`: `let poke T x = <place>` and `let peek T x = <place>` are
# block-scoped borrow bindings now, with the owner frozen while the binding lives (CE2412),
# one `poke` at a time (CE2403, CE2407), a write through a `peek` refused (CE2408), and a
# consuming use refused (CE2411). What the code guarded against -- two untracked `poke`
# aliases of one variable (#252) -- is CE2403 today. A registered code nothing can reach
# misinforms the registry's own promise, so it is gone rather than kept.

_add(ErrorMessage("CE2412", Severity.ERROR,
    "cannot mutate '{owner}' while '{name}' borrows from it",
    Category.BORROW, "A `let` bound from a read THROUGH an owner -- `let v = h.items`, `let v = c.get(0).or_err(nom e)??` -- BORROWS: it names storage the owner keeps and still frees. Mutating, freeing, rebinding or moving that owner while the binding is live would leave the binding pointing at storage the owner no longer holds. A bare `match` payload binding of an owning payload views the owner's storage the same way, for the arm. A `foreach` over a container iterator (`.iter()`, `.keys()`, `.values()`, `.entries()`) views the container's storage from the loop entry to the loop exit, so a change that can move or free that storage -- a `push`, `insert`, `remove`, `pop`, `clear`, `truncate`, `extend` or `reserve`, a rebind, a `nom` or a `poke` of the container -- is refused in the body; an in-place write (`fill`, `reverse`, an indexed assignment) keeps the storage and stays legal (#956). A view of a struct (a `let`, a `foreach` item, a pattern binder, the answer of a `peek` call) holds a copy of its plain inline parts, so a write of such a part of the owner -- a field, an element of an inline array field, the whole inline array -- is refused while the view is read later (#1714); under a slice or a dynamic array a write of a plain element is legal, and the view reads the new value. A write of the whole fixed array that a `foreach` walks is refused in the body (#1710). A `poke` item of a `foreach` writes the elements, so an earlier view of an element is dead after the loop header (#1598): `let v = xs[0]`, `foreach(poke x in xs.iter()): x.push(1)` and then a use of `v` is refused. An item that owns nothing frees no storage, and a view beside it stays legal. A write through a `poke` reference is a write of the place that the reference points into (#1597): with `let poke i32[] w = h.xs` and then `let i32[] v = h.xs`, a `w.push(2)` before a use of `v` is refused, and so is a push to `w` in a walk of `h.xs.iter()`. A view whose last use is before the write, a view of another field and a copy of a plain element stay legal, and a write of a plain value through the reference frees nothing. A borrowed argument is read DURING its call, so a binding passed to a call that changes its owner (`a.fill(first)`) is a use while the owner changes (#888). An interpolation reads each hole when it joins the holes, so a binding in a hole and a change of its owner in a later hole of the same interpolation (`\"{v} {bump(poke ys)}\"`) is a use after the change (#1404). A view that no `let` names (an element `ys[0]`, a field, a get-out) lives until the call or the join that consumes it ends, so `\"{ys[0]} {wipe(poke ys)}\"` is refused the same way. A hole that is a local or a `var`, or a field or an element under one of any type, is read at the join too, so `\"{x} {modify(poke x)}\"` is refused, with a note at the early hole (#1408): put the change on its own line, or keep the old value in a `let` first. A call reads an operand that owns, and the receiver of a built-in method, where it is, after every argument ran, so a later argument that changes it (`x.find(modify(poke x))`, `s := s.concat(swap_in(poke s))`) is refused the same way; an unmarked operand of a plain type is copied at its position and stays legal (`add(n, bump(poke n))`). So is a `peek self` receiver (`x.plus(bump(poke x))`): the `poke` of the later argument ended before the call runs, so the fault is this read after the change and not CE2407. One change is one error, with a note at each hole or operand that it reaches, and the first one gives the code (#1443). The array of an index or a slice, and the value of a repeat, are read after the index, the bounds or the count, so `xs[reset(poke xs)]` is refused too. A view that reads through a binding or a reference is a use of it: with `let peek string v = s`, each of `both(v.sleft(9), poke s)`, `v.sleft(9)[change(poke s)]` and `v.sleft(9) == changed(poke s)` is refused, also when the view is the answer of a call with a `peek` return. An operator reads its left operand after the right one ran, and a `match` reads each part of a tuple literal after the last part, so `s.trim() == changed(poke s)` and `match (s.trim(), change(poke s)):` are refused too. A call writes an `Inout` receiver that is an element or a field where it is, after every argument ran, and the address of that receiver goes with its owner, so a later argument that changes the owner (`rows[0].push(wipe(poke rows))`, `b.items.push(reset(poke b))`) is refused the same way (#1406); a bare local or `var` receiver keeps its address, so `xs.push(wipe(poke xs))` stays legal. A built-in method that writes its receiver does so after every argument ran, so a slice or a view call in an argument that reads the storage of the receiver (`xs.resize(40, xs[0].trim())`) is refused the same way; a view of a sibling field (`p.left.fill(p.right[0].trim())`) reads other storage and stays legal (#1440). An assignment stores after its value and after each index of its place, and a call writes a `poke` receiver or argument after every argument ran, so a change of the owner there (`x := xs.pop().realise(0)` with a `let poke i32 x = xs[0]`, `x.push(grow(poke rows))`) is a use of the reference after the change. A call changes each unit `var` that its body can change, through its own calls too (#1608, `docs/design/unit-storage.md`), so a view of a `var` ends at `bump()` as it ends at the same write in this body, and an argument or a receiver that borrows the `var` (`show(G)`) is read during the change: pass `G.clone()`. The borrow lasts to the end of the block that declares it, so move the mutation after that block, or take an independent value with `.clone()`. This is Rust's E0502."))

_add(ErrorMessage("CE2414", Severity.ERROR,
    "cannot write to binding '{name}': a match/foreach binding is a read-only view",
    Category.BORROW, "A BARE `match` payload binding and a BARE `foreach` loop binding borrow a value the scrutinee or the container owns. The compiled binding is a private copy, so a write through it -- a mutating method, a field assignment, or a `poke` borrow -- never reaches the owner and is silently lost (issue #253). The binding carries a MODE, and the mode is the escape (HANDLES.md ruling R11): `poke` binds a pointer into the owner's storage, so the write reaches it, and `nom` takes the value outright where the match owns its scrutinee. A copy is the third way -- `.clone()`, mutate, store back -- and a type that owns a resource has none, so for one of those the message names `.share()` instead, exactly as CE2411 does. A rebind of the binding ITSELF is refused with the same code (#590), and the escapes are the same three. It was legal while the binding was believed to be a private copy: the compiled copy is SHALLOW, so the store freed a payload the scrutinee still owned -- a double free the plain-payload case only hid. The position is a column of the kind table (`KindRow.rebind_through`), not a gate of its own: a parameter and a by-value receiver own their slot and stay rebindable."))

_add(ErrorMessage("CE2411", Severity.ERROR,
    "cannot consume '{name}': another owner keeps this value",
    Category.BORROW, "A borrow names storage something else owns and still frees, so a position that takes ownership cannot have it. Three shapes borrow: a `match` payload binding, a `foreach` loop binding over a container, and every read THROUGH a live owner -- a field read (`h.inner`), an index (`rows[i]`), a container get-out (`c.get(0)`, `own.get()`, also under `.or_err(nom e)??`) and `r??` over a BORROWED `Result` (#548; over one the function owns, the `??` spends it instead). The `??` itself is a consuming use when the ERROR type of a borrowed `Result` owns heap, because the Err path puts the error in the returned Err while the owner still frees it (#1171): write `r.clone()??`. A plain error type is copied and stays legal. Reading through a borrow is free; clone it to take an independent value: `{name}.clone()`. A `nom self` method call consumes its receiver and an `as` conversion consumes its operand, so the help names the use of the copy: `r.clone().map_err(f)`, `e.clone() as AppError` (docs/design/error-conversion.md sections 3.2 and 5). Where the OWNER is a local this function holds, `nom {name}` is the third way -- a marked field TAKE, one step off a bare name, which hands the field over and spends the whole receiver (ruling R28, `docs/design/borrow-model.md` S10c). Only a value whose type transitively owns heap (a dynamic array, List, Own, HashMap, a string or a capturing closure) is affected -- a primitive borrow is unrestricted, and so is a string bound directly from a literal, which points into read-only memory and owns nothing. In a generic body a value of a type parameter moves, because some type argument owns (#1070, R5), so the template is refused where it is written, for every type argument: a pass-through generic takes `nom T`, or adds `Clone` to the constraints of `T` and takes `.clone()`."))

# --- The undefined reference POSITIONS (R4) ------------------------------------------
#
# The grammar's `?type` rule is recursive and universal, so `peek T` / `poke T` parses in
# EVERY type position. Semantics defines it for exactly ONE: the parameter. Each of the six
# positions below was accepted and then failed in its own way -- an internal error, a
# dangling read, or silent dead code.
#
# SIX codes, not one parameterized code, following the two precedents this repo already has
# for a type with restricted positions: foreign `ptr` (CE5002/CE5008/CE5009/CE5012) and the
# variadic marker (CE0114/CE0115/CE0116). The reason is that each position has its OWN
# rationale and its OWN way out, which is what the long-form text carries, and each will be
# lifted separately as its feature is designed -- a shared code could only be retired all at
# once. The rejection SITE is shared: one `contains_reference` walk in
# `semantics/type_predicates.py`, called from six places.

_add(ErrorMessage("CE2415", Severity.ERROR,
    "a struct field cannot have a reference type ('{ty}')",
    Category.BORROW, "A `peek` / `poke` struct field parses but has no checked semantics: nothing relates the field's borrow to the value it points at, so the struct may outlive it. Reading such a field is an internal error today (issue #315). Store an owned value, or an index into a container the struct does not own. A borrow inside a struct needs lifetimes and is a possible future feature; until it is designed, the form is rejected."))

_add(ErrorMessage("CE2416", Severity.ERROR,
    "an enum variant payload cannot have a reference type ('{ty}')",
    Category.BORROW, "A `peek` / `poke` enum payload parses and runs with no tracking of any kind, so the enum may outlive the value it borrows (issue #316). It is also how a returned borrow escapes: a `Result@(peek T, E)` is an enum payload, which is the shape that made a dangling read reachable (issue #314). Carry an owned value in the variant. Same lifetime problem as a reference struct field (CE2415)."))

_add(ErrorMessage("CE2417", Severity.ERROR,
    "a function cannot return a reference type ('{ty}')",
    Category.BORROW, "Returning a `peek` / `poke` lets a function hand out a borrow of its own local, and the caller reads it after the frame is gone -- a dangling read that compiles clean today (issue #314). `typesys.py` states the intended rule, 'borrows are function-scoped (end at function return)', and this is what enforces it. Return an owned value, or `.clone()` what you borrowed. Since #1229 a `peek T` return on a named function or method is the BORROWED RETURN, with a source set and no lifetime names (docs/design/borrow-model.md S10h, CE2438 to CE2444), so this code is left for a `poke` return."))

_add(ErrorMessage("CE2418", Severity.ERROR,
    "a reference to a reference is not supported ('{outer} {inner} ...')",
    Category.BORROW, "Both grammar rules for a borrow are recursive, so `peek peek i32` parses -- in a type position and in an expression position (issue #317). There is no double borrow in the language: a borrow of a borrow is the same borrow, and the extra level has no meaning at any layer. Write the single borrow."))

_add(ErrorMessage("CE2419", Severity.ERROR,
    "a reference type cannot be a generic type argument ('{ty}')",
    Category.BORROW, "A container of borrows -- `List@(peek T)`, `HashMap@(peek K, V)`, `Maybe@(peek T)` -- has no defined semantics: nothing relates the stored borrows to the values they point at, and the backend cannot lay one out (issue #318). Store owned values, or indices into a container that outlives the uses. There is NO `Maybe` / `Result` exemption on purpose: those two are exactly how a returned borrow escapes (CE2417). Foreign `ptr` carries the same restriction, as CE5012. The one exception is the ITEM of an iterator (#1227, docs/design/iteration.md): `Iterator@(peek T)` lends its items, and `Iterator@((i32, peek string))` lends one element of a tuple item. Only `peek`, and only at the top of the item or of one tuple element: `Iterator@(poke T)`, `Iterator@(peek (i32, string))` and a `peek` deeper in the item (`Iterator@(List@(peek T))`) are this error. `it.next()` answers `Maybe@(T)` of a lent item as a borrow, but an item that lends one part and owns a resource in another would need `Maybe@((peek string, string))`: that call is this error, and the escape is `.clone_each()` before `next()`."))

_add(ErrorMessage("CE2420", Severity.ERROR,
    "an extension cannot target a reference type ('{ty}')",
    Category.BORROW, "`extend peek T` compiles and is permanently uncallable: a reference target falls through method resolution, so every call reports 'no such method' and the body is dead code the author believes they wrote (issue #319). Extend the referent instead -- the methods on `&T` ARE the methods on `T`, so `extend T` is already callable through a `peek T` / `poke T` receiver. This is the CE2097 shape: an extension that can never be reached is a diagnostic, not silence."))

# --- Method parameters, `self` included (R6) -------------------------------------------
#
# The third and fourth read-only receivers, after the match/foreach binding (CE2414) and
# the `peek` reference (CE2408). All the read-only kinds share ONE gate -- the
# `READONLY_RECEIVERS` rows of `semantics/passes/borrow/kinds.py` -- and each keeps
# its own code because each carries its own
# rationale and its own escape -- the same reasoning as the six position codes above.
#
# The two here are one rule (#298: every parameter of an extension or perk method is a
# borrow) with two escapes: a by-value parameter is redeclared `poke T`, and a receiver
# `poke self` (#327, shipped 2026-08-16). The codes stay separate because the escapes are
# what the help text has to name.

_add(ErrorMessage("CE2421", Severity.ERROR,
    "cannot write through 'self': a method receiver is a read-only borrow",
    Category.BORROW, "An extension or perk method receives `self` as a BORROW: the caller keeps the value (the ruling on issue #298, `docs/design/ownership-conventions.md` S8.6). The compiled receiver is a private copy, so a write through it -- a mutating method, a field assignment, or a `poke` borrow of it -- never reaches the caller. A plain field was silently LOST; an owning field was a double free plus a leak, because the field rebind released the caller's buffer through the copy (issue #326). This is CE2414's rule for the one receiver CE2414 does not cover. The mutating receiver is spelled `poke self` (issue #327): declare the method `extend T name(poke self, ...)` and the write reaches the caller. Alternatively return the new value and let the caller store it."))

_add(ErrorMessage("CE2422", Severity.ERROR,
    "cannot write through '{name}': a by-value {callable} parameter is a read-only borrow",
    Category.BORROW, "Every parameter of every callable is a BORROW of the caller's value unless it says `nom`: a free function, a lambda, and an extension or perk method, `self` and the explicit parameters alike (the ruling on issue #298, extended to every callable by the borrow-by-default ruling). A by-value one is compiled as a private copy, so a write through it -- a mutating method, a field assignment, or a `poke` borrow of it -- never reaches the caller: a plain field was silently lost, and an owning field was a double free plus a leak, because the field rebind released the caller's buffer through the copy. CE2421 is the same rule for the receiver. `{callable}` is \"method\" or \"function\", as the declaration is; the text said \"method\" for a free function too until #1137. The escape: declare the parameter `poke T` and the write reaches the caller, or `nom T` and the callee owns the value."))

# --- Reference bindings (#300 phase 1) --------------------------------------------------
#
# `foreach(poke r in ...)` and `Own(poke inner)` bind a POINTER into the container's /
# pointee's storage, so a write through the binding reaches the owner. The two codes here
# fence the phase-1 boundary: an iterable whose items have no address (CE2423), and the
# match-pattern position, which waits on the enum payload alignment fix (CE2424).

_add(ErrorMessage("CE2423", Severity.ERROR,
    "a reference binding needs addressable elements; this iterable yields values",
    Category.BORROW, "A `peek`/`poke` foreach binding is a pointer into the container's element storage, so the iterable must HAVE element storage. A range (`0..10`) synthesizes its values, and `HashMap.entries()` synthesizes each `Entry` pair on the fly -- there is no address to bind (issue #300). Iterate a container (`arr.iter()`, `list.iter()`, `map.keys()`, `map.values()`) or drop the marker and take the value."))

_add(ErrorMessage("CE2424", Severity.ERROR,
    "a reference binding in a NESTED match pattern is not supported",
    Category.BORROW, "A top-level `Variant(poke x)` binds a pointer into the scrutinee's payload storage and is supported (issue #300 phase 3, on the aligned enum payload layout). A NESTED pattern is different: extraction walks through temporary copies of the inner enums, so a pointer into one writes to storage nobody reads -- the silently-lost-write class of issue #253. Bind the payload by value in the nested pattern, or restructure to match the inner enum at the top level. A tuple pattern follows the same line: an element of the arm's own tuple pattern, also in a tuple pattern inside it, takes `poke` (`(poke n, _) ->`), and a tuple pattern in an enum payload (`Maybe.Some((poke a, b))`) and an enum pattern inside a tuple pattern are nested."))

_add(ErrorMessage("CE2425", Severity.ERROR,
    "a 'peek self'/'poke self' receiver parameter is not valid here",
    Category.BORROW, "The receiver parameter (#327) is the FIRST parameter of an EXTENSION or PERK method: `extend Counter bump(poke self) ~:`. It is not valid in a plain top-level function (a plain function has no receiver -- take `poke T name`), not valid after the first position, and a bare `poke name` that is not `self` is a reference parameter missing its type."))

# --- The `let`-borrow binding (#344) ----------------------------------------------------
#
# The FIFTH read-only receiver, and the last member of the family CE2414, CE2408, CE2421
# and CE2422 close. Its own code rather than a widened CE2414 because the two escapes
# differ: a match/foreach binding is a private DEEP copy, so the only way out is to clone,
# mutate and store back, while a `let`-borrow names storage an owner still holds -- so the
# FIRST answer is "write to the owner".

_add(ErrorMessage("CE2426", Severity.ERROR,
    "cannot write to '{name}': it borrows storage another value still owns",
    Category.BORROW, "A `let` bound from a read THROUGH an owner -- `let v = h.items`, `let v = c.get(0).or_err(nom e)??` -- BORROWS: it names storage the owner keeps and still frees (issue #242). A write through it is not merely lost, which is what CE2414 says for a match/foreach binding: the binding holds its own copy of the descriptor while the DATA is shared, so a mutating method updates a length nobody reads, a field assignment lands on the private copy, and a `.push()` that reallocates frees the OWNER's buffer -- a double free plus a read of released memory that compiled clean before issue #344. Write to the owner directly (`h.items.push(9)`), or take an independent value with `.clone()`, mutate it, and store it back. A rebind of the binding itself reads the same code (#590): the slot holds a descriptor over data the owner keeps, so the store frees a value the owner still holds. One rebind is legal (ruling Q4c, docs/design/slices.md S9): a `let` of a view (a slice, a string slice, an `as_bytes()` view) can take a view whose owners are the same owners or a part of them, `rest := rest[1..rest.len()]`; a view of another owner, a value that is no view and a lent iterator stay CE2426. A parameter that is not `nom`, or a `poke` view of a `let`, can hold an iterator that another name reads as a borrowed one. A store of an iterator that can own its storage there (`it := make()`) reads this code (#1643): no other name sees the store, so an item could outlive its storage. Return the new iterator, or step this one with `next()`. A generic `poke T` parameter can store any `T`, so a call that gives it a borrowed iterator reads this code too. CE2412 is the complementary question -- may the OWNER be changed while the binding lives -- not an alternative to this one."))


# --- Borrow by default: the mode markers (docs/design/borrow-model.md) ------------------
#
# A marked mode is written at BOTH ends -- the declaration and the call site -- and the
# unmarked default is written at neither. `peek` and `poke` already had that symmetry, and
# they get it for free: a reference parameter carries a `ReferenceType`, so a missing or
# wrong marker is CE2006, an argument type mismatch. `nom` changes no type, so it needs a
# code of its own.

_add(ErrorMessage("CE2427", Severity.ERROR,
    "argument mode does not match the declared mode of parameter '{name}'",
    Category.BORROW, "A `nom` parameter takes OWNERSHIP of its argument, and that must be visible where the value is handed over: without the marker, `f(s)` would not show whether `s` survives the call, and the reader would have to open the callee to find out (docs/design/borrow-model.md S3). So the marker is written at both ends, or at neither. Add `nom` at the call site to hand the value over, or drop it if the callee only borrows. `.clone()` is the escape when the caller needs to keep its own value: `f(nom s.clone())`. A built-in method follows the same rule (#1173): its parameters borrow unless its family's table says otherwise, so `m.realise(nom 3)` is this error; a container slot (`push`, `insert`, `Own.alloc`) takes ownership by position, with or without the marker."))

_add(ErrorMessage("CE2428", Severity.ERROR,
    "`nom` has no meaning on the foreign parameter '{name}'",
    Category.BORROW, "FFI is outside the mode system. A C callee never receives a Sushi value: the compiler marshals the argument into a fresh C representation that the CALLER owns and frees directly after the call, so there is nothing for a foreign parameter to take ownership of. Declare the parameter without the marker. The four modes describe how a value crosses a SUSHI call boundary (docs/design/borrow-model.md S5)."))


# --- The unbound chained borrow (#352 ruling, #407) --------------------------------------
#
# The SIXTH read-only receiver kind, and the first keyed on SHAPE rather than on the state
# of a name: a write receiver must reach its root through member and index steps only. A
# chain that crosses a call boundary -- a method call, a `??`, a plain call -- holds a
# temporary copy past that point, so there is no name to hold a `BorrowState` on and the
# write could never reach the owner.

_add(ErrorMessage("CE2429", Severity.ERROR,
    "cannot write through an unbound chained borrow",
    Category.BORROW, "The value past a call boundary is a temporary copy, not the owner's storage: `o.get()` is a get-out, so `o.get().items.push(9)` would land on the copy and be lost, while the `Own` keeps and frees the real buffer (issue #407 -- the write compiled, printed the old length, and the leak counters balanced). A FRESH temporary is rejected by the same rule, because the statement discards the value and the write is dead either way. Bind a clone, mutate it, and rebuild the owner -- `let Holder h = o.get().clone()`, `h.items.push(9)`, `o := Own.alloc(h)` -- or, where the `Own` sits in an enum payload, mutate in place through a nested `Own(poke inner)` reference binding (#300)."))


_add(ErrorMessage("CE2430", Severity.ERROR,
    "'{name}' cannot be the source of a bulk write into '{target}'",
    Category.BORROW,
    "A bulk write borrows its source and writes its destination, and the source may not be "
    "storage the write changes. A growth -- `.extend()`, `.extend_range()` -- may "
    "REALLOCATE the destination's buffer, so `a.extend(a)` would leave the source pointer "
    "dangling in the middle of the copy. A refill -- `.fill()` -- frees each slot before it "
    "stores a copy of the argument, so `a.fill(a[0])` frees slot 0 and then copies freed "
    "memory into every later slot (#867). The refill is refused only when the element type "
    "owns a resource: a plain element such as an `i32` is read by value, nothing aliases, "
    "and `b.fill(b[0])` stays legal. A fixed array follows the same rule, and an index is "
    "read as any slot, so `rows[i].cells.fill(rows[j].cells[0])` is refused too. That is a "
    "memory-safety hole rather than a wrong answer, so it is refused rather than defined. "
    "The escape is `.clone()` (`a.fill(a[0].clone())`), or `.ss(start, count)` for a "
    "range, either of which gives an independent source. CE2412 is the neighbouring "
    "question -- may the OWNER be changed while a `let`-borrow of it lives -- and not this "
    "one, because here the borrow is a method argument. A copy that must read what it is "
    "writing is not this operation at all: a DEFLATE back-reference expands a run by "
    "reading bytes the same loop just wrote, and it stays a per-element loop for that "
    "reason."))

_add(ErrorMessage("CE2431", Severity.ERROR,
    "cannot clone '{type}': it owns a resource, and a copy of it would be a second handle",
    Category.BORROW, "HANDLES.md ruling R3. `.clone()` is the one deep copy, and a derived clone copies a value FIELD BY FIELD. A type that implements the `Drop` perk owns something no field walk can see -- a file or a socket holds one i32 descriptor -- so a derived clone would copy that number and leave two values holding one descriptor, both of which drop. That is a double close, and the copy verb would hide it. A copy verb must not quietly mean a second handle: Rust hit this with Arc::clone, wrote a lint for it, and then demoted the lint. Sushi gives the second-owner operation its own name instead. Use `.share()`, which is dup(2) and says what it does -- an independent descriptor over a SHARED open file description, so the offset is shared too. For concurrent reads of one file the answer is `read_at`/`write_at`, where the offset is an argument and no state is shared. The refusal reaches a struct that HOLDS a resource type, an array of them and a container of them, because cloning any of those copies the descriptor one level down; it is reported at the INSTANTIATION for a generic body that clones, because one monomorphized body serves every type argument and the argument is what makes it illegal."))

# --- The pattern binding MODES (HANDLES.md ruling R11) ---------------------------------
#
# A pattern binding carries a mode, and the three are the ones parameters already have:
# bare borrows, `poke` writes through, `nom` TAKES. The three codes below fence what
# taking needs -- a scrutinee the match owns (CE2432), a whole variant rather than one
# slot of it (CE2433), and storage that can still free itself afterwards (CE2434).

_add(ErrorMessage("CE2432", Severity.ERROR,
    "cannot take '{name}': this match only borrows its scrutinee",
    Category.BORROW,
    "HANDLES.md ruling R11. A `nom` payload binding takes the value out of the "
    "scrutinee, so the match has to OWN the scrutinee to give it away. A TEMPORARY -- a "
    "call result, a constructor, a `??` -- is owned by construction and needs no marker. "
    "A place expression is not: `match r:` leaves `r` the owner, and `r` still frees the "
    "payload at the end of its scope, so a second owner here would be a double free. "
    "Write `match nom r:` to hand the value to the match; `r` is then consumed exactly "
    "as `f(nom r)` consumes it, and a later mention of it is CE2405. Marked at both ends "
    "or neither is the same rule CE2427 states for a call argument. To keep `r`, drop "
    "the marker and read through the borrow, or bind `poke` to write through it."))

_add(ErrorMessage("CE2433", Severity.ERROR,
    "'{name}' is bound by value while this arm takes another payload of the same variant",
    Category.BORROW,
    "HANDLES.md ruling R11, the all-or-nothing rule. What suppresses the match's free is "
    "the WHOLE scrutinee and not one payload slot, so an arm that takes any payload "
    "leaves every other owning payload of that variant with no owner at all -- taking "
    "one and borrowing its neighbour is a leak of the neighbour, not a dangling read. "
    "Mark every owning binding in the arm `nom`, or none of them. A payload that owns no "
    "heap is unaffected: an i32 beside a taken array stays a plain binding. Discarding "
    "the neighbour with `_` does NOT help -- it is the same slot with no name. A "
    "per-slot take needs a drop flag per payload, which is a later change; today the "
    "variant moves whole."))

_add(ErrorMessage("CE2435", Severity.ERROR,
    "cannot use '{name}': '{method}' consumed it",
    Category.BORROW,
    "HANDLES.md ruling R27. A `nom self` method takes ownership of what it was called "
    "on, so the binding is spent by the call. This is not CE2405 and the difference is "
    "not cosmetic: nothing was transferred to another owner that the reader can point "
    "at, and a receiver's mode is DECLARATION-only, so there is no `nom` marker "
    "anywhere on the page. The diagnostic has to carry what the syntax cannot, which is "
    "why it names the method. One code covers every consuming receiver, and the method "
    "name is what tells the two shapes apart: `close()` releases a descriptor and "
    "answers `~`, so nothing went anywhere, while `lines()` and `into_inner()` hand the "
    "value onward. A `nom` ARGUMENT keeps CE2405, because `eat(nom s)` is a real move "
    "and the marker is visible. To keep using the value, do not call the consuming "
    "method -- an owned handle closes itself when its owner leaves scope, so an "
    "explicit `close()` is only for the caller who has to SEE the failure."))

_add(ErrorMessage("CE2434", Severity.ERROR,
    "a `nom` binding is not valid inside an `Own(...)` pattern",
    Category.BORROW,
    "HANDLES.md ruling R11. `Own@(T)` is a heap cell that owns its pointee. Taking the "
    "pointee out with `nom` would leave the cell itself with nothing to free it, because "
    "the only thing that can suppress the match's free is the whole scrutinee -- so the "
    "malloc'd box would leak while the value inside it moved on. `Own(poke x)` and "
    "`Own(peek x)` stay legal: both bind the heap pointer and take nothing. To move the "
    "value out, take the `Own@(T)` itself -- a `nom` binding on the payload that holds "
    "it -- and read through it at the new owner. Freeing the box alone needs an owner "
    "for the cell that survives the move, which is a later change."))

_add(ErrorMessage("CE2437", Severity.ERROR,
    "cannot bind a slice of a temporary array or string: the value is freed at the end of the statement",
    Category.BORROW,
    "A slice `data[a..b]` is a borrowed view of a part of an array, and it never copies "
    "(#1226, docs/design/slices.md, rule S8). A temporary array -- a call result, a "
    "`from([...])`, a `.clone()` -- lives until the end of the statement that makes it. "
    "Inside that statement a slice of it is legal: `send(make()[0..4])` reads the bytes "
    "while the call runs, and the array is freed after it. A `let` keeps the slice after "
    "the statement, so it would view storage that is freed already. Bind the array "
    "first (`let u8[] all = make()`, then `all[0..4]`), or copy the part with "
    "`.ss(start, count)` or `.s(start, end)`, which make a new array that the binding "
    "owns. The same rule holds for `s.as_bytes()` on a temporary string: bind the string "
    "first, or copy with `.to_bytes()`. The same rule holds for a part of the answer of "
    "`split_once` or `rsplit_once` on a temporary string, also under `.or_err(nom e)??`: "
    "bind the string first, or copy the part with `.clone()`. An index of a temporary is "
    "different: `let string s = make()[1]` reads one element out, and that stays legal."))

_add(ErrorMessage("CE2438", Severity.ERROR,
    "the borrowed return of '{name}' has no source: no borrowed receiver, and no borrowed parameter whose type owns a resource",
    Category.BORROW,
    "A `peek T` return gives the caller a view of storage that a SOURCE keeps (#1229, "
    "docs/design/borrow-model.md S10h). The source set is `self` when the receiver is a "
    "borrow (`self`, `peek self`, `poke self`), and each parameter that is not `nom` and "
    "whose type owns a resource (`T[]`, `List@(T)`, `string`, a struct that owns, a "
    "`Drop` type). A plain parameter (`i32 n`, `poke Cursor cur` when `Cursor` holds an "
    "`i32`) keeps no storage that a view could read, and a `nom` parameter is freed when "
    "the function returns. With no source, every answer would view the frame of the "
    "function, so the declaration is refused at its return type. A generic template is "
    "judged where it is written, and a bare type parameter counts as a type that owns: "
    "`fn first@(T)(T[] xs) peek T` has the source `xs` at every type argument. Take the "
    "value that the answer views as a borrowed parameter, or drop `peek` and return an "
    "owned value."))

_add(ErrorMessage("CE2439", Severity.ERROR,
    "a borrowed return is not valid on {position}",
    Category.BORROW,
    "A `peek T` return is legal only on a named function or method with a body: a free "
    "function, an extension method and a static (#1229, docs/design/borrow-model.md "
    "S10h). A LAMBDA is a value that can outlive the call that made it, and its type, "
    "`fn(A) -> B`, has no place to say what the answer borrows, so the caller could not "
    "freeze the source. A PERK contract states one signature for every implementer, and "
    "the source set of an implementation depends on its own target and parameters, so a "
    "contract cannot promise one; for the same reason an implementation method cannot "
    "answer a borrow that its contract does not state. Return an owned value, or move the "
    "borrowed return to a named function or an extension method."))

_add(ErrorMessage("CE2440", Severity.ERROR,
    "a `nom self` method cannot have a borrowed return: it consumes the receiver that the answer would view",
    Category.BORROW,
    "A `nom self` method takes its receiver, and the receiver is freed when the method "
    "returns (HANDLES.md ruling R25). A view of it would outlive the storage it reads "
    "(#1229, docs/design/borrow-model.md S10h). Borrow the receiver (`self`, `peek self`) "
    "to return a view of it, or keep `nom self` and return an owned value: `io/buf.sushi` "
    "`into_parts` is such a method."))

_add(ErrorMessage("CE2441", Severity.ERROR,
    "'{name}' has a borrowed return, so it cannot be a function value",
    Category.BORROW,
    "A function value has the type `fn(A) -> B`, and that type has no place to say what "
    "the answer borrows (#1229, docs/design/borrow-model.md S10h). A call through the value "
    "could not freeze the owners of the source arguments, and the answer could be kept "
    "after its source is freed. So a function with a `peek T` return is refused where it "
    "is named as a value. Call it directly, or wrap the call in a lambda that returns an "
    "owned value (`|i32[] xs| head(xs).clone()`)."))

_add(ErrorMessage("CE2442", Severity.ERROR,
    "a borrowed return `peek T | E` needs a plain error type: '{err}' owns a resource",
    Category.BORROW,
    "In `peek T | E` the mode applies to the `Ok` payload, and the whole `Result` is a "
    "borrow: its holder frees nothing in it (#1229, docs/design/borrow-model.md S10h). An "
    "error that owns a resource (a payload with a `string`, an array, a container) would "
    "then never be freed. Give the error a plain payload, such as a code or an offset: "
    "`MpError.Truncated(i32)`. No error type of the stdlib owns a resource. A type "
    "parameter as `E` counts as a type that owns, because the template is judged where it "
    "is written."))

_add(ErrorMessage("CE2443", Severity.ERROR,
    "cannot return '{value}' from a borrowed return: {reason}",
    Category.BORROW,
    "Each value that a `peek T` function returns must be a borrow whose owner is a source "
    "of the function (#1229, docs/design/borrow-model.md S10h): `self` when the receiver is "
    "a borrow, or a borrowed parameter whose type owns a resource. The owner of a place "
    "is the root of the place (`walk_place`): `xs[a..b]`, `self.data`, `xs[0]`, a `let` "
    "of such a view, a `let` of a part that is read through a `let peek` or a `let poke` "
    "of a source (#1647), an iterator over a source, and the answer of another borrowed return "
    "over the sources are legal. A view of a constant, or an iterator over one, borrows "
    "nothing, because the program keeps a constant for its whole run: it is legal too, "
    "directly and through each `let` and `let peek` (#1666). Six shapes are refused: a borrow of a LOCAL, which the "
    "function frees at the return; a borrow of a parameter that is NOT A SOURCE (a `nom` "
    "parameter, or a parameter of a plain type); a borrow of a TEMPORARY, which is freed "
    "at the end of the statement; an OWNED value (`from([1])`, a literal, the answer "
    "of an owned call), which has no owner after the return; and a lent iterator with an "
    "OWNED SOURCE in its adapter tree (`xs.iter().chain(nom make().iter())`, #1439). The "
    "caller reads the answer as a view of the sources only, so an item of `it.next()` "
    "would borrow the sources and not the iterator, and outlive the owned storage when "
    "the iterator is dropped (iteration.md ruling 12). For that shape, give the owned "
    "source as a source parameter, or drop `peek` and answer an owned iterator (copy the "
    "source, `xs.clone().iter()`): its item then borrows the iterator. The sixth shape is a "
    "view of a fixed array that is INLINE in a copy of a source (#1649): a plain parameter, "
    "a `let`, a bare binder and a temporary hold a copy in the stack frame of the function, "
    "so a slice of an `i32[4]` field there, or an iterator over it, is dead after the "
    "return. Take the parameter with `peek`, or bind the name with `peek`. A buffer of a "
    "`T[]`, a `List@(T)` or a `string` is not in the copy, so a view of one is legal. In `peek T | E` the "
    "rule holds for the payload of `Result.Ok(...)`. Return a view of a source, or drop "
    "`peek` and return an owned value."))

_add(ErrorMessage("CE2444", Severity.ERROR,
    "cannot {use} the answer of '{callee}': it borrows {what}",
    Category.BORROW,
    "The answer of a borrowed return views its source set: the receiver of a method "
    "(`make().trim()`), and each argument that the set names (#1229, "
    "docs/design/borrow-model.md S10h). When such a value is a temporary (a call "
    "result, a `from([...])`), the temporary lives until the end of the statement, so the "
    "answer is legal inside that statement: an argument, the iterable of a `foreach`. A "
    "`let` keeps the answer after the statement, and it would view freed storage. Bind "
    "the temporary value first and use the binding, or copy the answer with `.clone()`. "
    "A lazy adapter, a `.clone()` and a payload (`??`, `realise`, `expect`) of a lent "
    "iterator borrow the same temporary (`words(make()).skip(1)`, #1645), so for an "
    "iterator `.clone()` is no escape: bind the temporary value first, or walk the "
    "iterator in the statement. "
    "A function that takes an iterator with `nom` frees it at its return, with the storage "
    "that the iterator owns. So when the answer can be an item of an iterator that can own "
    "its storage (`first(nom make().split(\" \"))`), the call is refused in each position, "
    "also for a use in the same statement: the storage is gone when the call returns "
    "(#1644, docs/design/iteration.md ruling 12). Give an iterator that borrows a local. A "
    "plain field or element of the answer (`make().trim()[0]`) is a copy, and a `let` of it "
    "is legal. This is "
    "rule S8 of the slice (CE2437) at a call."))

_add(ErrorMessage("CE2445", Severity.ERROR,
    "cannot bind '{name}' to a nested tuple literal of the scrutinee: it builds no tuple",
    Category.BORROW,
    "Ruling 3 of docs/design/tuples.md (#1470). A tuple literal as a `match` scrutinee "
    "builds no tuple, at each depth: each leaf is a root of its own, so a `poke` binder of "
    "a leaf writes through to it and a `peek` binder freezes it. A binder of a WHOLE "
    "nested position (`t` in `(t, 3)` against `((a, b), c)`, in any mode) needs a tuple "
    "value, and no tuple exists there. To build a hidden temporary for it would make a "
    "`poke` write go to storage nobody reads, the silently-lost-write class of #253, and "
    "it would move an owning leaf that the match only borrows. `_` at that position is "
    "legal. Bind the leaves (`((x, y), 3)`), or bind the inner tuple with `let` first and "
    "use that name in the scrutinee."))

_add(ErrorMessage("CE2446", Severity.ERROR,
    "`nom` has no meaning on the whole local '{name}' in a `let` or a `return`",
    Category.BORROW,
    "A `let` initializer, the value of a destructuring `let` and a `return` take a whole "
    "local by position, with no marker: `let string u = s` moves `s`, and `return s` gives "
    "it to the caller. So a marker there says nothing, and one move would have two "
    "spellings (#1615). The rule reads the name and not the type: a plain local, a view and "
    "a reference have the same answer. In these positions `nom` marks one thing, the take "
    "of ONE FIELD out of a local that the function owns (`let File back = nom s.out`, "
    "`return nom self.out`), because a field read with no marker is a borrow "
    "(docs/design/borrow-model.md S10c). A local that the position cannot take keeps the "
    "error of the form with no marker (CE2405, CE2411). Remove `nom`. An argument "
    "is a different position: `f(nom s)` needs the marker (CE2427)."))

_add(ErrorMessage("CE2447", Severity.ERROR,
    "the type parameter '{name}' of a borrowed return cannot be '{type}': an iterator owns "
    "its state",
    Category.BORROW,
    "A `peek T` return gives a view of a value that the caller keeps. An iterator has a "
    "position that changes, so an answer that is an iterator owns its state, and a body "
    "cannot return a borrowed one (CE2411 in a concrete function, "
    "docs/design/borrow-model.md S10h). The template is checked one time, with `T` as a "
    "type that a view can answer, so the type argument is judged from the signature at "
    "each call, before the copy is cut (#1639). `T` is no iterator and no `Result` of one, "
    "in `peek T`, `peek T | E` and `peek (Result@(T, E))`. A struct, a tuple, a `Maybe` or "
    "an array that holds an iterator is legal: the answer is a view. A clone in the body "
    "does not help, because a clone is an owned value and no borrow of a source (CE2443). "
    "The rule is not that of CE2449: it refuses an iterator that owns its storage too. "
    "Use the iterator in place, or give the function the container that the iterator walks."))

_add(ErrorMessage("CE2449", Severity.ERROR,
    "'{name}' owns itself and borrows, so it cannot bind the type parameter '{type_param}'",
    Category.BORROW,
    "A lent iterator (`names.iter()`) owns its cursor, and it borrows the storage that it "
    "walks. Its type does not say that it borrows: `Iterator@(peek string)` is also the type "
    "of an iterator that owns all that it walks. A template is checked one time, with each "
    "type parameter as a type that the check knows nothing about, so its body can keep, "
    "clone, store and return a `T`. That is correct for an owner, and a memory fault for a "
    "value that borrows. So such a value cannot bind a type parameter: a parameter written as "
    "`T`, in each mode (plain, `peek`, `poke`, `nom`), or as `Result@(T, E)`, of a function, "
    "a method, a static and the target of a method. The check is at the call, in the caller, "
    "so no call gives a copy of a template a value that borrows. An iterator that owns its "
    "storage (`0..3`, an iterator over a temporary) and a `string` are legal there. Write "
    "the parameter as `Iterator@(...)`: that parameter knows that its value borrows. Or "
    "clone the container first, so that the iterator owns the copy that it walks. A "
    "construction of a generic struct or enum refuses a lent iterator with CE2411, because "
    "a field is a place that does not know that its value borrows. A function value whose "
    "parameter is written as `T` at an iterator type is CE2093: a call of the value can "
    "give it a lent iterator. A copy of a template can take such a value only when the "
    "value stays in the copy."))

_add(ErrorMessage("CE2450", Severity.ERROR,
    "cannot destroy '{name}': {reason}",
    Category.BORROW,
    "A use after a `destroy()` is CE2406, so the compiler must follow the destroyed place to "
    "the end of its life. It cannot follow four kinds of place, and the `destroy()` itself "
    "is refused there. An element of a container (`xs[i].destroy()`, a field of an element, "
    "a `poke` item of a `foreach`, the slot that `get_or_insert` answers): the index is not "
    "always known at compile time, so no later `xs[j]` could be judged. Rust has the same "
    "rule for a move out of an index (E0507). A value that a lambda captured: the lambda "
    "keeps it, and its next call reads it. A part of a unit `var` (a payload of a "
    "`Maybe`): each function of the program can read it later. A part of the state of an "
    "`Iterator.new`, when its `next()` destroys it: the next round reads it. The rule is the "
    "same when a function destroys its `poke` parameter and the argument is such a place. "
    "Write a new value into the place: the write destroys the old value. Or take the element "
    "out of its container, and destroy it in the arm of a `match` on the `Maybe` that "
    "`xs.pop()` answers (`Maybe.Some(nom x) -> x.destroy()`). To destroy the whole container "
    "(`xs.destroy()`) is legal. A copy of a template can give this error when only the copy "
    "knows the target of a call; a note names the copy and the call that asks for it."))
