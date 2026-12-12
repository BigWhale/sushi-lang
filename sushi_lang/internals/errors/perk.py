"""Perk errors (CE4xxx)."""
from __future__ import annotations

from sushi_lang.internals.errors.registry import (
    Category,
    ErrorMessage,
    Severity,
    _add,
)


# Perk-related errors (CE4xxx)
_add(ErrorMessage("CE4001", Severity.ERROR,
    "duplicate perk definition: {name}",
    Category.PERK, "A perk with this name has already been defined. Each perk must have a unique name."))

_add(ErrorMessage("CE4002", Severity.ERROR,
    "type {type} already implements perk {perk}",
    Category.PERK, "A perk can only be implemented once for each type. Remove the duplicate implementation."))

_add(ErrorMessage("CE4003", Severity.ERROR,
    "unknown perk: {perk}",
    Category.PERK, "The perk is not in the scope of this unit, in an implementation, a constraint or a pack constraint. When no unit declares the perk, define it with 'perk {perk}:'. When another unit or a library declares it, the help names the import that brings it: scope is per unit and not transitive, so a plain `use` in another unit does not bring it here (#1124). When no unit declares it and a source stdlib module declares it (`Default` of `<default>`, `Writer` of `<io/contracts>`), the help names that import (#1517). The predefined perks are in every scope."))

_add(ErrorMessage("CE4004", Severity.ERROR,
    "method {method} signature does not match perk {perk} requirement",
    Category.PERK, "The implementation method signature must exactly match the signature declared in the perk definition. The modes are part of the signature: the receiver mode (`peek self`, `poke self`, `nom self`) and the mode of each parameter. A parameter that the contract takes with `nom` must have `nom` in the implementation, and a parameter that the contract borrows must not have it (#1511). A caller through the perk passes the argument with the mode of the contract, so an implementation with a different mode would free a borrowed value or leak a moved one. The help writes the contract as the implementation must write it. The CE4004 is the one diagnostic of the fault: a call of the refused method adds nothing, direct or in the copy of a generic body that calls it through a constraint (before, that copy gave the internal error CE0149). The arguments of such a call are still checked."))

_add(ErrorMessage("CE4005", Severity.ERROR,
    "missing required method {method} for perk {perk}",
    Category.PERK, "The perk implementation is missing a required method. Each method that the perk declares with no default body must be implemented. A method with a default body is not required: an implementation that omits it gets a copy of the default (#1476). So a header-only implementation `extend T with P` (no colon, no methods) is valid only when each method of `P` has a default. Write the missing method, or give it a default body in the perk."))

_add(ErrorMessage("CE4006", Severity.ERROR,
    "type {type} does not implement perk {perk} required by constraint",
    Category.PERK, "A type constraint requires the type to implement a specific perk. Add an implementation with 'extend {type} with {perk}:'. A call, a written type or a constructor in a generic body (#1070) passes a type parameter on to another generic. The parameter satisfies a constraint only when a constraint of its own promises it: add the constraint to the type parameter of the caller. An extension or a perk implementation can add a bound in its target (`extend@(T: Clone) List@(T)`); a call on a receiver whose type argument does not satisfy it is refused at the call. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6)."))

_add(ErrorMessage("CE4007", Severity.ERROR,
    "method {method} conflicts with perk method from {perk}",
    Category.PERK, "A regular extension method has the same name as a perk method. Rename one of the methods to avoid ambiguity. Every method of the perk counts, also a method with a default body that the implementation omits: the implementation gets a copy of the default, so the type has that method (#1476). For an omitted default, the caret is at the perk name of the implementation. When the implementation is in a bundled stdlib module and the extension method is not (an `extend File read_all` of a program), the caret is at the extension method, the declaration that the program wrote, and a note is at the implementation."))

# CE4008/CE4009 (generic-perk implementation arity) were registered speculatively
# for a generic-perk feature that never landed; CE4010 now rejects generic perks
# at the declaration, so those two codes became unreachable by construction and
# were removed. If generic perks ever land, mint fresh codes.

_add(ErrorMessage("CE4010", Severity.ERROR,
    "perk {name} cannot have type parameters",
    Category.PERK, "Perks cannot be generic. Remove the @(...) type parameter list; constrain generic functions with '@(T: {name})' instead."))

