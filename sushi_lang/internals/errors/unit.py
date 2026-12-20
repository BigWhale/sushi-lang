"""Unit management errors (CE3xxx)."""
from __future__ import annotations

from sushi_lang.internals.errors.registry import (
    Category,
    ErrorMessage,
    Severity,
    _add,
)


# Unit Management Errors (CE3xxx)
_add(ErrorMessage("CE3001", Severity.ERROR,
    "circular dependency detected: {cycle}",
    Category.UNIT, "Units have circular dependencies that prevent compilation ordering."))

_add(ErrorMessage("CE3002", Severity.ERROR,
    "unit '{name}' not found (expected: {path})",
    Category.UNIT, "A required unit file could not be found at the expected location."))

# CE3003 (a duplicate public symbol, reported for the whole program with no location)
# was RETIRED by `docs/design/unit-namespaces.md` section 6. It refused a program for a
# collision that might never be written, and it had no escape: two libraries exporting
# `sine` could not be used together at all. `CE3012` below is the answer -- at the USE,
# naming every candidate, and lifted by writing `as`.

_add(ErrorMessage("CE3005", Severity.ERROR,
    "cannot {verb} private {kind} '{name}' from unit '{current_unit}' ({kind} is defined in '{owner}')",
    Category.UNIT, "A private declaration can only be named from within the unit that declares it. Mark it `public` to let another unit name it. The `{kind}` and `{verb}` fields carry which kind of declaration it was, so one gate answers for a function, a constant, a struct and an enum rather than four. A generic is no exception (#467): a source library's units are ordinary units at the consumer, so a private generic of one resolves like any other symbol, and this is where it is refused. Before that the only place that noticed was the backend, which had no template to emit. `{owner}` is then the library rather than a unit."))

_add(ErrorMessage("CE3006", Severity.ERROR,
    "unknown stdlib module <{module}>",
    Category.UNIT, "The imported standard-library module does not exist. Check the spelling against the available modules."))

# Producing the output. Both are user or environment conditions, not compiler bugs,
# which is why neither may reach the CE0000 top-level guard.
_add(ErrorMessage("CE3007", Severity.ERROR,
    "no main() function: an executable needs an entry point",
    Category.UNIT, "A program compiled without --lib is linked into an executable, and the linker needs a main(). Add one, or compile the unit as a library with --lib."))

_add(ErrorMessage("CE3008", Severity.ERROR,
    "linking failed: '{cc}' exited with status {status}",
    Category.UNIT, "The C compiler used as the linker rejected the object file. Its own output is attached as a note. Each library of a `link` clause gets a note at the clause that asked for it, a library of a binary `.slib` a note that names the library, and the `-L` directories a note. This is an environment condition, not a compiler bug: a library that the linker cannot find is not installed, or its directory needs `-L`."))

_add(ErrorMessage("CE3009", Severity.ERROR,
    "public {kind} '{name}' names private type '{type}'",
    Category.UNIT, "Privacy on a type is worth nothing if a public signature hands the type out anyway: a consumer would receive a value of a type it cannot name, declare or construct. Rust answers the same condition with E0446. The rule reads what the signature SPELLS -- the return, the error arm, every parameter, a constant's type, a public struct's field and a public enum's variant payload -- and it follows a type argument, an array element, a borrow and a function type into what they carry. What a named type holds is that type's own declaration's business and is fenced there, so a public struct holding a private field hears this once, at the field. Mark the type `public`, or make the declaration that names it private."))

_add(ErrorMessage("CE3010", Severity.ERROR,
    "public {kind} '{name}' {relation} private perk '{perk}'",
    Category.UNIT, "A constraint is part of a signature: a consumer that calls a generic has to satisfy the constraint, which means naming the perk. Rust answers this with E0445. It is not CE4011, and the difference is the direction: CE4011 is a USE-site rule -- the perk is not nameable in that unit at all -- while this is a LEAK rule, where the perk is nameable right there in its own unit and the signature would hand it to a unit where it is not. Mark the perk `public`, or make the generic private. A superperk is part of the contract of a perk in the same way (`public perk Loud: Named`, PC15 of `docs/design/perk-contracts.md`): a type that implements `Loud` in another unit must implement `Named` too, so a public perk cannot extend a private perk. The message then says 'extends' in place of 'constrains a type parameter with'."))

