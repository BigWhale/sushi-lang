# Semantic Analysis Passes

[← Back to Documentation](../index.md) | [Architecture](architecture.md)

Detailed documentation of Sushi's multi-pass semantic analysis pipeline.

## Pass Overview

There are 18 passes. The passes have NAMES, not numbers, because a number goes out of
order when a pass is inserted between two others.
`SemanticAnalyzer.check()` (`semantics/semantic_analyzer.py`) is the code authority on the
order; this list mirrors it. `_check_multi_file` runs that order, one call per stage,
each named for the stage it runs.

| Pass | What it does | Where |
|---|---|---|
| `collect` | constants, function headers, generic types, externals | `semantics/passes/collect/` |
| `docs` | check each doc block against its declaration ([CE7001](../error-catalog.md#ce7001)-[CE7008](../error-catalog.md#ce7008), [CW7001](../error-catalog.md#cw7001)), and its completeness under `--warn-missing-docs` ([CW7002](../error-catalog.md#cw7002)-[CW7006](../error-catalog.md#cw7006)) | `semantics/passes/docs.py` |
| `unused` | under `--warn-unused`: a private declaration nothing in its unit reaches ([CW1004](../error-catalog.md#cw1004)), an import whose unit names nothing it brings ([CW3006](../error-catalog.md#cw3006)) | `semantics/unused.py` |
| `externs` | extern signatures ([CE5003](../error-catalog.md#ce5003)), [`CW5001`](../error-catalog.md#cw5001), the `ptr` unit gate ([CE5009](../error-catalog.md#ce5009)), the `link` clauses ([CE5017](../error-catalog.md#ce5017)-[CE5019](../error-catalog.md#ce5019)) | `semantics/passes/types/externals.py` |
| `namespaces` | bind what each unit may write behind a dot, and what its flat scope holds ([CE3013](../error-catalog.md#ce3013), [CE3014](../error-catalog.md#ce3014), [CE3016](../error-catalog.md#ce3016), [CE3026](../error-catalog.md#ce3026), [CW3004](../error-catalog.md#cw3004), [CW3005](../error-catalog.md#cw3005)) | `semantics/passes/namespaces.py` |
| `ffi-clash` | fold each link name written as a string constant ([CE5015](../error-catalog.md#ce5015)), then reject an `unsafe external` that names a symbol this build defines ([CE5013](../error-catalog.md#ce5013)). Its instance half runs directly after `monomorphize` (see below) | `semantics/passes/types/externals.py` |
| `entrypoint` | main's whole rule: it exists ([CE3007](../error-catalog.md#ce3007)), a library carries none ([CE3501](../error-catalog.md#ce3501)), it returns an integer ([CE0106](../error-catalog.md#ce0106)), and it takes `string[] args` or nothing ([CE0138](../error-catalog.md#ce0138)) | `semantics/semantic_analyzer.py` |
| `instantiate` | collect every generic instantiation the program asks for | `semantics/generics/instantiate/` |
| `monomorphize` | generic definitions become concrete instances | `semantics/generics/monomorphize/` |
| `resolve` | struct field, enum variant and constant types become concrete; a spelled Result return is interned | `semantics/passes/resolve.py` |
| `finite-types` | reject a type that contains itself by value ([CE2095](../error-catalog.md#ce2095)) | `semantics/passes/finite_types.py` |
| `derive` | auto-derive `hash()` and `clone()` (not `Eq`, `Ord` or `Display`: the contract walk answers those) | `semantics/passes/derive.py` |
| `shadowing` | reject an extension method that collides with a built-in or with a stdlib method on a built-in type, an extension static or a perk static with the name of a built-in static, and a perk method (written, or an omitted default) that a built-in answers before a perk ([CE2097](../error-catalog.md#ce2097)); warn where a unit's own extension hides an imported public one ([CW3007](../error-catalog.md#cw3007)) | `semantics/semantic_analyzer.py` |
| `effects` | which unit `var`s a call can change, transitively; on the AST | `semantics/passes/var_changes.py` |
| `scope` | scope and variable analysis; on the AST | `semantics/passes/scope.py` |
| `typecheck` | type validation and inference; each generic template is checked one time, where it is written, with its type parameters opaque; on SHIR, into `TypeckResults` | `semantics/passes/types/` |
| `lift` | the symbol and the environment of each lambda; on SHIR, into `LiftResults` | `semantics/passes/lift.py` |
| `borrow` | the facts of the borrow rule for each place: the kind of each name, what a view reads (`loans_of`), move or copy or view, the rights of a write, where a value that borrows can go; on SHIR, into `OwnershipResults`. It checks no order of events: that is the check on SLIR (below) | `semantics/passes/borrow/` |

The last four run per unit, in one loop, so the whole-program passes above them see every
unit before any function body is walked. Lowering to SHIR runs in the loop too, after
`scope`; it is not a pass. [The SHIR reference](shir.md) and [the SLIR reference](slir.md)
describe the two IRs as built.

**The move to SHIR** ([the IR design](../design/ir.md), 7.9). The compiler lowers each body
to SHIR after `scope`, and the three SHIR passes walk the SHIR body of each declaration in
the order `typecheck`, `lift`, `borrow`. `typecheck` walks it through one table of arms
keyed on the SHIR class (`types/visit/__init__.py`) and gives each body that it finished
with no error to `lift`. `lift` gives each body that it finished to `borrow`, which walks
the body through a table of its own (`borrow/arms.py`); both tables read one dispatch
(`shir/dispatch.py`). The declaration half of `typecheck` (the signatures, the declared types,
the constraints, the header of each body, the mode of each parameter) still reads the AST,
in 8 modules that a gate pins (`tests/unit/test_body_passes_import_no_ast.py`). `borrow` and
`lift` read no AST. `scope` and `effects` stay on the AST; `effects` runs before the loop,
because `borrow` reads its summary. A construct that a pass does not handle is an internal
error; after an error of the program, the walk of the body ends there, and the error is the
diagnostic. `borrow` gives each body that it finished to the SLIR lowering
(`semantics/slir/lower.py`), which is not a pass: it makes one `SlirFunction` for each body; a
construct that it cannot lower is an internal error. Then
the checks on SLIR (`semantics/slir/borrowck/`) run on each function: the check of a move
(CE2405, CE2435, CE2406) and the check of a view (CE2412 for a change of an owner before a
later read of a view of it; CE2403 and CE2407 for a reference beside a live reference of the
same storage; CE2401 for a read in place after a move in the same statement). `borrow` gives
CE2403, CE2407 and CE2401 only for the marked borrows of one statement (`acquire_borrow`,
`consume_named`). The checks on SLIR
are the one check of the order of events of the borrow rule ([the IR design](../design/ir.md),
8.6, 8.13). The SLIR stage runs after the body passes of the whole program: `borrow` queues
each body, and the gate (`semantics/slir/gate.py`) decides which bodies lower. An error of a
whole-program stage before the per-unit loop, except `docs`, stops every body; these stages
write the tables that every body reads. Any other error stops only the body whose
declaration holds it and each body that depends on a declaration with an error outside its
bodies (a called signature, a named type, a read constant, the template of a copy). A
constant or a `var` whose initializer names a declaration with an error has an error too, to
a fixed point, so a body that reads `A` of `const A = B` depends on `B`. The bodies of the
callees are no dependency. A fault of a body that is reported at the name of its declaration
(CE0107, CE0159: `BODY_FAULTS_AT_THE_HEADER` in the gate) is a fault of that body: it stops
the body and its copies, and not the callers or the users of its type. An error with a code of the checks on SLIR
(`SLIR_CHECK_CODES`) does not count. So a type error in one body does not hide a use after
a move in another body, in any order of the units and of the bodies. The SLIR verifier (`semantics/slir/verify.py`) checks each function that the
lowering finished and the checks accepted; a broken rule is the internal error
[CE0158](../error-catalog.md#ce0158). The backend emits each function from its SLIR
(`backend/slir/`), and a SLIR shape that the emitter does not handle is an internal error.
After the last pass, `codegen_for` makes the `DeclTable` (`semantics/decl_table.py`): the one
frozen table of the declarations that the backend reads (the signatures, the symbols, the folded
value of each constant and `var`). No backend module imports the AST.

`semantics/const_eval.py` is **not** a pass. Three callers reach it as a helper: the
**AST builder**, which reads a fixed array's size while the unit is parsed (so a
size is a literal or a constant of the same unit) and keeps a constant table of its own for it; the `typecheck` pass; and
the backend. The last two share the collect pass's table, and with it the fold memo.

### The word "phase"

"Phase" names the three sub-steps of the `typecheck` pass per statement — resolution →
propagation → validation. It never names a pass. Where a comment in the tree says
"phase" about an issue or a project, it names a work step, not a pass.

## The `collect` pass: headers and constants

**Files:** `semantics/passes/collect/*.py`

### Purpose

Collect global definitions before analyzing function bodies.

### Responsibilities

1. **Constants**: Parse and register constant definitions, and unit variables (`var`) in
   the same table with `is_var` set (`docs/design/unit-storage.md`)
2. **Function Signatures**: Collect return types and parameters
3. **Generic Types**: Register struct and enum definitions. An `error` declaration is an
   enum with `is_error` set, on the `EnumType` and on a generic template, so each instance
   carries it; the two predefined error types (`StdError`, `IoError`) carry it too, and `FileMode` and
   `SeekFrom` do not (`docs/design/error-conversion.md` section 2)
4. **Symbol Table**: Build initial global scope
5. **Visibility**: Record who declared what, and whether it says `public`
6. **Extension methods**, instance and STATIC alike, with `is_static` carried on the
   collected signature (`docs/design/method-resolution.md`). Each record keeps its
   declaring unit and its `public` marker, and the visibility table files a `DeclOrigin`
   of the kind "extension method" under `<target>.<method>`
   (`docs/design/extension-visibility.md`). Two units can each declare one method name on
   one type (C5); one unit cannot (C1, [`CE0101`](../error-catalog.md#ce0101)). The two refusals a static
   brings are structural and so are decided here: a receiver named in the signature or
   the body is [`CE0134`](../error-catalog.md#ce0134), and a static spelling a variant of the enum it extends is
   [`CE2103`](../error-catalog.md#ce2103). A static perk method with a receiver is
   [`CE0134`](../error-catalog.md#ce0134), in the perk collector; the static marker against the
   contract ([`CE4014`](../error-catalog.md#ce4014)) is the `typecheck` pass's contract check.
6a. **The `dont_panic` gate.** `passes/collect/dont_panic.py` reads the marker once, at the
   header of a function, a static, an extension method, a perk implementation method or a
   conversion, so there is one [`CE0152`](../error-catalog.md#ce0152) per declaration and
   not one per index. A bundled stdlib unit and a build with `--dont-panic` pass. In a
   library unit the message names the library. An inert marker is
   [`CW0004`](../error-catalog.md#cw0004), for the author's units only. The AST builder
   sets `IndexAccess.unchecked` on each index under a marked body and stops at a lambda
   (`semantics/unchecked_index.py`); a marker on a lambda, a perk contract method or an
   extern is [`CE6111`](../error-catalog.md#ce6111), in the builder. The backend reads the
   stamp at the two bounds-check sites (`backend/types/arrays/indexing.py`).
7. **The error channel of a written body.** A callable has a channel only when its
   signature writes `| E` or returns an explicit `Result@(T, E)`; there is no default
   error type (`docs/design/error-channel.md`). The collect pass emits [`CE0131`](../error-catalog.md#ce0131) for a `??`
   in EVERY bare function and method body: a free function, an extension method and a
   perk-implementation method (`passes/collect/utils.py`, `functions.py`, `perks.py`).
   It fires once per declaration and covers a template nobody instantiates. Both
   spellings at once (`Result@(T, E1) | E2`) is [`CE2085`](../error-catalog.md#ce2085), here too. A lambda takes its
   channel from its TYPE, which only the `typecheck` pass knows, so the `typecheck` pass
   emits [`CE0131`](../error-catalog.md#ce0131) for a `??` in a bare lambda (`passes/types/expressions.py`).
8. **Conversions.** `extend <Source> as <Target>:` is an `ExtendDef` named `as`, and
   `collect_conversion` (`passes/collect/conversions.py`) judges it in this order: a `??`
   in the body is [`CE0131`](../error-catalog.md#ce0131) (the body is bare); a side that is generic or not an error type
   is [`CE2520`](../error-catalog.md#ce2520); an identity is [`CE2521`](../error-catalog.md#ce2521); a declaration outside the unit of the target
   type (the home module, for a predefined target) is [`CE2519`](../error-catalog.md#ce2519); a second declaration of
   one pair is [`CE0101`](../error-catalog.md#ce0101). An accepted conversion is filed in `SymbolTables.conversions`,
   keyed by the pair of names; a refused one leaves the AST. A conversion is not filed in
   the extension table.

### One predicate for the channel

`has_channel` (`semantics/channel.py`) is the one question "does this callable answer a
Result". Every reader asks it: the `collect` pass ([`CE0131`](../error-catalog.md#ce0131), [`CE2085`](../error-catalog.md#ce2085)), the `typecheck`
pass (the body state, the return rule, the `??` channel, [`CE0107`](../error-catalog.md#ce0107), what a call yields),
the `lift` pass (the desugar of an expression lambda: `return e` when bare,
`return Result.Ok(e)` with a channel), and the backend. Do not test `err_type` directly:
an explicit `Result@(T, E)` return has a channel and no `err_type`.

### One home for the `!` return

A function or an extern whose return is `!` never returns ([the never-return
design](../design/never-return.md)). The `typecheck` pass writes the fact into the callee row
of each call (`ResolvedCall.never_returns`), and the one path predicate
(`semantics/shir/paths.py`) reads it through its `calls` argument. So a statement that is
such a call ends the path for [`CE0107`](../error-catalog.md#ce0107),
[`CE0140`](../error-catalog.md#ce0140) and [`CE0159`](../error-catalog.md#ce0159), for the
joins of the `borrow` pass, and for SLIR lowering. A `return` in a `!` body
is [`CE0160`](../error-catalog.md#ce0160). A `!` call that is not a statement of its own is
[`CE0164`](../error-catalog.md#ce0164) (`check_call`, over the `statement_calls` that
`check_expr_stmt` fills), and a `!` function as a value is
[`CE0163`](../error-catalog.md#ce0163). The `effects` pass needs no change: its summary
is a union over the statements of a body.

### Source order decides the holder of a name in one unit

The collectors run kind by kind, so the collection order is not the source order. Before
they run, `claim_unit_names` (`collect/unit_names.py`) sorts the unit's top-level
declarations by position and refuses each later declaration of a name that an earlier one
of another kind holds: [`CE0006`](../error-catalog.md#ce0006) for a struct beside an enum, [`CE1005`](../error-catalog.md#ce1005) for every other
pair. A refused declaration enters no table. Two declarations of one kind
stay with that kind's collector and its own code.

### `Self`: filled in, then refused everywhere else

The parse makes `ReceiverType` from a bare `Self` in a type position. The collect pass then
applies two rules of `semantics/receiver.py` to each unit:

1. Before the collectors run, a struct, an enum, an error type or a perk named `Self` is
   [`CE4023`](../error-catalog.md#ce4023), and the declaration enters no table.
2. `PerkCollector._collect_perk_impl` first puts the target type in the place of `Self` in
   each method of `extend T with P:`, in its signature and its body (`normalize_method`,
   over `walk_nodes`). Directly after `collect_implementations`,
   `reject_misplaced_receivers` reads `signature_types` and the body walk: a `Self` that is
   left outside a perk definition, and `| Self` in the channel of a perk method, are
   [`CE4023`](../error-catalog.md#ce4023). An implementation whose target is `Self` gives one
   CE4023, at the target.

A CE4023 stops the analysis after the `entrypoint` stage, before `instantiate`, as a refused
pack body does: a `Self` with no implementing type has no type to stand for, and a later
pass would only read the fault back. So after the collect pass, only a perk contract holds
`Self`. A constraint reads it as the type parameter (`_as_implementation`), and the contract
check reads it as the target (`_filled`). An end-of-analysis scan, the declaration table and
the SLIR verifier check that no `Self` reached them.

### A unit is collected after the units it depends on

The compilation order (`UnitManager.topological_sort`) yields every unit AFTER the units
it depends on. The walk itself counts in-degree as "how many units depend on me" and so
produces the opposite; the result is reversed once, and the direction is a ruling
(`docs/design/unit-namespaces.md` section 6.2): a unit's scope is built from what its own
imports declare, so the declaring unit has to be collected already.

A source library's units and a bundled Sushi-source stdlib module are injected as ordinary
compilation units, and `build_dependency_graph` records the edge that an import of one
creates. That is why a library unit comes first without being told to.

A stdlib module that declares methods on the built-in types is also loaded when no unit
imports it: a unit calls or declares a method of that name (R1 of
`docs/design/extension-visibility.md`, `_inject_source_stdlib_units` in
`compiler/pipeline.py`). The load reads the names only, so a user method `gcd` on a user
struct loads `<math/int>`. Such a unit has `Unit.for_methods`. Every pass reads it as an
ordinary unit. After the analysis, `drop_unreached_method_units` removes each such unit
that no kept unit refers to, before the stdlib link set, the code generation, the link and
the `.slib` manifest. A unit with no `for_methods` is kept, and so is each unit that a kept
unit refers to, transitively: a kept `checked_lcm` of `<math/int>` calls `checked_mul`, so
`<math>` stays. The references come from the SLIR (`SemanticAnalyzer.unit_references`,
`slir/references.py`: a direct call, a function value, a `var`, the `next` of an
iterator), and from the record of each reused unit.

The order also serves the two rules that read the perk table when an implementation is
collected -- the perk exists ([`CE4003`](../error-catalog.md#ce4003)), and its marker lets this unit implement it
([`CE4011`](../error-catalog.md#ce4011)). A perk declared next door is in the table when the implementing unit is reached.
Six perks are in the table before any unit is collected: `Drop`, `Hashable`, `Eq`, `Ord`,
`Display` and `Clone`, the compiler's own (`register_predefined_perks`). The contracts of
`Eq`, `Ord` and `Clone` write the implementing type as `Self` (`ReceiverType`), as a user
perk can. The constraint check reads `Hashable` through the derive
pass's predicate, `hashability_of`, and `Eq`, `Ord` and `Display` through the contract
walk (`operand_contract`), so no implementation table entry stands for a derived hash or
a derived contract.

The superperks of a perk (`perk Loud: Named:`, #1474) are judged in this pass too, by
`PerkCollector.collect_definitions`, at the end of the definitions of each unit. A
superperk is in the unit or in a unit that it imports, so the compilation order has
collected it already. The order of the checks:

1. `PerkTable.reject_cycles`: a depth-first walk from each perk of the unit.
   A cycle is [`CE4021`](../error-catalog.md#ce4021), with a note at each edge, and the
   edge that closes it is cut. It runs before any closure walk.
2. A `Drop` superperk is [`CE4024`](../error-catalog.md#ce4024), and its edge is cut.
3. One home in the hierarchy: two superperks whose closures declare one method name, and a
   method of the perk that a superperk declares too, are
   [`CE4015`](../error-catalog.md#ce4015).

`PerkTable.superperks_of` and `PerkTable.closure` are the one walk of the edges (gate
`tests/unit/test_perk_closure_is_one.py`). The function collector builds each opaque type
parameter with the closure of its constraints (`TypeParameter.implied`), so the template
check, the method lookup on `T` (`promising_perks`, which answers the HOME perk of a
method) and `satisfies` read one fact. A superperk is a site of `signature_constraints`,
so the constraint rules read it with no code of their own: the use-site rule
([`CE4011`](../error-catalog.md#ce4011)) in this pass, and [`CE4003`](../error-catalog.md#ce4003),
the qualifier and the leak rule ([`CE3010`](../error-catalog.md#ce3010)) in the typecheck
pass. The `unused` pass reads the same sites, so a perk or an import that only a
superperk list names is live.

[`CE4022`](../error-catalog.md#ce4022) (a target that does not satisfy a direct superperk)
needs every implementation of every unit, so the typecheck pass reports it:
`validate_perk_implementation` for a concrete target, and `check_perk_template` for a
generic or an array target, on its opaque target. An instance that no unit reaches is
interned in an overlay (`template_scope`) for the question. A constraint refusal whose own
perk holds and whose superperk does not gives no [`CE4006`](../error-catalog.md#ce4006):
`validate_constraint` keeps it in `PerkTable.unmet`, and at the end of `check()` the
analyzer reports the CE4022 of each kept refusal that no pass reported. The analysis can
stop after `monomorphize`, before the typecheck pass, so this is the place that always
runs. A type with a derived `Ord` that holds a type with a written `Ord` and no `Eq` has no
implementation to keep the refusal against; it is kept against each held type that the
derived walk of `Ord` answers with a written `Ord` and has no `Eq` (`_mute_held`, #1491), and
the CE4022 at that type is the one diagnostic. A walk that names no such type keeps it against
each type with a written `Ord` and no `Eq`. A kept
refusal in a build with no error is an internal error (`CE0015`).

### Example

```sushi
const i32 MAX = 100  # Register constant

struct Pair@(T, U):   # Register generic struct
    T first
    U second

fn add(i32 a, i32 b) i32:  # Register signature
    return a + b
```

**Output**, in `SymbolTables` (`semantics/tables.py`):
- `tables.constants`: a `ConstSig` for `MAX`
- `tables.functions`: a `FuncSig` for `add`
- `tables.generic_structs`: the template of `Pair`

### One seam for who may name what

`semantics/visibility.py` is the one answer to "may unit U name declaration D". One record
(`DeclOrigin`), one predicate, and four sets that classify every kind the declaration walk
yields: a kind carries its own marker, follows the declaration it is part of, follows the
type it is attached to, or has no visibility at all.
`tests/unit/test_visibility_seam_is_total.py` asserts the union is exactly the walk, in
both directions, so a new declaration kind cannot get half the rule.

The table is filled at the END of each unit's collection, from `declarations()` -- the same
total walk the `docs` pass uses -- so the gate on that walk protects the seam. The merger
replays it once per unit, which is why `record()` is idempotent.

Two facts it has to carry beyond the marker. **A name with no record is public**: the
compiler synthesizes types nothing declared (a monomorphized instance, a lifted closure
environment, `FileMode`), and none of them can carry a source marker. And the table
remembers the LOSER of every contested name, because a unit that declared a name must
never be shown its own code measured against somebody else's declaration.

The rules that read it live where the use is: `passes/types/visibility.py` for a call and a
bare constant read, the type funnel for a named type, the collect pass itself for a
TYPE declaration that collides with a library's ([CE3011](../error-catalog.md#ce3011)) or a declaration that promises
something about a private perk ([CE4011](../error-catalog.md#ce4011)), and `passes/types/public_signatures.py` for the leak fence ([CE3009](../error-catalog.md#ce3009),
[CE3010](../error-catalog.md#ce3010)). `docs/design/visibility.md` is normative.

### One reporter, many files

This pass is the only whole-program pass that walks every unit's AST while sharing ONE
reporter -- the per-unit passes each build their own through `_unit_reporter(unit)`. A span
is meaningless without the file it came from, so `CollectorPass.run` names the unit it is
reading (`Reporter.origin`), and `Reporter._record` stamps it onto every diagnostic the pass
raises. So a diagnostic about a declaration in a non-entry unit names the file of that unit,
not the entry file.

A `first defined here` note needs one thing more. It points at a table entry, and the entry
may have been made while a DIFFERENT unit was being collected, so each record remembers its
own file: `files` beside `spans` on the struct and enum tables, `PerkTable.files`, and a
`filename` field on `FuncSig`, `ConstSig` and `ExternalSig`. `note_first_declaration` is the
one place that reads them.

### Constants

A constant initializer is a constant expression: literals, other constants, operators,
`as`, and a struct construction or an enum variant whose arguments are all constant. The
fold is `semantics/const_eval.py`. A constant cannot call a function or a method. A unit
variable (`var`) also takes an empty container (`List.new()`, `from([])`).

### FFI External Collection

`semantics/passes/collect/externals.py` builds an `ExternalTable` from each
`unsafe external "C"` block: a namespace-keyed map of `ExternalSig` (Sushi name,
link name, param/return types). It rejects duplicate names within a namespace. The
same module holds `LinkNames` and `reject_disagreeing_link_names`, which the `ffi-clash`
step runs over every unit after it folds the link names: two declarations of one link
name with other C types are [`CE5001`](../error-catalog.md#ce5001), and each `RESERVED_EXTERNS` built-in is the first
declaration of its name (#1099). The table is exposed as `collector.externals` and threaded
into the scope pass, the type validator, and the backend.

The C-ABI allowlist check ([`CE5003`](../error-catalog.md#ce5003)) and the [`CW5001`](../error-catalog.md#cw5001) four-guarantee warning live
in `semantics/passes/types/externals.py::validate_external_signatures`, run right
after collection.

[`CE5013`](../error-catalog.md#ce5013) has two halves. The `ffi-clash` step checks every symbol that exists before
`instantiate`: a function, a constant, a library record, a generated symbol. A
monomorphized instance exists only after `monomorphize`, so
`SemanticAnalyzer._check_instance_clash` runs the second half directly after that pass
(#1113). It reads the instance signatures through the same `_declaration_emitting`. The
symbol of an instance takes its home unit: the unit that declared the generic
(`<unit>$ident__i32`, or the prefix of a source library's unit). `generics/synthesis.py` writes that home unit
on the signature and on the body, and the back end's `declaring_unit` reads the same
value from the body, so the two layers cannot disagree.

## The `docs` pass: a doc block against its declaration

**File:** `semantics/passes/docs.py`

A doc block is part of the declaration (`docs/design/documentation.md`), so the compiler can
check what the block claims against what the declaration says. A `- Parameter q:` that names
no parameter of this function is wrong, and the compiler knows it is wrong.

```sushi
##:
Adds two numbers.

- Parameter q: CE7001 -- there is no parameter called q.
:##
fn add(i32 a, i32 b) i32:
    return a + b
```

Eight errors and one warning, all of them always on. `check_docs` is the entry point:

| Condition | Code |
|---|---|
| a `- Parameter` tag names no parameter of this callable | [CE7001](../error-catalog.md#ce7001) |
| two `- Parameter` tags for one name | [CE7002](../error-catalog.md#ce7002) |
| a second `- Returns:` or `- Errors:` | [CE7003](../error-catalog.md#ce7003) |
| an unrecognised tag keyword | [CE7004](../error-catalog.md#ce7004) |
| a block in a body that is not the first item | [CE7005](../error-catalog.md#ce7005) |
| a declaration with a block above it and a block first in its body | [CE7006](../error-catalog.md#ce7006) |
| an `- Example:` tag that introduces no fenced block | [CE7007](../error-catalog.md#ce7007) |
| a fence inside a block that is never closed | [CE7008](../error-catalog.md#ce7008) |
| a block that documents nothing | [CW7001](../error-catalog.md#cw7001) |

Every check finds a claim that CONTRADICTS the declaration, which is why none of them is
behind a flag.

### Behind `--warn-missing-docs`

Completeness is the other half, and it is policy rather than contradiction, so the CALLER
decides. `check_missing_docs` is a second entry point, and `_check_multi_file` runs it in
the same loop only when the flag is set. The pass holds no policy flag of its own: that is
what keeps the always-on side unable to drift behind a flag.

| Condition | Code |
|---|---|
| a declaration with no doc block | [CW7002](../error-catalog.md#cw7002) |
| a documented callable with a parameter that no `- Parameter` tag names | [CW7003](../error-catalog.md#cw7003) |
| a documented callable that returns a value, with no `- Returns:` | [CW7004](../error-catalog.md#cw7004) |
| a documented function that declares `\| E`, with no `- Errors:` | [CW7005](../error-catalog.md#cw7005) |
| a unit with no doc block | [CW7006](../error-catalog.md#cw7006) |

Three rules shape the table. Every declaration is asked, public and private, because an
internal API is documented surface too. `fn main()` and the `unsafe external` seam are the
two exemptions, named in one predicate. And [CW7003](../error-catalog.md#cw7003), [CW7004](../error-catalog.md#cw7004) and [CW7005](../error-catalog.md#cw7005) presuppose a block:
a declaration with none collects [CW7002](../error-catalog.md#cw7002) and stops, so one omission is one diagnostic.

### One walk

`declarations()` yields every declaration of a unit with the word for its kind, block or
none. `documented()` filters it, and `check_missing_docs` asks each yield whether it
carries a block. `tests/docs_sweep.py` reads the same walk, and its order is fixed: the
sweep numbers its generated `doc_example_<n>` helpers from it.

### Placement

Placement is load-bearing on one side. The pass needs the merged unit table and nothing
later, and it must run before `instantiate` and `monomorphize`: a generic's block is written
once, and checking it afterwards would report one mistake once per instantiation. The
completeness lint has a second reason to stay there. `register_synthesized_function`
appends a monomorphized clone to a unit's own `ast.functions`, so a lint that ran later
would demand a doc block on every instance the program asked for.

Library units are skipped, both ways. A consumer must not be told about the library
author's doc typos, and must not be warned once per undocumented symbol in every library
it imports.

The test runner's stdlib doc-block gate sets the hidden environment variable
`SUSHI_STDLIB_DOC_GATE=1`. It has no CLI flag, in the style of `SUSHI_SPELLING_GATE`. When
it is set, the pass also checks each BUNDLED stdlib unit, the units whose name is in
`SOURCE_STDLIB_MODULES` (`semantics/stdlib_registry.py`), and `--warn-missing-docs` adds the
completeness lint on them. A unit of a source library stays skipped. The runner compiles
one program that imports every bundled module, because a stdlib module is never built
alone. When the variable is not set, the pass skips every library unit.

## The `unused` pass: dead private declarations and unused imports

The pass runs only under `--warn-unused`. A private name is visible only in its own unit,
so the pass checks each unit alone, over the WRITTEN declarations of the unit.

**[CW1004](../error-catalog.md#cw1004).** The roots of a unit are every `public` declaration, every perk implementation
and every conversion (no call names them), the `unsafe external` blocks, and `fn main()`.
The pass starts at the roots and follows each name that a reached declaration mentions.
A private constant, variable, struct, enum, perk, function or extension method that it
does not reach is dead. Only its own unit can call a private extension method (R4 of
`docs/design/extension-visibility.md`), so the unit is the whole question for it too. A
`foreach` calls `next()` with no written name, so a `foreach` mentions `next`.

**[CW3006](../error-catalog.md#cw3006).** A `use` line is used when the unit mentions a name that the import brings: a
name the imported unit declares or re-exports (`Provider.members`, the walk the
`namespaces` pass reads), the alias of an `as` import, or a method that only the import
makes callable: a public extension of a unit it reaches on a type that the unit does not
declare (R6, the predicate `needs_import` in `semantics/visibility.py`), or a method of a
perk implementation of that unit on such a type, because the import can be what loads it.
A stdlib method on a built-in type (R1) and a public method of the home unit of a type
(R5) need no import, so neither is a use. A `public use` is a root and the pass never reports it. The pass does not
report an import of a library.

The names that a declaration mentions are all the strings in its subtree, but not the doc
blocks and not the string literals. This is more than the declaration uses: a local that
has the same name as a private function keeps the function alive. Thus the lint can miss a
dead declaration, but it does not report a live one. The AST builder folds the size of a
fixed array to a number. It also keeps the name of the constant that the size names, in
`ArrayType.size_name`, and the pass reads that field. The field is not part of the type
identity.

### Placement

The pass runs immediately after `docs`, for the same reason: it must read the written
declarations. `monomorphize` adds the instances.

Library units are skipped. The test runner's dead-code gate sets the hidden
environment variable `SUSHI_STDLIB_DEAD_GATE=1`. When it is set, the pass also checks each
bundled stdlib unit, in the same way that `SUSHI_STDLIB_DOC_GATE=1` works for the `docs`
pass. The runner compiles the program that imports every bundled module, and each program
under `toolchain/src/`, and fails the run on a [CW1004](../error-catalog.md#cw1004) or [CW3006](../error-catalog.md#cw3006) in one of those files.

## The `externs` pass: FFI signature validation

**File:** `semantics/passes/types/externals.py`

Runs over every unit right after `collect`, so no later pass ever meets an extern the
C ABI cannot carry.

- `validate_external_signatures()` — the C-ABI allowlist ([`CE5003`](../error-catalog.md#ce5003)) and the [`CW5001`](../error-catalog.md#cw5001)
  four-guarantee warning. A variadic libc extern must be declared `var_arg`; a fixed
  declaration reads garbage on Apple arm64.
- `validate_ptr_unit_gate()` — `ptr` is opaque and quarantined to a unit that declares
  the extern block it came from ([`CE5009`](../error-catalog.md#ce5009)).
- `link_requests()` — the name rules of a `link` clause
  ([`CE5017`](../error-catalog.md#ce5017)-[`CE5019`](../error-catalog.md#ce5019)), and one
  `LinkRequest` for each name into `SemanticAnalyzer.link_requests`. The pass reads every
  unit with an AST, a unit whose object comes from the cache included, so the link plan
  of the backend has every clause of the program.

See `docs/ffi.md`.

## The `namespaces` pass: what a unit may write behind a dot

**File:** `semantics/passes/namespaces.py`; the seam is `semantics/namespaces.py`.

Builds one `NamespaceTable` per unit, because an alias is local to the unit that wrote
it. A namespace is a binding from a name to a set of declarations, and three providers
make one:

| Provider | Bound by |
|---|---|
| `ExternalNamespace` | an `unsafe external "C" as <ns>` block |
| `UnitNamespace` | `use "path" as N`, a library unit, a bundled source module |
| `GenericNamespace` | `use <collections/hashmap> as N` -- the built-in the import activates |

A binding holds the PROVIDER and never the written path: `_inject_library_source`
renames a library's units and leaves `UseStatement.path` alone, so an alias built from
the path would break the moment a library unit imported its sibling.

A stdlib provider also lists the PREDEFINED enums homed at its module.
No unit declares `FileMode`, so no declaration record can say who may write it; the
`collect` pass stamps each of the four with its home (`EnumType.home_module`, the table
is `passes/collect/enums.py:PREDEFINED_ENUM_HOMES`), `homed_enums` reads the stamp for
the provider, and the typecheck pass's type-position gate (`reject_out_of_scope_type`)
reads it to refuse the bare name where the home is not imported -- the `HashMap` rule.
`StdError` carries no home and stays global.

A provider COMPOSES what its unit re-exports (`unit-namespaces.md` section 8.1, Ruling
7). `_unit_provider` reads the unit's own `public use` statements and builds a provider
for each through `_provider_for`, recursively and with a visited set, so a chain composes
and a cycle terminates. `Provider.reaches` walks the chain once -- the provider, then each re-export in
written order, then theirs -- and both halves of the answer read it: `lookup`/`members`
for the dot, and `_scope_of` for the flat scope, which puts every reached unit and
generic into the importer's `UnitScope`. A binding a re-export answers carries the
re-export's own provider, so the back end routes a call through `sh.origin` to the unit
that declares `origin`.

Six rules:

- [`CE3014`](../error-catalog.md#ce3014) -- a `use` below a declaration. The span comes from the AST builder.
- [`CE3013`](../error-catalog.md#ce3013) -- the alias is already bound in this unit: another alias, an FFI namespace,
  or one of its own declarations. `_` is refused too, as the discard name.
- [`CE3026`](../error-catalog.md#ce3026) -- a type parameter that the unit writes has the name of one of its
  `use ... as` aliases (`unit-namespaces.md` section 8). The caret is at the type
  parameter, and a note points at the alias. The analysis stops after the `entrypoint`
  stage, as for a CE4023, so a `T.` in the body gives no second diagnostic.
- [`CW3004`](../error-catalog.md#cw3004) -- the `as` reached no name. A warning, because a namespace is empty for
  three reasons and only one is a mistake (`unit-namespaces.md` section 4.4). An aliased
  import still brings the public extensions of its unit on types that the unit does not
  declare (R6), so the import itself can still do its work.
- [`CE3016`](../error-catalog.md#ce3016) -- `public use ... as`. A re-export is of names and not of a namespace; the
  alias still binds, so the one fault gets one diagnostic.
- [`CW3005`](../error-catalog.md#cw3005) -- a `public use` whose import brings no PUBLIC name. The provider holds the
  privates too (so `u.hidden` is [CE3005](../error-catalog.md#ce3005) and not "no such name"), and the count here is
  of what the re-export can hand on.

### Why it stands between `externs` and `ffi-clash`

A provider needs what `collect` produces and nothing later. `collect`
fills a unit's own declarations and the FFI table; a library's
units are ordinary units, so `collect` fills theirs too. `ffi-clash` is the first step that asks whether a name is already taken, and
the first that has to ask it of ONE unit.

### Two seams, in order

This pass answers WHERE a name may be written. `semantics/visibility.py` answers WHETHER
it may be named. So a namespace holds a unit's declarations whatever their visibility,
and a private one is refused at the use site with [`CE3005`](../error-catalog.md#ce3005) -- filtering privates out
would turn "not yours" into "no such name".

The `scope` pass reads the table through `_is_namespace`, which holds the local-wins rule.
SHIR lowering reads the answer of that pass for the name before the dot, and asks the table
what the member is (`DeclLookup.member_kind`). The typecheck pass asks the table for a
qualified type and a qualified perk.

## The `entrypoint` pass: main's rule

**File:** `semantics/semantic_analyzer.py` (`_check_entrypoint`)

The ONE home of main's rule. It checks four things, in this order:

1. an executable carries a `main` -- [`CE3007`](../error-catalog.md#ce3007);
2. a library carries none -- [`CE3501`](../error-catalog.md#ce3501);
3. `main` returns a BARE integer type (i8-i64, u8-u64), the exit code -- [`CE0106`](../error-catalog.md#ce0106). A
   `| E` on `main`, or a `Result@(T, E)` return, is [`CE0106`](../error-catalog.md#ce0106) too, and a `??` in its body
   is [`CE0131`](../error-catalog.md#ce0131) from the `collect` pass;
4. `main` takes no parameters or exactly one `string[] args` -- [`CE0138`](../error-catalog.md#ce0138). The answer
   sets `main_expects_args` for the back end.

The build kind reaches the analyzer as the `is_library` keyword, the way the library
linker does. The `args` array is a BORROWED view of argv, so moving it is [`CE2410`](../error-catalog.md#ce2410).

CW3003, the foreign-extension warning of the pipeline, is retired (epic #1251): under R6 of
`docs/design/extension-visibility.md`, an extension on a type that a library does not
declare is visible only where its unit is imported.

## The `instantiate` pass: generic instantiation collection

**Files:** `semantics/generics/instantiate/*.py`

### Purpose

Detect which generic instantiations are needed.

### How It Works

1. Traverse AST looking for generic types
2. When `List@(i32)` appears, record it
3. When `.push()` is called on `List@(i32)`, record `List@(i32).push`
4. Build complete set of required instantiations

### A generic call's substituted signature

A call to `fn wrap@(T)(nom T v) Box@(T)` with a string names `Box@(string)`, and the program
may name that instantiation nowhere else: a `match` arm binds the payload, or the value is
passed straight on. The generic-target PERK-implementation copies are cut from
the set this pass collects (a generic-target extension copy is cut at a call, see "A call
cuts an extension copy"), so the pass records the SUBSTITUTED signature of every generic
call it resolves -- the return, the `Result` the declaration wraps it in, and the parameters
-- through the same type walk a concrete declaration gets.

A `match` over a generic call with explicit type arguments types its arm bindings from that
substituted signature.

### The early passes do not infer

This pass and the `monomorphize` pass type no expression (ruling E4). They collect what the
program writes: an explicit type argument, a written type, and a generic function value
against the type of its position. A call that only its arguments solve is cut late, when the
typecheck pass asks for its instance (`docs/design/ir.md`, "A late instance"). Name
resolution reads the program tables (`SymbolTables`) directly. The gate is
`tests/unit/test_early_passes_do_not_infer.py`.

### Where a type names an instantiation

A type names an instantiation in every position that HOLDS a type, and the reader of those
positions is `type_walk.walk_named_types` -- the one walk over a type. `peek Box@(string)`,
`fn(i32) -> Box@(string)` and a struct field of that function type each name `Box@(string)`.
A hand-written recursion that sees only an array, a struct and an enum misses those
positions, so this pass does not write one.

There are two node handlers over that one walk, because the two readers see two spellings of
one instantiation. `instantiate/type_collection.py` reads a WRITTEN type -- a
`GenericTypeRef`, whose arguments the resolver resolves -- and
`monomorphize/functions.extract_type_instantiations` reads a SUBSTITUTED one, which IS the
instance and carries the base it came from. `tests/unit/test_instantiation_collection_is_total.py`
is the gate: a kind the walk enters needs an answer from both.

### Example

```sushi
let List@(i32) nums = List.new()  # Collect: List@(i32), List@(i32).new
nums.push(42)                     # Collect: List@(i32).push

let List@(string) names = List.new()  # Collect: List@(string), List@(string).new
names.push("Alice")                   # Collect: List@(string).push
```

**Collected instantiations:**
- `List@(i32)`
- `List@(i32).new()`
- `List@(i32).push()`
- `List@(string)`
- `List@(string).new()`
- `List@(string).push()`

## The `monomorphize` pass: generic to concrete

**Files:** `semantics/generics/monomorphize/*.py`

### Purpose

Generate concrete types from generic definitions.

### Process

1. For each collected instantiation (e.g., `List@(i32)`)
2. Substitute type parameters (`T` → `i32`)
3. Create specialized struct/function
4. Add to AST as concrete definition

### A late instantiation

A generic BODY names types the collector never saw: `let Box@(T) b` inside `outer@(T)` is
a `Box@(string)` only once `outer@(string)` is substituted. A copy binds its `let` locals,
its `foreach` binders and its `match` payload bindings while it walks its body for nested
generic calls, so a generic called with one is collected like one called with a parameter,
and it interns every type its `let` annotations name, exactly as it interns its
signature's. A statement that binds a name has an arm of its own in that walk; every other
statement goes through the one node walk, so no statement kind is skipped (#1157,
`tests/unit/test_monomorphize_statement_walk_is_total.py`). The `instantiate` pass binds a
`foreach` binder in the same way (`generics/local_bindings.py`, #1155).

### A late function request

The two early walks are an optimisation, not the only source of function instances. A
call that they cannot type -- an argument that is a field or a method result of a
generic instance that does not exist yet, for example -- is not collected. The `typecheck`
pass then types the call and asks the analyzer for the instance through
`tables.request_function_instance`, as it asks for an extension copy at a call site
(#1155, #1156). The analyzer cuts the copy at once, so the call has its signature, and
the copy's body waits in `Monomorphizer.late_bodies`, because the per-unit loop is
walking the ASTs. After the loop, `_check_array_extensions` puts each waiting body into
its home unit and checks it with the `scope`, `typecheck`, `lift` and `borrow` passes of
that unit (`_check_copies`, the one loop for every copy that is cut after the per-unit
loop), in the same fixpoint as the extension copies. A
function copy that an extension copy's body names waits and is checked in the same way.

A substituted type that is itself an instance -- the `Box<string>` a `Box@(B)` field
becomes under `B := string`, a `Maybe<string>` payload, a `Pair<i32, string>` return --
is published to its table when it is BUILT (`TypeMonomorphizer._publish`). The
collector sees what the program spells; the substitutor is the one place every producer
passes, so publishing there is the worklist, and the analyzer reads the reached
instances back as instantiations for the copies below. An abstract instance, a
method-level `U` still unbound while a generic-target template is cut per receiver, is
not published.

### A call cuts an extension copy

A copy of an extension method is cut where a call reaches it, for all three kinds of
template: an array target (`extend@(T) T[] m()`), a method-generic (`extend@(T) List@(T) m@(U)()`)
and a generic target (`extend@(T) Box@(T) m()`, a static, and a concrete-argument target
`extend Box@(i32) m()`). It is one mechanism. The `typecheck` pass resolves the call, cuts
ONE copy for the instance, the method and the declaring unit, and queues it. After the
per-unit loop, `_check_array_extensions` puts the copy in its home unit and checks it
(`_check_copies`), in the same fixpoint as the function copies above. `foreach` cuts the
`next()` of its iterable in the same way.

So a method that no call reaches has no copy: it is not checked as a copy and it is not
emitted. The `instantiate` pass does not walk the signatures of generic-target extensions,
and the `monomorphize` stage does not cut them. One lookup answers "which template gives
this instance the method M": `target_templates_of`, `target_methods_of` and
`templates_by_instance`, `semantics/generics/extensions.py`. CE2097, CE4007, the CE2106
note and the `share()` help of CE2411 ask it. The call rung is
`instantiate_target_extension`, `passes/types/calls/methods.py`, and it goes through
`_choose_visible` (C3, C4, C5).

An own template wins, also when its target bound fails for the instance: the call is
CE4006 (the rule of `T[]`). A queued copy whose body names an instance that E3 refuses is
dropped, so the program gets [CE2084](../error-catalog.md#ce2084) alone and no
[CE0149](../error-catalog.md#ce0149). The "required by" note of that CE2084 points at the
call that cut the copy.

Two things stay per instance. A perk-implementation copy on a generic target is cut for
each instance, because code that the compiler makes calls it. The E3 judge
(`judge_error_arguments`) runs for each instance and makes no copy.

A late instance gets its perk-implementation copies in
`_cut_templates_for_late_instantiations`, a fixpoint after the function round. Each round
sends the types that its new copies name -- the return, the channel, the parameters and the
`let` annotations -- through `collect_type_instantiations` and monomorphizes them, before
`resolve` and `derive`, and it runs the E3 judge for the new instances (#1146).

### One source, one report

The `typecheck` pass checks each template one time, where it is written (see "The template
check" under that pass). A fault of the template is reported there, and the compiler adds
the template to `SymbolTables.refused_templates`. Every copy of a refused template is
MUTED: `Reporter.enter_body(func)` sets `muted` when the body's `template_id` is in the
set, and `_record` drops each diagnostic of a muted body. A function copy, an extension
copy, a perk-implementation copy and a lifted lambda carry the `template_id`, and the
`typecheck`, `lift` and `borrow` passes all enter a body through `enter_body`, so one
mechanism covers them all. A copy's message names a concrete type (`expected i32, got
string`), so the identity collapse below cannot see that it repeats the template's fault.

Every instance carries the TEMPLATE's spans, and each copy of a CLEAN template is walked
by the per-unit passes as an ordinary function, for the facts that are only visible there:
the code of a consume, the drop set, the derived methods, the layout. The reporter keeps
from such a copy only the per-instance remainder (`docs/design/checked-generics.md` section
8.2): `enter_body` sees the template in `SymbolTables.checked_templates` and marks the body
`instance_only`, and `_record` keeps an error of E3 ([CE2084](../error-catalog.md#ce2084)), of a
lambda parameter that owns ([CE2094](../error-catalog.md#ce2094)), of a call that gives an
iterator to a `peek T` return ([CE2447](../error-catalog.md#ce2447)), and of a call that
destroys a value when only the copy knows its target ([CE2406](../error-catalog.md#ce2406),
[CE2450](../error-catalog.md#ce2450)), turns every other error into the internal
[CE0149](../error-catalog.md#ce0149), and drops a warning that repeats a warning of the template
at the same code and span. What must not follow is the COUNT. A fault in the shared body is
reported once, at one caret, and not once per instantiation.

The copy is stamped `instance_of` with the template's name. `Reporter.enter_body(func)`
reads it -- the one seam every per-unit pass calls to say whose body it is about to read,
and the same seam that answers whose FILE the spans belong to -- and sets
`collapse_repeats`, so a diagnostic whose `diagnostic_identity` has already been recorded
is dropped. The identity is the kind, the code, the MESSAGE, the file and the span, so a
finding that genuinely differs by type argument keeps its own message and is still told.
E3 of an opaque `E` is such a finding (ruling R8): `fail@(E)(nom E e) i32 | E` called with
an `i32` and with a plain enum `Color` answers two [CE2084](../error-catalog.md#ce2084)s, one at each call, each with
its own message and a note at the template. A fault that does not depend on the type
argument (`v + 1` on a `T`) is the template's: it is reported one time, at the template
([CE2518](../error-catalog.md#ce2518)), and the copies are muted.

It is not a general de-duplicator. A repeat anywhere else is a bug to be fixed where it is
made, and stays visible.

A lambda in a generic body is cut once for each instance, with the symbol of the instance
as its prefix. The `borrow` pass checks a template on its check copy
(see "The template check"), and its per-unit walk skips a written template that the
`typecheck` pass checked (`BorrowChecker.run(..., skip=)` reads `checked_template_ids`). A
written template that the driver did not check (a template of a consumed library unit) is
walked as written, as before.

### The substitution walk is total

`TypeSubstitutor.substitute_expr` and `substitute_statement` replace a type parameter
wherever an instantiated body names one. Both walks are TOTAL over their node union, and
the fall-through is a hard [CE0135](../error-catalog.md#ce0135). A copy is not an acceptable answer: a node with no arm
keeps the type parameter, and the compiler's own bookkeeping name -- `T`, `U` -- reaches
the user.

The walk substitutes every type the SOURCE writes: a cast target, the type arguments of a
call, a lambda's parameters, return and `| E` channel, a `let` annotation and a `foreach`
item annotation. An analysis STAMP is not substituted, because the typecheck pass writes
it after this pass and writes it on the copy. `INERT_EXPRS` names the leaves: a node with
no sub-expression and no type of its own, which a shallow copy answers completely.

`tests/unit/test_substitution_dispatch_is_total.py` is the CI gate, in the shape
`test_borrow_dispatch_is_total.py` gives the borrow pass.

### A refused instantiation

An instantiation that violates a perk constraint is [CE4006](../error-catalog.md#ce4006) ONCE, at the first site that
named it -- the collector records `(span, file)` per instantiation for this -- with a note
at the constraint, which may stand in another file (a stdlib template's). It is built
nowhere: not cached, not published, so no template copy is ever cut for it, and the
whole-program analysis STOPS after the monomorphize step, as it does after
[CE2095](../error-catalog.md#ce2095). The per-unit passes would only have read the same fault back as a [CE2008](../error-catalog.md#ce2008) from
inside a copy's body. A late function request that a constraint refuses is [CE4006](../error-catalog.md#ce4006) at the
call that asked for it, and the analysis goes on; no [CE2061](../error-catalog.md#ce2061) is added to it.

The generic-target extension and perk-implementation copies are first cut from the
collector's set, before the functions are monomorphized. Every instantiation interned after
that -- the tables are the authority on what exists -- gets its copies afterwards, and a
copy's body can instantiate more functions, so this runs to a fixpoint. A perk
constraint on such a type reads the templates as well as the registered copies, so its
answer does not depend on the order the copies were cut in.

### Example

**Generic definitions:**
```sushi
struct Pair@(T, U):
    T first
    U second

extend@(T: Clone, U: Clone) Pair@(T, U) swapped() Pair@(U, T):
    return Pair(self.second.clone(), self.first.clone())

fn first_of@(T: Clone, U)(Pair@(T, U) p) T:
    return p.first.clone()

fn main() i32:
    let Pair@(i32, string) p = Pair(42, "Mostly Harmless")
    let Pair@(string, i32) q = p.swapped()
    println("{q.first} {q.second} {first_of(p)}")
    return 0
```

**What the program asks for:** the struct instances `Pair@(i32, string)` and
`Pair@(string, i32)`, the extension copy `swapped` for each of them (the body of one
copy names the other), and the function instance `first_of@(i32, string)`.

### Names of the instances

A TYPE instance is interned under its name with angle brackets, for example
`Pair<i32, string>`. That name is internal: `display_type()`
(`semantics/generics/type_display.py`) gives the `@(...)` spelling back for a diagnostic.
The LLVM struct of the instance carries the same name.

A FUNCTION instance gets a mangled symbol (`semantics/generics/name_mangling.py`):

| Instance | Symbol |
|---|---|
| `first_of@(i32, string)` in unit `main` | `main$first_of__i32_string` (`mangle_function_name`, with the unit prefix) |
| `swapped` on `Pair@(i32, string)`, declared in unit `main` | `main$Pair__i32_string_swapped` (`extension_symbol`, with the declaring unit) |

An extension method with its own type parameters adds `__` and those type arguments to
the extension symbol. A pack instance adds `.pack` and the pack arity, for example
`.pack2`.

## The `resolve` pass: field and variant type resolution

**File:** `semantics/passes/resolve.py`

### Purpose

Every named type a declaration mentions becomes the one interned type object for that
name. The pass runs AFTER `monomorphize`, so every struct and enum a generic produced is
already in the tables.

### What it resolves

1. **Struct fields** — `resolve_struct_field_types()` walks every entry of the struct
   table and replaces each `UnknownType("Point")` field with the `StructType` (or
   `EnumType`) the tables hold under that name.
2. **Enum variants** — `resolve_enum_variant_types()` does the same for every variant's
   associated types.
3. **Constants** — `resolve_constant_types()` resolves each constant's declared type on
   its record.
4. **Spelled Result returns** — `resolve_function_returns()` interns each
   `fn f() Result@(T, E)` return through `intern_wrapper_enum` and stamps the enum on
   `FuncDef.resolved_result`. `ret` keeps the type as written, because the
   typecheck pass rules on a qualified name in it. The backend reads the stamp through
   `channel_result_of` (`backend/generics/result_builder.py`), its one reader of a function's
   Result.

```sushi
struct Point:
    i32 x
    i32 y

struct Rectangle:
    Point top_left      # collected as UnknownType("Point")
    Point bottom_right  # resolved here to the interned StructType
```

### Why it matters

Type identity is NOMINAL (`docs/design/type-identity.md`): a `StructType` compares and
hashes on its name alone. Two spellings of one name therefore hash alike and compare
unequal, which poisons the enum table ([CE0126](../error-catalog.md#ce0126)). This pass is what makes the table entry
the single authority, so every later pass reads a resolved type and never rebuilds one.

## The `finite-types` pass: reject a by-value containment cycle

**File:** `semantics/passes/finite_types.py`

A type that contains itself by value has no finite size, and is rejected with [`CE2095`](../error-catalog.md#ce2095). The
escape is indirection: `Own@(T)`, or a dynamic array.

```sushi
struct Node:
    i32 value
    Node next          # CE2095: infinite size

struct Chain:
    i32 value
    Own@(Chain) next   # legal: a pointer has a size
```

Placement is load-bearing on both sides. It runs AFTER `resolve`, because it needs the
resolved field types, and BEFORE `derive`, because a derived hash walks a type by value.
It is also the one pass that STOPS the analysis on failure: every later pass assumes a
finitely-sized type.

The pass owns EVERY inline cycle: a struct field, a fixed-size array element and an
enum payload are all stored inline. A pure enum cycle reads the same [`CE2095`](../error-catalog.md#ce2095) as the struct
twin -- once per cycle, at the first member's declaration, with the chain:

<!-- docs-sweep: error CE2095 -->
```sushi
enum A:
    X(B)               # CE2095: A refers to B refers to A

enum B:
    Y(A)
```

The walk visits every struct before any enum, so a mixed cycle is reported at its struct
whatever the declaration order. The
`derive` pass has no sort: the table it writes holds a lazy emitter per type, and no
reader depends on an order.

A late-interned instance -- a `Tree@(bool)` a call site solves from an argument and no
annotation spells -- is created after this pass ran, so the late interner
(`SemanticAnalyzer._intern_generic_type_refs`) runs the check again from the NEW names
alone. A cycle among older declarations stopped the analysis the first time, so the walk
from the new roots finds every new cycle and repeats none.

## The `derive` pass: hash and clone auto-derivation

**File:** `semantics/passes/derive.py`

### Purpose

Derive `.hash() -> u64` and `.clone()` for each type that can have them. The rules for
`hash()` are below.

**The pass does not register `Eq`, `Ord` or `Display`.** The compiler derives those three
predefined perks too, but it answers them at the call, not from a table this pass fills.
`semantics/generics/contracts.py` holds the walk. `contract_of` applies the HELD rule (what
a field or a payload may be), and `operand_contract` applies the TOP-LEVEL rule (what an
operator, a constraint or a hole may take). The typecheck pass asks them for `==`, `<`, an
interpolation hole, `print`, `println`, the methods `eq`, `compare` and `to_str`, the
constraints `@(T: Eq)`, `@(T: Ord)` and `@(T: Display)`, and the HashMap key rule. It
records the answer in `TypeckResults` (the type of each operand node, and a display-type row
for each interpolation part and each `print` argument), and SLIR lowering writes it into
SLIR, so the backend never derives it again. `contract_walk.py` holds the walk mechanics
that `hashing.py` shares. An `extend T with Eq` implementation is read
first and wins. See [Derived contracts](../design/derived-contracts.md).

### Algorithm

**Primitives:**
- Integers and booleans: extended to 64 bits, XOR with the seed, then a 128-bit multiply whose halves are folded together (`__sushi_word_hash`)
- Floats: normalized to u64, then as an integer
- Strings: a wyhash-shaped hash that starts from the seed (8 bytes for each load); a `char` hashes as its one-character string

The seed is one random number for each process (`backend/types/hash_seed.py`): the first hash
makes it from `SUSHI_HASH_SEED`, or from `getentropy()`. A composite hash has no seed of its
own: it combines the seeded hashes of its parts.

**Structs:**
```python
hash = FNV_OFFSET_BASIS
for field in fields:
    hash ^= field.hash()
    hash *= FNV_PRIME
return hash
```

**Enums:**
```python
hash = discriminant.hash()
hash ^= variant_data.hash()
return hash
```

**Arrays:**
```python
hash = FNV_OFFSET_BASIS
for element in elements:
    hash ^= element.hash()
    hash *= FNV_PRIME
return hash
```

### Where a derived method lives

The pass writes each method into `SymbolTables.derived_methods`, which belongs to ONE
compilation. It has to: the method closes over the type it was derived for, type
identity is nominal, and two programs compiled in one process that each declare a `Point`
name one key -- so a module-level table would hand the second program the first one's emitter,
closed over the first one's fields, and the first one's answer to "can this be hashed".
Any host that compiles twice in a process reaches that, the pytest layer and a future
language server included.

The table is stored on `EnumTable.derived` and read by name everywhere else
(`SymbolTables.derived_methods`, `TypeValidator.derived_methods`,
`LLVMCodegen.derived_methods`). The enum table is the carrier because the `Result` and
`Maybe` interning seams derive a hash the moment they intern an enum and hold only that
table; every other reader already holds a validator or a codegen.

A lookup that finds nothing falls through to `builtin_registry`, the process-wide table
of what the compiler defines for EVERY program -- `hash`, `to_str`, `to_bits`, `clone`
and the bit methods (`reverse_bits`, `leading_zeros`, `trailing_zeros`) on the
primitives, registered once at import time from `backend/types/primitives/`. Those emitters close over a `BuiltinType` and nothing a
program can change, so one table serves the process.

### Which types get a hash

`hashability_of` (`semantics/generics/hashing.py`) is the one reader. A struct field, an
enum payload and an array element all ask it, and its dispatch is total over the type
kinds: `UNHASHABLE_KINDS` names every kind a derived hash cannot read, `WALKED_KINDS`
names the kinds that answer through what they hold, and `HASHABLE_KINDS` names the
primitives. `tests/unit/test_hashability_dispatch_is_total.py` is the gate.

`LET_THROUGH_KINDS` is the fourth set, and it is EMPTY. A kind belongs in
`UNHASHABLE_KINDS` or in a walk, never in a hole: a kind that no set names would fall out
of the walk and read as hashable, and the backend could then not emit the hash.

A container answers from what it HOLDS, never from its backing fields.
`CONTAINER_HASH_KINDS` names the containers that hash and the backend emitter kind of
each (`container_hash_kind`): a `List@(T)` hashes its elements and then its length, and an
`Own@(T)` hashes its payload, so two allocations of one value hash alike. A
`HashMap@(K, V)` has NO derived hash, because the order of its slots is not the order of
its entries.

A `Hashable` implementation is the override. `hash_override_of` reads the
perk-implementation tables, and an override wins at every held position: a struct field,
an enum payload, an array element, a `List` or `Own` element and a map key. The backend
reads the same order in `emit_value_hash` (`backend/types/value_hash.py`): the override,
then the derived method, then the primitive built-ins.

A type that derives no `hash()` has no such method, so a `.hash()` call on it is [CE2008](../error-catalog.md#ce2008)
at the call site, with the line and the caret.

`.clone()` is refused on a type that declares a resource or holds one ([CE2431](../error-catalog.md#ce2431)); the
escape is `.share()`.

## The `shadowing` pass: an extension may not shadow a built-in

**File:** `semantics/semantic_analyzer.py` (`_check_extension_shadows_builtin`)

All three resolution layers pick a built-in method before an extension method, so an
extension whose name collides with one could never be called. That is [`CE2097`](../error-catalog.md#ce2097) rather than
silent dead code.

Placement is load-bearing at BOTH ends: after `derive`, which registers the struct and enum
`hash`/`clone`, and after the generic-extension table merge, which is where a monomorphized
`extend Box@(i32) hash()` enters the extension table.

The pass first files each concrete `Iterator@(...)` extension under its settled key
(`_file_iterator_extensions`): the item interned and resolved, and its item mode in its one
form, so `extend Iterator@(peek i32)` is keyed on `Iterator@(i32)` (`docs/design/iteration.md`,
ruling 13). The collect pass reads the target and keeps the declaration until then, because a
tuple or a generic instance in the item exists only after `monomorphize`. A method-generic
extension on a concrete target is judged on that target, with no call.

A perk implementation is unaffected by construction — an `ExtendWithDef` never enters the
extension table. It is the sanctioned way to replace a built-in. See
`docs/design/method-resolution.md`.

A public method that a Sushi-source stdlib module declares on a built-in type is visible
in every unit (R1 of `docs/design/extension-visibility.md`), so an extension of its name
is [`CE2097`](../error-catalog.md#ce2097) too, with a note at the stdlib declaration.

The same pass then gives [`CW3007`](../error-catalog.md#cw3007) where a unit's own extension
hides a public extension that the unit imports (C3, `hides_import` in
`semantics/visibility.py`). The own extension wins in its unit. Which extension a call
can reach is the question of the `typecheck` pass: `extension_reach` answers it for the
unit of the call, a private extension of another unit is
[`CE3005`](../error-catalog.md#ce3005), a public extension of a unit that the caller does
not import is [`CE3022`](../error-catalog.md#ce3022), and two imported public ones are
[`CE3023`](../error-catalog.md#ce3023).

## The `effects` pass: the `var` changes

**Files:** `semantics/passes/var_changes.py`,
`semantics/passes/var_change_facts.py`

Which unit `var`s a call can change, transitively. Computed ONCE over EVERY unit, because
`borrow` runs per unit: a per-unit summary would make a cross-unit callee invisible. The other
whole-program summary, which places a call destroys, is no part of this pass: it is made on
SLIR (`semantics/slir/borrowck/summary.py`, [the IR design](../design/ir.md), 8.13).

### The `var`s that a call can change

The summary is an OVER-approximation, because a missed change is a read of freed memory (#1608).
The rule and the answer for each kind of callee are in
[unit storage](../design/unit-storage.md).

- **The facts of one body** (`var_change_facts.py`). The structural walk of the AST
  (`ast_walk.children`) enters each node. The table `READERS` has a row for each node that
  adds something, and `PASSED_THROUGH` names the others (gate:
  `tests/unit/test_var_change_walk_is_total.py`). A body gives its own changes
  (`VarChange`: the symbol, the steps to the part, and whether the storage can move; a part
  that owns nothing has each step, also an element, and moves no storage) and its call
  targets (`FunctionCall`, `MethodCall`, `ValueCall`). A type makes the set SMALLER, so the
  walk answers a type only when the source states it (`type_of`): a declared type of a
  parameter, a `let`, a field, a constant or a return. A number, a binder, a bare lambda
  parameter, a local with the name of a function and a generic answer state none. An unknown
  receiver gives a `MethodCall` with no base, which is every method of the name.
- **The initializers.** The compiler folds the initializer of a constant or a `var`, so it
  runs no body. The walk reads it for the functions whose value it takes.
  The body of a lambda is a body of its own.
- **The fixed point** (`VarChangeSummary.settle`). Each change goes back along the calls. The
  bodies are the WRITTEN declarations, templates included, so a copy that is cut after this
  pass has the answer of its template. A template does not name its type arguments, so the
  caller adds the `Drop` bodies of the types that it hands over. A program with no `var`
  walks no body.
- **The reader** (`passes/borrow/var_calls.py`). It names the bodies that a call, an operator,
  an interpolation, a conversion, a walk and a drop run, from the answers of `typecheck`. It
  writes the changes of each node as its `var` rows (`OwnershipResults.var_changes_of`); the
  check of a view on SLIR reads them, and reports one fault for each call.
- **The order.** An answer is a sorted tuple, so the hash seed changes nothing.

## Reuse of a bundled stdlib unit or a source library unit: the skip, the replay, the fall-back

**File:** `semantics/unit_reuse.py` (the one predicate, `UnitReuse.is_reused`); the analyzer
reads it in `_check_units` and `_check_array_extensions`, and the pipeline reads it in
`_compile_incremental`.

The body passes of a bundled stdlib unit (`scope`, lowering, `typecheck`, `lift`,
`borrow`, the SLIR stage) make an object that does not depend on the program, unless the
unit holds a template copy. So the object goes to the per-user cache
(`~/.sushi/cache/compiler/stdlib/<global_key>/`), and the next build skips those passes for
the unit. The unit still gives its interface: it is parsed, and every pass up to `effects`
reads it. So the `externs` pass still reads its `link` clauses.

A unit of a source library (`lib/<name>/<unit>`) is reused in the same way. Its object and
its record are in the project cache, in `__sushi_cache__/reuse/<global_key>/`
(`CacheManager.library_reuse_path`), not in the per-user cache. The warnings of the body
passes are not a problem for such a unit: the consumer drops each warning in code that it
did not write (`Reporter._record`), and an error stops the build, so a cached object has no
diagnostic to show.

- **Where the build allows it.** The pipeline makes the `UnitReuse` before the analysis,
  for an incremental build only. A build with `--dump-shir` or `--dump-slir`, a build that
  is not incremental (`--lib`, `--no-incremental`, `--dump-ll`, a program of one unit) gives
  none, and every unit runs. A per-user cache that is not the user's alone stops the reuse
  of the stdlib units only.
- **The decision**, after `effects` and before the per-unit loop (`UnitReuse.decide`). A
  candidate is a bundled stdlib unit or a source library unit that holds no template copy
  after `monomorphize`,
  whose unit-level constants have no type that `typecheck` must intern (a generic wrapper
  type), and none of whose perk implementations meets an extension method of the name of
  one of its methods (that is CE4007, which the `typecheck` pass of the unit reports). Its
  BASE key is `compute_unit_fingerprint` (`compiler/fingerprint.py`) with the copies and the
  `Drop` set of this point: for a unit with no copy it is the full key. The label in the key
  is `object_label`: `<sys/process>` for a bundled module, `lib/<name>/<unit>.sushi` for a source
  library unit (`label_library_file` registers the materialized file), so the key does not
  depend on the working directory. The key of a source library unit also holds the digest
  of its `.slib` (`Unit.library_digest`), so a new version or another manifest gives a new
  key. A candidate is REUSED when its cache holds its object and its record for that key;
  else its body passes run and fill a record.
- **The record** (`BodyRecord`, beside the object as `<unit>.<key>.json`). The `typecheck`
  pass writes each generic function instance that a call in the body names, whether it
  was cut early or late (`declared_or_late_instance`). A question that only a template copy
  can answer gives no record, so the unit is never reused: a call that an extension
  template can answer (`resolve_extension_method`, `_queue_extension_instantiation`), and a
  lookup of the perk-implementation table that a perk template can answer (`on_question`).
  A lookup of a default method that a held implementation omits goes into the record as
  (type, method) (`BodyRecord.defaults`): the copy of a default is cut on its question
  (#1516), and it is not a part of the interface of the unit of the perk, so the key of the
  unit that asks does not change when the copy is cut.
  It names each other unit that the object refers to (`method_units`), so a build that
  reuses the unit keeps each method unit that its body calls
  (`drop_unreached_method_units`). The list depends only on the source of the unit and
  on the compiler, and both are in the key.
- **The summaries in the record** (`summaries`). A check of a body reads two whole-program
  summaries, and a body outside the unit can change what it reads with no change of the key.
  `unit_reuse.SUMMARIES` is the ONE list of them, and each is a `ProgramSummary`: `record_of`
  gives the entry of a unit in its record, and `changed_for` tells whether this program gives
  another answer. A record with no entry for a summary of the list is not read, and the build
  stops with an internal error when it did not compare one of them (`UnitReuse.settle`). To add
  a summary, add its name to the list and compare it where it is complete.
  - `var_changes`: the digest of what the borrow pass of the unit read of the `var`s that a call
    can change (`VarChangeSummary`). It is empty for a unit that names no `var`. This
    summary is complete before the per-unit loop, so `decide` compares it, and a unit with
    another digest runs its body passes in the loop.
  - `destroys`: the part of the unit in the destroy summary (`DestroySummary`): what its
    functions destroy, with the name and the place of each for a note, the function values that
    it takes, and each question that its bodies asked about a target outside the unit, with the
    answer. This summary is complete after the other units are lowered, so `_lower_to_slir`
    compares it (`UnitReuse.changed`). A unit with another answer falls back: its body passes
    run, its bodies are lowered, and the summary is made again.
- **The replay.** In the place of the body passes of a reused unit, the analyzer asks
  again for each instance of the record (`_replay`, through `_request_function_instance`),
  and for each default question of the record (`get_method`, which cuts the copy on a miss).
  So the home unit of an instance gets the same copy as in a full build: the body of
  `io/fs` gives `io/contracts` the copy `read_all__File`. A type of the record that is not in
  the tables of the build cancels the reuse, and the body passes run.
- **The fall-back.** In each round of the copy fixpoint, before a copy goes into its home
  unit and before `_check_copies`, a reused home unit runs its body passes (`_fall_back`):
  an extension copy, a perk copy, a dropped implementation that a late cut reached, and a
  late function copy. When the fixpoint has nothing more, a reused unit whose key is not
  its base key any more (for example the `Drop` set grew) runs its body passes, and the
  fixpoint goes on. A unit that fell back fills a new record, as a unit that is not reused
  does. When its final key is its base key (an answer of a summary changed), the new record
  takes the place of the old one, and the next build reuses the unit (#1665). Else its object
  goes to the project cache.
- **The pipeline** takes the object of a reused unit from its cache and builds no module
  for it. A unit whose final key is its base key keeps its object in that cache, and the
  pipeline writes its record when the record is complete. Every other object is in the
  project cache. The build prints
  `Front end: N stdlib units reused, L library units reused, M checked again` when one of
  the three counts is not zero.

## The `scope` pass: scope and variable analysis

**File:** `semantics/passes/scope.py`

### Purpose

Track declarations and block scopes, and find the kind of each bare name. Moves, borrows
and destroyed values are the work of the `borrow` pass.

### Responsibilities

1. **Declarations**: register each `let`, parameter and pattern binding in its scope
2. **Scopes**: track block-level scopes
3. **Names**: report a name that reaches nothing ([CE1001](../error-catalog.md#ce1001))
4. **What KIND of name is this**: the bare-name ladder, from `semantics/name_ladder.py`

### The bare-name ladder

`docs/design/unit-namespaces.md` section 8 gives an unqualified name one ordered ladder
over the KINDS it can reach: a local, a constant, a registry constant, a function, a
namespace, a type, nothing. This pass walks it, and the ORDER lives in
`semantics/name_ladder.py`. The pass answers one question per rung with its own lookups
(`ScopeAnalyzer.is_local` … `is_type`), `classify` walks them, the later stages read the
answer, and `tests/unit/test_bare_name_ladder_is_one.py` is the gate.

This pass owns the two rungs that are not values: a type name in a value position or
under a borrow is [`CE2105`](../error-catalog.md#ce2105), and a name that reaches nothing is [`CE1001`](../error-catalog.md#ce1001).

### Scope Tracking

<!-- docs-sweep: error CE1001 -->
```sushi
fn example() i32:
    let i32 x = 1          # scope 0 (the function)

    if (true):
        let i32 y = 2      # scope 1 (the if block)
        x := y + 3         # OK: x is in an outer scope

    println(y)             # CE1001: use of undeclared identifier 'y'
    return x

fn main() i32:
    return example()
```

## The `typecheck` pass: type validation

**Files:** `semantics/passes/types/*.py`

### Purpose

Ensure all expressions and statements are type-correct.

### Expected types

The pass walks each SHIR body once. A written type becomes a resolved type
(`types/resolution.py`), and each arm checks its node against the type of its position:
the expected type goes down into the value through the arm itself, and no pass stamps the
AST (`types/compatibility.py`, `types/expressions.py`, `types/result_validation.py`).

### Modules

All paths are under `semantics/passes/`.

| Module | What it holds |
|---|---|
| `types/__init__.py` | `TypeValidator`, the entry of the pass: the declaration half, and `check_body`, the walk of a SHIR body |
| `types/visit/` | `__init__.py`: `ARMS`, the one table of the body walk, keyed on the SHIR class, with `check` and `check_expr`; `statements.py`: the walk of a block and the statement arms (`let`, rebind, expression statement, `return`, `if`, `while`, `break`, `continue`); `expressions.py`: the expression arms of the leaves (literals, locals, constants); `operators.py`: the arms of `Unary` and `Binary` and the check of a condition; `calls.py`: the arms of a `Call` (a free function and `print`/`println`), an `Interp` and a `Borrow`; `results.py`: the arm of an `EnumInit` (a `Result` variant at the `Result` type of its position, a variant of an enum that is not generic); `lambdas.py`: the arm of a lambda; `helpers.py`: the function type of a signature and the fn-typed-field call |
| `types/fold.py` | `Folder`: the readable fold of a SHIR sub-expression at the type of its position, over the integer operator kernel ([the IR design](../design/ir.md), 7.4) |
| `types/arguments.py` | `check_arguments`: the one argument check over the SHIR arguments of a call (the count, then each argument: its type, its `nom` marker against the declared mode, and its convention) |
| `types/method_registry.py` | `METHOD_TYPE_REGISTRY`: which built-in method family a call belongs to |
| `types/calls/` | call helpers: `dotcall.py` (`resolve_dotted`, what `X.Y(args)` names), `statics.py`, `namespaced.py` (the refusal of a name that a namespace does not hold), `methods.py` (the resolution of a user-written method), `user_defined.py`, `generics.py`, `structs.py`, `enums.py` |
| `types/expressions.py` | `check_try`, the arm of `??` (the channel, the operand, the two error types, the facts of the `??`), and the rules of the operands of an operator, on SHIR nodes: the three closed operand rules `reject_non_bool_condition`, `reject_non_numeric_arithmetic` and `reject_uncomparable_operands`, the mixed widths, the integer operands of a bitwise operator, the divisor and the shift count that the fold reads, and the overflow of an operation (`reject_overflow`) |
| `types/statements.py` | the AST statement helpers that a later construct group moves to SHIR: a destructure, a reference `let`, a rebind of a field, an element or a unit variable, `foreach`; and `reject_unspelled_result`, [CE2030](../error-catalog.md#ce2030) |
| `types/result_validation.py` | the `Result` constructor that a `return` of a body with a channel spells: `spells_a_result`, and the payload against the channel ([CE2031](../error-catalog.md#ce2031), [CE2039](../error-catalog.md#ce2039)) |
| `types/control_flow.py`, `types/signatures.py` | the path faults of a SHIR body ([CE0107](../error-catalog.md#ce0107), [CE0140](../error-catalog.md#ce0140)) over the one path predicate `semantics/shir/paths.py`, which the borrow pass reads too, and the declaration signatures |
| `types/matching.py` | patterns: each arm checked against the scrutinee, the rows for the checker, [CE2040](../error-catalog.md#ce2040) / [CE2074](../error-catalog.md#ce2074) / [CE2118](../error-catalog.md#ce2118) |
| `types/exhaustiveness.py` | the one exhaustiveness checker for every match: usefulness over a pattern matrix (missing patterns, dead arms) |
| `types/arrays.py` | the built-in array methods, `reject_non_index` for an index position, and `reject_other_bound` for a range bound |
| `types/constants.py` | constant definitions |
| `types/public_signatures.py` | the fence over every public signature ([CE3009](../error-catalog.md#ce3009), [CE3010](../error-catalog.md#ce3010), the `ptr` fence) |
| `types/visibility.py` | the pass's view of the visibility seam |
| `types/qualified.py` | a type name behind an alias (`geo.Vec`) |
| `types/externals.py` | the FFI checks (the `externs` and `ffi-clash` passes also run from here) |
| `types/perks.py`, `types/inference.py`, `types/utils.py` | perk checks, inference helpers, shared helpers |

The type predicates (`is_numeric_type`, `is_integer_type`, `is_float_type` and the others)
are in `semantics/type_predicates.py`.

**FFI call-site resolution.** The `typecheck` pass types the call of an extern behind the
alias of its block in `passes/types/visit/extern_calls.py`. It asks the namespace table
for the name behind the dot, and the SHIR `Extern` callee carries
the link name of the C function. The call yields the raw C type, with no Result around it,
so `??` on a foreign value is [`CE2507`](../error-catalog.md#ce2507).

### Error types, `??` and conversions

**E3.** The `E` of every `Result@(T, E)` is an error type (`is_error_type`,
`semantics/type_predicates.py`). `semantics/error_types.py` is the seam, and
`reject_non_error_type` is the one emitter of [`CE2084`](../error-catalog.md#ce2084). Three callers reach it: the
written-type walk (`validate_type_name` → `reject_non_error_channels`,
`passes/types/utils.py`), the spelled `| E` of a signature (`validate_error_channel`,
`passes/types/signatures.py`), and each generic instance whose template writes a type
parameter in an `E` position (the monomorphizer, and the arm of a method-generic call,
`visit/method_templates.py`, for a method-level type parameter), with a note at the
template. A type with no span
came from inference and is not judged.

**What `??` takes.** `check_try` (`passes/types/expressions.py`) asks for the
enclosing channel first ([`CE0131`](../error-catalog.md#ce0131) in a bare lambda, [`CE2508`](../error-catalog.md#ce2508) outside every body; a bare
written body was refused by the `collect` pass), and then for the operand:
`_unwrapped_arms` accepts a `Result` instance by type identity (`is_instance_of`) and
nothing else, so a `Maybe` and a user enum with `Ok`/`Err` variants are [`CE2507`](../error-catalog.md#ce2507).

**Conversions.** `_error_arms_agree` compares the operand's error type with the
channel's. The same type propagates unchanged; otherwise `find_conversion`
(`semantics/conversions.py`, the one reader of the table, gate
`tests/unit/test_conversion_lookup_is_one.py`) answers the declared conversion, or the
`??` is [`CE2511`](../error-catalog.md#ce2511) with a help that names the declaration. The answer is the conversion
row of the `Try` in `TypeckResults`, beside its facts (the tag of `Ok`, the two payload
types, the `Result` of the channel); a `??` across two error types that a conversion joins
has the row of that conversion. The backend calls the
conversion before the scope cleanup of the propagation path. `check_cast` asks the same question for
`e as T`: a numeric cast and an identity cast have the conversion row `NoConversion`, a cast
that a conversion joins has the row of that conversion, and any other pair is
[`CE2014`](../error-catalog.md#ce2014). In the check of a template, an
opaque `E` has no conversion: `??` propagates the same `E` and no other ([`CE2511`](../error-catalog.md#ce2511) with a
note at `E`, ruling R8). Each instance asks again on its own copy of the node, where E3
also stays.

**`or_err` and `map_err`.** Both are built-in methods with a method-level type parameter
(`docs/design/error-conversion.md` section 8.3). A family's row in
`MAYBE_METHOD_SIGNATURES` / `RESULT_METHOD_SIGNATURES` is a `BuiltinSignature`
(`semantics/generics/builtin_signatures.py`): the inference hook receives the call,
`solve_builtin_signature` solves `E` or `F` from the argument through
`solve_leading_type_args`, E3 judges the solved type at the call, and the parameter modes
and the `nom self` receiver are stamped for the `borrow` pass. A read-through `or_err` (a
borrowed `Maybe` whose payload owns a resource) outside the operand of a `??` is [`CE2522`](../error-catalog.md#ce2522),
from the `borrow` pass.

### The template check

The pass checks each template one time, where it is written (#1070,
`docs/design/checked-generics.md`): a generic function, a generic-target or array
extension, an extension with a method-level type parameter, and a perk implementation on a
generic or array target. The driver is `passes/types/templates.py`, with three entry
points: `check_function_template`, `check_extension_template` and `check_perk_template`.
`TypeValidator.run()` calls them where it skipped a template before, for a unit that
`_checks_templates` (`semantic_analyzer.py`) admits: a unit of the program (a library's own
units at its `--lib` build included) and a bundled stdlib unit. A consumed library unit is
not checked again.

Each check:

1. builds the opaque form of each type parameter (`opaque_type_params`, the one builder):
   a `TypeParameter` with an owner and its constraints. For an extension or a perk
   implementation, the receiver parameters get their implied and added bounds first
   (`receiver_bounds`, `generics/extension_targets.py`);
2. opens an overlay of the tables (`semantics/template_scope.py`): a read goes through to
   the program table, a write stays in the overlay, and a scratch monomorphizer builds
   `List@(T)`, `Maybe@(T)` and the other instances over `T` there;
3. cuts the header of the template with the opaque substitution, with no body (the CHECK
   COPY). The body of the check is the SHIR body of the template as written;
4. checks the check copy with a `TemplateValidator`, whose `in_template_check` flag stops
   every writer that cuts or queues a program copy
   (`tests/unit/test_template_check_writes_no_copy.py`);
5. gives the SHIR body of the check copy, when `typecheck` finished it with no error, to
   `lift`;
6. and `lift` gives it to the `borrow` pass (`next_stage`), over the overlay tables: an
   opaque `T` always moves (R5), so a borrowed `T` that is returned, stored or passed on
   is [CE2411](../error-catalog.md#ce2411), at the template;
7. adds the template to `checked_templates`, and to `refused_templates` when the error
   count grew.

Then it discards the check copy and the overlay. The statement rules ([CE0107](../error-catalog.md#ce0107),
[CE0140](../error-catalog.md#ce0140), [CE2030](../error-catalog.md#ce2030)) run in the check, on the body as
written, and not again on a copy of the template. After the per-unit loop, `_reject_opaque_in_program_tables` is the backstop
([CE0148](../error-catalog.md#ce0148)): no instance over an opaque parameter reached a program table.

### Return paths

A body that answers a value or a Result and can reach its end with no `return` is
[`CE0107`](../error-catalog.md#ce0107). The rule is one for a function, a lambda block body and an extension or perk
method. A `~` body with a channel ends with `return Result.Ok(~)`; nothing adds the
`Ok`. A BARE `~` body (a function, a method or a lambda) answers nothing and may reach its
end. A loop does not end the path, except a `while (true)` (the literal `true`) with no
`break` that leaves it (`semantics/shir/paths.py`). SLIR lowering ends the exit block of
such a loop in `Unreachable`.

A statement after a statement that always ends the path is [`CE0140`](../error-catalog.md#ce0140): one diagnostic for
each block, at the first dead statement, with a note at the statement that ends the path.
For this rule a `break` and a `continue` end the path too, also in the arms of an `if` or a
`match`. For [`CE0107`](../error-catalog.md#ce0107) they do not.

<!-- docs-sweep: error CE0107 -->
```sushi
fn sign(i32 x) i32:        # CE0107: the path with x == 0 has no return
    if (x > 0):
        return 1
    elif (x < 0):
        return -1

fn main() i32:
    return 0
    println("never")       # CE0140: unreachable statement
```

### A field the type does not declare

A name behind a VALUE's dot is a field of that value's type, and one the type does not
declare is [`CE2106`](../error-catalog.md#ce2106), at the read. The four backend [`CE0029`](../error-catalog.md#ce0029) sites are an internal
backstop that no program reaches.

A receiver that carries NO field reads the same rule. An array, a primitive, a
string, a closure and a `ptr` declare nothing, so every name behind their dot is a miss.
`_field_names_of` (`passes/types/expressions.py`) is the one
answer to "which fields does this receiver declare": a struct answers its own list, a
fieldless kind answers the empty list, and everything else answers None.

None means the position is not this rule's. A namespace member, a bare enum variant,
an unresolved name, a generic reference and a receiver the pass could not type all
belong elsewhere, and a false [`CE2106`](../error-catalog.md#ce2106) there would be worse than the [`CE0029`](../error-catalog.md#ce0029) backstop.

An ENUM receiver answers the empty list too, so `pts.get(0).x` over a `Maybe@(Point)` is
[`CE2106`](../error-catalog.md#ce2106). An enum carries variants, and
a variant is reached by a pattern and not by a dot, so the note says that and the help says
how to get at the value: `??`, `.realise(default)` or `match` for a `Result`,
`.realise(default)`, `match` or `.or_err(nom e)??` for a `Maybe` (`is_builtin_wrapper_enum`,
`take_the_value`), `match` for a user enum. A `Maybe@(T)` gets no implicit
unwrap: nothing else in the language has one, it reads against the rule that a condition
is a bool and nothing else, and the `None` arm has no answer.

A METHOD is not a field, and a bound-method value is not supported yet, so `v.probe` with
no parentheses is the same refusal with a note that says so. `_is_a_method` asks the
extension table for what the program declares and `builtin_method_exists` for what the
compiler declares, so `s.len` reads the same note. Otherwise the help quotes
`suggest_member` -- the one reader every position that can miss already uses -- or lists
what the type does declare.

[`CE2102`](../error-catalog.md#ce2102) is the same rule one position over: a name behind a TYPE's dot.

### Type Checking Examples

**Valid:**
```sushi
let i32 x = 42
let i32 y = x + 10  # OK: i32 + i32 → i32
```

**Invalid:**
```sushi
let i32 x = 42
let i32 y = x + "hello"  # CE2509: operator '+' cannot be used with string types
```

**Result Handling:**
```sushi
fn get_value() i32 | StdError:
    return Result.Ok(42)

# CE2505: cannot assign Result@(T, E) to non-Result variable without handling
let i32 x = get_value()

# OK: Use .realise()
let i32 y = get_value().realise(0)
```

## The `lift` pass: lambda lifting

**File:** `semantics/passes/lift.py`

**On SHIR** ([the IR design](../design/ir.md), 7.9 and 9.8), `LiftPass` runs between
`typecheck` and `borrow`, per body. It rewrites no node: the symbol of each lambda and its
environment layout are rows of the `LiftResults` of the body, and SLIR lowering cuts the
function from them. The pass stops at nothing. A body has its table checked (`check_lift`,
[CE0157](../error-catalog.md#ce0157)), and goes on to `borrow`.

`typecheck` and `borrow` walk the body of a lambda where the lambda stands, and SLIR lowering
cuts one function for it. The environment is `_1`, and a capture is a field of it. See
`docs/design/closures.md`.

## The `borrow` pass: borrow checking

**File:** `semantics/passes/borrow/` (`__init__.py` holds `BorrowChecker`, `arms.py` the
table of arms)

### Purpose

Enforce memory safety rules for references, and decide the ownership of each consuming
use.

The pass walks the SHIR body of each declaration that `typecheck` finished with no error,
with its `TypeckResults` ([the IR design](../design/ir.md), 7.9). Each answer is a row of
the `OwnershipResults` of the body: the `Ownership` of each consuming use, which
`classify()` decides one time (`consume.decide`). The
convention of each call argument is the `TypeckResults` row of the call, and the pass does
not derive it again. When the walk of a body ends with no error, `check_ownership` finds
each consuming use with no row ([CE0157](../error-catalog.md#ce0157)). A construct
that the pass does not check is an internal error. The rules below are
the rules of the language, and each group of the move brings the rules of its constructs
to SHIR.

### Rules

1. **A reference-typed `let` is a checked borrow binding**

```sushi
let i32 x = 42
let poke i32 r = x       # a pointer into x's slot, block-scoped
r := r + 1               # x is 43
```

`check_let_reference` (`passes/borrow/references.py`) registers the binding with its full
`ReferenceType` and its loans, and refuses a second
`poke` of the same owner ([CE2403](../error-catalog.md#ce2403)) or a `peek`/`poke` mix ([CE2407](../error-catalog.md#ce2407)). A write through a
`peek` binding is [CE2408](../error-catalog.md#ce2408). A change of the owner before a later
use of the binding is [CE2412](../error-catalog.md#ce2412), from the check of a view on SLIR.

2. **A call borrow ends with the call; a `let`-borrow freezes its owner**

A `peek` or `poke` argument borrows for the call only, so the owner is free again after
the call:

```sushi
fn borrow(peek i32 x) i32:
    return x

fn main() i32:
    let i32 num = 42
    let i32 got = borrow(peek num)
    num := 50              # OK: the borrow ended with the call
    println("{num} {got}")
    return 0
```

A `let` that reads through an owner is a borrow. A change of the owner before a later read
of that borrow is [CE2412](../error-catalog.md#ce2412) (the check of a view on SLIR; a borrow
whose last read is before the change is legal):

<!-- docs-sweep: error CE2412 -->
```sushi
struct Wrapper:
    i32[] items

fn main() i32:
    let Wrapper w = Wrapper(items: from([1, 2, 3]))
    let i32[] view = w.items
    w.items.push(4)        # CE2412: cannot mutate 'w' while 'view' borrows from it
    println(view.len())
    return 0
```

3. **A borrow needs a stable address**

```sushi
fn func(peek i32 x) i32:
    return x

# CE2404: cannot borrow '(5 + 3)': expression has no stable address
# let i32 x = func(peek (5 + 3))

# OK: borrow a variable
let i32 temp = 5 + 3
let i32 x = func(peek temp)
```

4. **Use after a move, use after a destroy**

```sushi
let i32[] arr = from([1, 2, 3])
let i32[] moved = arr
println(arr.len())         # CE2405: cannot borrow moved variable 'arr'
```

```sushi
let i32[] arr = from([1, 2, 3])
arr.destroy()
println(arr.len())         # CE2406: use of destroyed variable 'arr'
```

[CE2406](../error-catalog.md#ce2406) is the one diagnostic for a use after a destroy, of a local
or of a part of one (`w.o.destroy()`); a `destroy` of a place that the check cannot follow is
[CE2450](../error-catalog.md#ce2450)
([ownership conventions](../design/ownership-conventions.md), 8.7). The `borrow` pass does not
give these errors: the check of a move on SLIR (`slir/borrowck/moves.py`,
[the IR design](../design/ir.md), 8.13) reads the flow of the SLIR of the body and gives CE2405,
CE2435 or CE2406, for a value of every type. It runs on the SLIR of a body, so a body with an
error of its own, or a body that the gate stops (`slir/gate.py`), gets no such error until the
other error is fixed; a fault in another body is reported. (The `typecheck` pass gave CE2024 for
an array at the same position until #1137; that code is retired.)

5. **A `let` reading through an owner BORROWS, and consuming or invalidating that borrow is an
   error ([CE2411](../error-catalog.md#ce2411), [CE2412](../error-catalog.md#ce2412))**

A `let` does not always take ownership of what it binds. Its OWNERSHIP is derived from the
*provenance* of its source expression -- one of three: `OWNED` (a bare local, or a `nom`
parameter), `BORROWED` (a plain, `peek` or `poke` parameter, a `match`/`foreach` binding,
or any read through a still-live owner -- a field, an index, a container get-out), or
`FRESH` (a constructor, a call result, `.clone()`, a literal). See
`docs/design/ownership-conventions.md` for the full classification table.

<!-- docs-sweep: error CE2411 -->
```sushi
struct Wrapper:
    i32[] items

fn look(i32[] xs) ~:
    println("{xs.len()}")

fn take(nom i32[] xs) ~:
    println("{xs.len()}")

fn main() i32:
    let Wrapper w = Wrapper(items: from([1, 2, 3]))
    let i32[] borrowed = w.items  # borrowed BORROWS from w; no allocation happens

    look(borrowed)                # OK: a plain parameter is a borrow too
    take(nom borrowed.clone())    # OK: the callee takes an independent copy
    take(nom borrowed)            # CE2411: cannot consume 'borrowed': another owner keeps this value
    return 0
```

The borrow lives to its last read. Mutating, freeing, or rebinding `w` and then reading
`borrowed` is **[CE2412](../error-catalog.md#ce2412)**; handing `borrowed` itself to a `nom`
parameter or another consuming position is **[CE2411](../error-catalog.md#ce2411)**. A value binding and a reference binding (rule 1) are tracked the same way; the
reference binding adds the WRITE path -- a store through it reaches the owner.

6. **A loop body is checked in rounds, and `break` / `continue` end a path**

`check_loop_body` (`passes/borrow/statements.py`) checks the body of a loop in one or
more discovery rounds and one reporting round. The condition of a `while` runs before the body
on every iteration, so it is the first step of each round (#1271): a fact that the condition
changes comes round the back edge as a fact that the body changes does.

- `entry`: the facts before the loop.
- A discovery round reports no error and writes no row of `OwnershipResults`
  (`discovery_rounds`).
- `fixed_point`: `entry` joined with the facts that reach the back edge after a discovery round
  -- the end of the body and every `continue`. Discovery runs again from here while a round takes
  a local out of `owns_no_heap`, or gives a local of a function type a value that can hold an
  environment (#1669). A local goes only one time out of each set, so this ends. The reporting
  round starts from the last `fixed_point`.
- The exit: the facts after the condition of the reporting round (the condition is false) joined
  with every `break` path of that round. This is the state after the loop.

A `break` or a `continue` ends its path for the joins of an `if` inside the body
(`terminates(..., leaves_round=True)`, the one path predicate of SHIR, `semantics/shir/paths.py`).
In a `foreach`, the item of each round is a new value, so no fact about it crosses the back
edge (`FlowFacts.without`). A change of what the walk reads is the check of a view on SLIR,
with a note at the walk. The
facts that go round are `owns_no_heap` and the views of the frame; the moves are not facts of
the pass (rule 7). `owns_no_heap` grants a permission, so a join takes the INTERSECTION: the fact
is true after the join only when it is true on every path. An intersection has no empty identity,
so `FlowFacts.join` reads the list of the paths that reach the join.

7. **The pass gives no error for a use after a move**

The pass writes the `Ownership` of each consuming use (`move`, `adopt`, `reject`). SLIR lowering reads the `move` rows and tracks the state of each
owning local; where two paths that meet at a join give a local two states, it gives the local a
drop flag (`DropPlacement.join`, `slir/drops.py`; [the IR design](../design/ir.md), 8.10). A use
after a move is the check of a move on SLIR (rule 4). Two facts of a move stay in the pass, for
its own rules (`BorrowChecker`): a move in the open statement ends the borrows of the statement
(`moved_in_statement`), and a local that a consuming use took on some path, with no rebind
after it, is `taken` (`BorrowState.taken`, a path fact of `FlowFacts`, joined by union; a path
that returns does not reach the join). A `nom` on a taken whole local gets no CE2446, because
the check of a move gives its one error, and a taken `nom` iterator parameter has no loan over
it (`went_on`).

### Borrow Tracking

`BorrowChecker` (`passes/borrow/__init__.py`) keeps the state of one body:

- `borrow_state: Dict[LocalId, BorrowState]`: one record for each local, keyed by its
  `LocalId` (`passes/borrow/state.py`), because a hidden local has no source name. A
  record holds the source name for a diagnostic, the borrows of the statement, the owners a
  `let`-borrow reads out of (`borrows_from`), and the kind of the local (a `let`-borrow, a
  borrow parameter, main's `args`).
- `active_borrows: Set[LocalId]`: the locals that a call borrows in the current statement.
  It is cleared for each statement.
- `loop_frames`: the `break` and `continue` paths of each loop that the walk is in.
- `moved_in_statement`: the first fact of a move of rule 7. The second, `taken`, is on
  `BorrowState`.

The checker does not raise. Each finding goes through the reporter as a registered code
(`self.err.emit(...)`), so one run reports every fault.

## Pass Interdependencies

```
whole program, once:

  collect → docs → unused → externs → namespaces → ffi-clash
     → entrypoint → instantiate → monomorphize → resolve → finite-types → derive
     → shadowing → effects

then per unit, in one loop:

  scope (AST) → lowering → typecheck → lift → borrow (the three on SHIR; borrow queues each body)

then, after the loop, for each queued body that the gate lets lower (slir/gate.py):

  SLIR lowering → the check of a move and of a view (slir/borrowck/) → the verifier
```

Each turn of that loop reports into a reporter of its own, and `_merge_unit` drains it
into the program reporter through `in_source_order` (`internals/report.py`). The four
passes each walk the unit whole, so what they emit is in PASS order and a reader wants
the FILE: a fault the `borrow` pass found would otherwise stand behind every fault the
`typecheck` pass found. A file keeps the place its first
diagnostic gave it -- the order the passes reached the files in is information, and
alphabetical is not -- and the sort is stable, so two findings on one caret keep pass
order.

**Dependencies:**
- `docs` needs `collect` (the merged unit table), and must run BEFORE `instantiate` and
  `monomorphize`, or one mistake in a generic's block is reported once per instantiation,
  and `--warn-missing-docs` demands a block on every monomorphized clone
- `unused` needs `collect`, and runs before `monomorphize`, because it reads
  the WRITTEN declarations of each unit
- `externs` and `entrypoint` need `collect` (the tables and the signatures)
- `namespaces` needs `collect` (a unit's declarations, the FFI table);
  `scope` and `typecheck` read the table it builds
- `instantiate` needs `collect` (a library template is in a library unit, so it is
  visible to instantiate at the consumer)
- `monomorphize` needs `instantiate` (the set of instantiations to generate)
- `resolve` needs `monomorphize` (every struct and enum a generic produced must exist)
- `finite-types` needs `resolve` (the resolved field types), and STOPS the analysis on
  failure
- `derive` needs `finite-types` (a derived hash walks a type by value, so the type must
  have a finite size)
- `shadowing` needs `derive` (the auto-derived pair must be registered before a collision
  can be seen)
- `scope` needs `collect` (function signatures), and runs AFTER every whole-program pass,
  because the body walks need concrete, monomorphized types
- `typecheck` needs `resolve` and `scope`
- `lift` needs `typecheck` (it gets each body that `typecheck` finished with no error)
- `borrow` needs `typecheck` (`TypeckResults`), `lift` (it gets each body that `lift`
  finished, and reads `LiftResults`) and `effects` (the two cross-unit summaries)

## Error Examples by Pass

**`scope`:**
- [CE1001](../error-catalog.md#ce1001): use of undeclared identifier
- [CE2105](../error-catalog.md#ce2105): a type name in a value position

**`typecheck`:**
- [CE2002](../error-catalog.md#ce2002) and the other CE2xxx codes: type mismatch
- [CE2009](../error-catalog.md#ce2009): wrong argument count, `.realise()` included
- [CE2505](../error-catalog.md#ce2505): cannot assign Result@(T, E) to non-Result variable without handling
- [CE0107](../error-catalog.md#ce0107): a path with no `return`; [CE0140](../error-catalog.md#ce0140): an unreachable statement

**`borrow`:**
- [CE2411](../error-catalog.md#ce2411): cannot consume a borrow
- [CE2404](../error-catalog.md#ce2404): a borrow of an expression with no stable address
- [CE2449](../error-catalog.md#ce2449): a value that owns itself and borrows (a lent iterator) at a type parameter

**The checks on SLIR (`slir/borrowck/`, not a pass):**
- [CE2405](../error-catalog.md#ce2405): cannot borrow moved variable
- [CE2406](../error-catalog.md#ce2406): use of destroyed variable, or of a value
  with a destroyed part
- [CE2450](../error-catalog.md#ce2450): a `destroy` of an element, of a captured
  value or of a part of a `var`
- [CE2412](../error-catalog.md#ce2412): a change of an owner before a later read of a view of it

---

**See also:**
- [Architecture](architecture.md) - Overall compiler design
- [Backend](backend.md) - Code generation details