_add(ErrorMessage("CE4011", Severity.ERROR,
    "cannot {action} private perk '{name}' from unit '{current_unit}' (perk is defined in '{owner}')",
    Category.PERK, "Ruling 3 of `docs/design/visibility.md`: a perk carries `public` and is private by default, and what a private perk hides is the CONTRACT. Another unit may not implement it and may not constrain a type parameter with it, because both of those are promises about the perk itself. Calling a method it provides is untouched: method resolution is blind to the caller, so a unit that can name the type can call what the type implements. This is a different rule from CE3005, which is about naming a declaration; a perk contract has its own code because it has its own answer -- the method stays reachable while the contract does not. Mark the perk `public`, or ask its unit for a function that does the work."))

_add(ErrorMessage("CE4012", Severity.ERROR,
    "'Drop' cannot be implemented for '{type}' here: only unit '{owner}' declares that type",
    Category.PERK, "HANDLES.md ruling R2b: the orphan rule, narrowed to one perk. `PerkImplementationTable.replace` lets a consumer's `extend X with P` take over a library's implementation, which is the sanctioned override of decision 11 in `docs/design/visibility.md`. For an ordinary perk that is a feature. For `Drop` it lets a consumer silently stop a handle from closing, so the type that owns a resource is the only one allowed to say what releasing it means. It also bounds the incremental-cache problem: with the rule the declaration and the implementation are in one unit, so one unit's AST hash covers both. Add the implementation to the unit that declares the type, or ask that unit for a function that does the work."))

# CE4013 refused `Drop` on a GENERIC target, because the implementation registered
# under a key carrying the type-parameter names and no concrete instance matched it --
# a silent no-op, worse than a refusal. A generic-target perk implementation is a
# TEMPLATE now, instantiated once per instantiation the program names and registered
# under the interned name, so the key a concrete receiver resolves to is the key the
# implementation is filed under. The rule had nothing left to refuse and the code was
# retired. `extend@(W) BufWriter@(W) with Drop` is what needed it.

_add(ErrorMessage("CE4014", Severity.ERROR,
    "the static marker of the contract and of the implementation of '{perk}.{method}' do not agree",
    Category.PERK, "PC14 of `docs/design/perk-contracts.md` (#1475). `static fn` in a perk declares a method with no receiver, and the implementation writes `static fn` too. The marker is required in both places: a perk method with no parameters is an instance method (`fn to_str() string`), so the compiler cannot infer that a method is static. A static implementation of an instance contract method, or an instance implementation of a static contract method, is this error, in either direction. Relational: the caret is at the implementation, and a note is at the contract method. Write the marker of the contract: add `static` to the implementation, or remove it."))

_add(ErrorMessage("CE4016", Severity.ERROR,
    "'Drop' cannot be implemented for '{type}': no unit declares that type",
    Category.PERK, "The orphan rule of CE4012, at a type no unit declares: a primitive, a `string`, a fixed or a dynamic array (an array template `extend@(T) T[]` included), `List`, `HashMap`, `Own`, `Maybe`, `Result` and the predefined error enums `StdError` and `IoError`. Only the unit that declares a type may say what releasing it means, and no unit declares one of these. Before this code the implementation was accepted and `drop()` never ran, because the compiler gives these types their own release. A resource needs a type of its own: declare a struct that holds the value and implement `Drop` on that struct. A type that a stdlib source module declares (`FileError`, `NetError`, `EnvError`) has a declaring unit, so it is CE4012."))

_add(ErrorMessage("CE4015", Severity.ERROR,
    "perk '{perk}' gives '{method}' a second home: perk '{other}' already provides it",
    Category.PERK, "A name has exactly one home on a type (`docs/design/method-resolution.md`). Two perks that each provide a method of one name on one type leave a call of that name naming neither implementation, and the two bodies would take one symbol. The note points at the first one. Rename the method of one perk, or implement only one of them. A derived method is not a home: a type that derives `compare` from `Ord` may still implement a user perk that provides `compare`, and an explicit call then reads the implementation. The rule holds for a type parameter too (#1070): two constraints of one parameter that both declare a method of one name give it two homes, and the body cannot call the method. Remove one constraint, or rename the method of one perk. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6). A method also has one home in a hierarchy of perks (PC13 of `docs/design/perk-contracts.md`): a subperk cannot declare a method of one of its superperks (`perk Loud: Named:` with a second `fn name()`, with a default body or without one), and two perks of one closure cannot declare one name (`perk Both: Named + Titled`, where both declare `name`). Each is reported at the perk definition. A diamond (`D: B + C`, `B: A`, `C: A`) has `A` one time in the closure, so the methods of `A` have one home and there is no error. A constraint `T: Loud + Named` names `Named` two times, directly and through `Loud`, and that is no error either. Every method of a perk counts on a type, also a method with a default body that the implementation omits (#1476): two perks that each give a type one name are this error when the type writes neither method. For an omitted default, the caret is at the perk name of the implementation, and the note is at the default in the perk."))