_add(ErrorMessage("CE3011", Severity.ERROR,
    "cannot declare {kind} '{name}': '{owner}' declares it too",
    Category.UNIT, "A TYPE is one name for the whole program. Identity is nominal, so one name is one shape, and a source library's units and a bundled stdlib module are ordinary compilation units at the consumer: a struct or an enum that either of them declares is a name the consumer cannot declare again, even where the library keeps it private and the consumer cannot see it. The compiler used to let the consumer's declaration replace the library's without a word. The replacement was never registered, so the consumer also lost its own declaration, and then heard CE3005 about a private it wrote itself, or CE2027 about a struct shape it never spelled. This code refuses the declaration and names the unit that holds the name. The FUNCTION arm retired with unit namespaces: a function carries the unit that declared it and each unit reads its own, so a consumer may declare a function beside a library's private one. Rename your type. `docs/design/type-identity.md` phase 2 -- an interned name that carries its unit -- is what would lift this."))

_add(ErrorMessage("CE3012", Severity.ERROR,
    "'{name}' is offered by more than one import",
    Category.UNIT, "More than one unit in scope declares this name, and nothing written here says which one is meant. A note points at each candidate. The unit's OWN declaration always wins, so this can only happen where the name comes from somewhere else entirely; a private declaration next door is not a candidate, because it is not nameable. Bind one of the units to an alias and write the name behind it -- `use \"math\" as m` makes `m.sine` the answer -- or rename one of the declarations. This replaces CE3003, which refused the whole program for a collision that might never be written, said so with no location, and left two libraries that both exported one name unusable together."))

_add(ErrorMessage("CE3013", Severity.ERROR,
    "'{alias}' is already bound in this unit",
    Category.UNIT, "An alias binds a name in the unit that wrote it, so it collides with anything else that unit binds: another alias, an `unsafe external` namespace, or one of its own declarations. Two aliases for one import are legal and both work; one name holding two namespaces is not, because a qualified name would have two answers. The note points at what bound the name first. `_` is refused for the same reason: the language binds it as the discard name, so it cannot name a namespace. Rename the alias."))

_add(ErrorMessage("CE3014", Severity.ERROR,
    "a `use` must come before every declaration",
    Category.UNIT, "Every import stands at the top of the unit, after the unit's own doc block if it has one, and a namespace is bound for the whole unit rather than from its `use` downwards. The two halves answer one question today's grammar leaves open in both directions: a `use` is a toplevel, so it may sit anywhere, and a declaration is already order-independent. Go and Java both make the placement mandatory; Rust leaves it to convention. Sushi follows Go and Java, so a reader sees a unit's dependencies in one block. Move the `use` above the first declaration."))

# CE3015 ("{name} needs the stdlib module <{module}>") was RETIRED by epic #1251. It
# refused a call of a stdlib method when the unit of the call did not import the module
# of the method. A method of a built-in type now needs no import, and a stdlib import
# brings names, never methods (`docs/design/extension-visibility.md` R1 and R2). A
# public method of a type that a stdlib module declares travels with the type (R3). So
# no call of a method is refused for a missing import, and no other emit site was left.

_add(ErrorMessage("CE3016", Severity.ERROR,
    "a `public use` takes no `as`",
    Category.UNIT, "`public use X` re-exports what X brings: the importing unit takes X's public names as its own and hands them to its importers, flat behind a flat `use` of it and behind the dot of an aliased one (`docs/design/unit-namespaces.md` section 8.1, Ruling 7). A re-export is of NAMES and never of a namespace, so there is nothing an alias could bind: an alias is local to the unit that wrote it (section 8) and is not exported, and a re-export that carried one would make the importer's spelling depend on a name it never wrote. The alias still binds here, as a plain `use ... as` would, so the one fault gets one diagnostic. Drop the `public` to keep the alias for this unit alone, or drop the `as` to re-export."))