_add(ErrorMessage("CE4017", Severity.ERROR,
    "'Clone' cannot be implemented for '{type}': the compiler decides it",
    Category.PERK, "`Clone` is a structural perk. A type satisfies it when it holds no resource, that is when it is not a `Drop` type and holds none in a field, an element or a payload. The built-in `.clone()` is the contract, so an implementation would have no method to override. A handle has no `Clone` on purpose: a copy would close one descriptor twice. `.share()` is the way to get a second owner of a handle. Remove the implementation."))

_add(ErrorMessage("CE4018", Severity.ERROR,
    "cannot clone '{type}': the type parameter '{param}' has no constraint 'Clone'",
    Category.PERK, "A generic body is checked one time, where it is written (#1070). A type parameter is opaque there: the body knows only what its constraints promise. `.clone()` makes a deep copy, and a deep copy of a value that holds a resource is a second handle. So a body can clone a value of a type parameter, or of a type that holds one (a `List@(T)`, a `Box@(T)`), only when the parameter declares the constraint `Clone`. A default body of a perk method is checked the same way, with `Self` as its one opaque type parameter (#1476): it clones `Self` only when `Clone` is in the closure of the perk, and the help asks for a superperk (`perk Twin: Clone:`), because `Self` has no type-parameter list. Every type that holds no resource satisfies `Clone`. A handle does not; `.share()` is the way to get a second owner of a handle. Add `Clone` to the constraints: `@(T: Clone)`. The note points at the type parameter. CE2431 is the refusal of a concrete type that holds a resource. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6)."))

_add(ErrorMessage("CE4019", Severity.ERROR,
    "'Drop' for '{target}' cannot add the bound '{param}: {perk}'",
    Category.PERK, "A `Drop` implementation says how each value of a type releases what it holds. A bound in its target gives `drop()` to some instances of the type and not to others, and an instance that the bound excludes releases nothing, with no diagnostic. So a `Drop` implementation inherits the bounds that its type declares and adds none (#1070). An array target is CE4016."))

_add(ErrorMessage("CE4020", Severity.ERROR,
    "cannot call 'drop()' of the perk 'Drop' on '{type}': the compiler runs it at the scope exit",
    Category.PERK, "The compiler runs the `drop()` method of the predefined `Drop` perk at the scope exit of each value, one time. The contract takes `poke self`, so a written call does not end the life of its receiver: the value stays live, and the scope exit runs `drop()` again. Thus a written call of the `drop` method of `Drop` is an error in every position: on a value, through a `Drop` constraint, and on a field inside a destructor (the compiler destroys the owning fields after `drop()`). The rule reads the perk, not the name: a method `drop` of a user perk is an ordinary method. To end a value early, let it leave its scope, give it to a function with `nom`, or declare a `nom self` method on the type (the `close()` pattern of the stdlib handles). Rust refuses the same call (E0040, explicit use of a destructor method). History: #1198, where the call ran the destructor two times."))

_add(ErrorMessage("CE4023", Severity.ERROR,
    "'Self' cannot stand in {place}",
    Category.PERK, "PC1 and PC2 of `docs/design/perk-contracts.md`. `Self` names the type that implements a perk. It is valid in two places: in a perk definition, where it is the type that will implement the perk, and in a perk implementation `extend T with P:`, where it is `T` (in the signatures and in the bodies; the written `T` stays valid beside it). With a generic target `extend@(T) Box@(T) with P`, `Self` is `Box@(T)`. In every other place there is no implementing type for `Self` to name: a function, a plain extension (`extend Point twin() Self`), a struct field, the target of an implementation. Write the type name there. The error channel of a perk method cannot be `Self` (`fn f() i32 | Self`): an implementing type is not always an error type (PC2). `Self` is a reserved type name, so a struct, an enum, an error type or a perk cannot have it as its name, and a type parameter cannot either (`struct Box@(Self)`, `fn f@(Self)()`, `extend@(Self) Box@(Self)`): the error is at the type parameter, the help says to rename it, and a use of `Self` in that declaration is not reported again (ruling of 2026-12-10, PC23). `Self.make()` is a static call on the implementing type in a perk implementation (#1475), and this error in every other body. A constructor call `Self(...)` is not in the language; a body writes the type name to construct a value."))