_add(ErrorMessage("CE3017", Severity.ERROR,
    "cannot read '{path}': {reason}",
    Category.UNIT, "The compiler could not read a source file: the main source or a unit it imports. The reason is the operating system's (the path is a directory, the file cannot be opened) or the text is not valid UTF-8, and then the reason names the first byte that is not and its line. Sushi source is UTF-8. This is an input condition and not a compiler bug, which is why it is not CE0000: a source that was not UTF-8 used to reach the top-level guard as an internal error, and an unreadable unit printed a bare line with no code. Save the file as UTF-8, or fix the path."))

_add(ErrorMessage("CE3018", Severity.ERROR,
    "no source file to compile",
    Category.UNIT, "`sushic` needs a `.sushi` file to compile, unless the run only rebuilds the standard library (`--build-stdlib`) or only removes a cache (`--clean-cache`, `--purge-old-cache`). Name the source file: `sushic app.sushi`."))

_add(ErrorMessage("CE3019", Severity.ERROR,
    "cannot write '{path}': '{directory}' is not a directory",
    Category.UNIT, "The output path named with `-o` is in a directory that does not exist, or its parent is not a directory. The binary, the object file, the `.ll` file and the `.slib` are all written beside that path, so the build is refused after the analysis and before any code is generated. The compiler does not create the directory: a mistyped path would otherwise create a directory nobody asked for. This is an input condition and not a compiler bug, which is why it is not CE0000; it used to reach the top-level guard as an internal error, or the linker as CE3008 on an incremental build. Create the directory, or fix the path."))

_add(ErrorMessage("CE3020", Severity.ERROR,
    "cannot write '{path}': {reason}",
    Category.UNIT, "The compiler could not write a file that the command line asked for: the output named with `-o` (the binary, the `.slib`, the object file beside it) or a file in the `--cache-dir` cache. The reason is the operating system's. An `-o` path that is an existing directory, or that is in a directory the user cannot write, is refused after the analysis and before any code is generated; a write that fails later reads the same code. This is an input or environment condition and not a compiler bug, which is why it is not CE0000: a directory at the `-o` path used to reach the linker as CE3008, and a directory that could not be written used to reach the top-level guard as an internal error (#1010). Fix the path, remove the directory, or choose a directory that you can write."))

_add(ErrorMessage("CE3021", Severity.ERROR,
    "`use <{module}>` has no file for this host '{host}' (the hosts are: {hosts})",
    Category.UNIT, "A per-platform standard-library module (#1089) is one bundled source file per platform and architecture, and the compiler selects the file of the host it compiles on. Sushi has no conditional compilation, so a host with no file cannot compile the module at all: every value in it (an `open` flag, a struct offset, an errno number) is a fact about one platform. The supported hosts are the ones the message lists. A new host needs its own file, made with `tests/platform_probe/probe.c` on that host."))

# Extension visibility (`docs/design/extension-visibility.md`, epic #1251).
_add(ErrorMessage("CE3022", Severity.ERROR,
    "method '{name}' comes from unit '{owner}', and this unit does not import it",
    Category.UNIT, "A public extension on a type that its unit does not declare (a built-in type, an array type, the type of another unit) is visible in its own unit and in each unit that imports that unit: with `use \"u\"`, with `use \"u\" as x`, or through a `public use` chain (R6). It is not visible in another unit, even when a third unit of the program imports it, because a method that is visible through an import in another unit breaks when that import goes away. A public extension in the unit that declares its target type travels with the type and needs no import (R5). Add the import that the help names. A project with many such extensions can collect them in one unit with `public use`, so that each unit writes one `use` line. A method of a perk implementation follows the same rule when it is called on a concrete type (R8, #1522): `extend i32 with Default` is in `<default>`, which is not the home of `i32`, so `i32.default()` needs `use <default>` in the unit of the call. The note points at the implementation. A call through a type parameter (`T.default()`) does not need the import, because the bound gives the method."))

_add(ErrorMessage("CE3023", Severity.ERROR,
    "method '{name}' comes from more than one imported unit",
    Category.UNIT, "This unit imports two or more units that each declare a public extension of this name on this type, and this unit declares none itself (C4). A note points at each declaration. Sushi has no qualified method call, so the call cannot say which unit it means, and the compiler does not choose. The error stands at the call: an import that brings two such methods and no call of them is no fault. Move the code that needs each method into a unit of its own, so that each unit imports one of them, or rename one of the methods. An extension that this unit declares itself always wins, and that is the warning CW3007 instead."))

# The stdlib-only `opaque` struct (`docs/design/visibility.md` section 8).
_add(ErrorMessage("CE3024", Severity.ERROR,
    "only a bundled stdlib module may mark a struct 'opaque'",
    Category.UNIT, "The `opaque` marker seals the fields of a struct: outside the unit that declares it, the struct cannot be constructed with its fields, and no field can be read or written. The stdlib uses it for a type whose fields hold a rule that its methods keep, for example the UTF-8 bytes of `StringBuilder`. The marker is not yet a feature of the language for a program or a library: a public form is a later decision. No flag lifts this. Remove the marker. To keep a value correct, give the users of the struct functions that keep the rule."))

_add(ErrorMessage("CE3025", Severity.ERROR,
    "cannot {verb} the opaque struct '{name}' outside its unit '{owner}'",
    Category.UNIT, "The struct is marked `opaque` in its unit, so its fields are sealed: another unit cannot construct it with its fields (positional or named), and cannot read, write or destructure a field. Only the methods of the struct can touch its fields, and so its methods keep the rule of its value. Use the static and the methods of the struct instead: `StringBuilder.new()`, `push` and `size()`, not `StringBuilder(bytes)` or `sb.bytes`. The derived contracts (`==`, `hash`, `Display`, `clone` and the drop) still work, because the compiler writes them and not the program."))

_add(ErrorMessage("CE3026", Severity.ERROR,
    "type parameter '{name}' has the name of a namespace alias of this unit",
    Category.UNIT, "A type parameter of a generic function, a generic struct, a generic enum, a generic extension, a generic perk implementation or a method, or a type pack (`fn f@(...Ts: Display)` beside `use ... as Ts`), has the name of a `use ... as` alias of its unit. In the body, `T.x()`, `T.Spot(1)`, `T.LIMIT` and `let T.Spot s` could then name the type parameter or the namespace, so the compiler refuses the collision and does not choose (#1494). The caret is at the type parameter and the note points at the alias. An alias of another unit is no collision: an alias binds a name only in the unit that wrote it. A collision of an alias with a declaration of the unit is CE3013. CE3026 stops the analysis before the generic passes, as CE4023 does, so the other faults of the program show only after the rename. Rename the type parameter or the alias."))

# The `--lto` flag (ruling U8): the two command lines it refuses.
_add(ErrorMessage("CE3027", Severity.ERROR,
    "'--lto' needs '--opt O1', 'O2' or 'O3', and the level is '{opt}'",
    Category.UNIT, "`--lto` links the bitcode of all the units of a program into one module, and runs the optimizer over that module, so that a call to a function of another unit can be inlined (ruling U8). The optimizer runs only at `O1`, `O2` and `O3`: `--opt none` runs no pass, and `--opt mem2reg` runs only the pass that puts locals in registers. So a lower level with `--lto` would link the program in one module and optimize nothing. The command line is refused before the source is read, and not changed in silence to a level the user did not ask for. The default level is `mem2reg`, so `--lto` always needs `--opt` with it. Add `--opt O1`, `--opt O2` or `--opt O3`, or remove `--lto`."))

_add(ErrorMessage("CE3028", Severity.ERROR,
    "'--lto' cannot be used with '--lib'",
    Category.UNIT, "A `--lib` build writes a source library, a `.slib`. Each program that uses the library compiles its source again in its own build, so the library build links nothing and has no program to optimize as one module (ruling U8). The optimizer of the consumer's build reaches the library code: a consumer that builds with `--lto` links the units of the library with its own units. The command line is refused before the source is read. Remove `--lto` from the library build."))

# The `--explain` flag.
_add(ErrorMessage("CE3029", Severity.ERROR,
    "no diagnostic has the code '{name}'",
    Category.UNIT, "`--explain` takes one code of the diagnostic registry and prints its message and its description. The registry has the compiler errors (CE), the compiler warnings (CW), the runtime errors (RE) and the errors of the package manager `nori` (NE). The word on the command line is none of them: it has a typing error, or it is a code that this version of the compiler does not have. Write the code as the diagnostic prints it, for example `sushic --explain CE2405`. The case of the letters does not matter."))