_add(ErrorMessage("CE4021", Severity.ERROR,
    "a cycle of superperks: {cycle}",
    Category.PERK, "PC15 of `docs/design/perk-contracts.md`. `perk A: B` makes `B` a superperk of `A`, and the relation is transitive. A perk cannot be its own superperk, directly (`perk A: A`) or through other perks (`perk A: B`, `perk B: A`): the closure of such a perk has no end, and each method of the cycle would need its own implementation first. The caret is at the edge that closes the cycle, and a note is at each edge. Remove one superperk of the cycle. The compiler cuts the closing edge, so the later passes read the other perks as written."))

_add(ErrorMessage("CE4022", Severity.ERROR,
    "'{type}' implements '{perk}' and does not satisfy its superperk '{parent}'",
    Category.PERK, "PC16 of `docs/design/perk-contracts.md`. `perk A: B` promises that each type with `A` also has `B`, so `extend X with A` requires that `X` has each direct superperk of `A`: a written implementation of it, a template that covers `X`, or a derived contract: a struct or an enum derives `Eq`, `Ord`, `Display`, `Hashable` and `Clone` from its fields. There is no implied implementation: `extend X with A` does not implement `B`. The order of the `extend` blocks does not matter. The check asks whether `X` has `B` itself: a superperk that `B` needs and `X` does not have is the fault of `extend X with B`, and it is reported there, one time. The note points at the superperk in `perk A: B`. The predefined `Ord` has no such note, because it has no source. A type with a derived `Ord` that holds a type with a written `Ord` and no `Eq` gets no CE4006: the CE4022 at the written implementation is the one diagnostic. The predefined `Ord` has the superperk `Eq` (PC5): `extend X with Ord` needs an `Eq` for `X`, written or derived, and a struct or an enum derives one. Add `extend X with B`. On a generic or an array target (`extend@(T) Box@(T) with A`), the target must have `B` with the bounds that it declares; a template of `B` with a bound that the target of `A` does not declare does not count. An instance of a generic type that no unit reaches (`extend Box@(string) with Key`) is judged as if it were used. One fault gives one diagnostic: a call or a type that passes `X` to a constraint `T: A` is refused with no CE4006, because this error at the implementation is the cause. As in Rust, `trait A: B` requires `impl B for X` beside `impl A for X`."))

_add(ErrorMessage("CE4024", Severity.ERROR,
    "'Drop' cannot be a superperk of '{perk}'",
    Category.PERK, "PC17 of `docs/design/perk-contracts.md`. A constraint `T: A` promises each superperk of `A`. With `perk A: Drop`, a generic body could call `drop()` through `T`, and CE4020 forbids a written call of `drop()`: the compiler runs it one time, at the scope exit. A resource type implements `Drop` directly. Remove `Drop` from the superperks."))

_add(ErrorMessage("CE4025", Severity.ERROR,
    "an iterator is not a target of a perk implementation: '{target}'",
    Category.PERK, "An iterator (`Iterator@(T)`, `Iterator@(i32)`) is a target of an extension method, but not of a perk implementation (#1515, ruling of 2026-12-11). A perk implementation is filed under a declared type, a primitive, an array or a generic type, and an iterator has none of these homes. To add a method to an iterator, write it as an extension method: `extend@(T) Iterator@(T) show() string:`. The implementation is refused at its target, and this is the one diagnostic for the target: a call of one of its methods adds no second error. A name in the item type that names no type (`Iterator@(Strnig)`) is a different fault, and it is CE2001 beside this one. An unknown perk (`with Nope`) is not reported here: the fix that the help gives (an extension method) removes the perk name, as a tuple target refuses before the perk check (CE2110). Before #1515 the target was CE2001 \"unknown type 'Iterator'\", also with `use <collections/iter>`."))
